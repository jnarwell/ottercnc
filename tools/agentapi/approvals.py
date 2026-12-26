"""Human approval gate for agent-requested motion.

An agent never moves the machine directly. It asks: POST /api/approvals {action, params}.
The server checks the request the way the UI would (plan, pre-check) and keeps a pending
approval that is bound to

  - the exact params (sha256 of their canonical JSON),
  - the machine state it was checked in (connected, homed box, work zero, loaded job, air
    offset, MPos, watchdog/alarm), and
  - the preview's own fingerprint (the planned path, or the job's translated lines).

A human approves or denies it in Studio. On approve the server re-reads the state, re-plans,
and only if all three still match does it execute through the EXISTING service / twin /
jobrun calls, so every existing safety check (policy, homed box, keep-out zones, watchdog,
pre-check, real-cut confirm) runs exactly as for a button press. Approvals are single-use
and expire (default 120 s).

This module holds no HTTP code (routes.py) and no machine code (actions.py): the store, the
state hash and the action registry. Other agents' modules (learn, intent) can add gated
actions with register_action().
"""
from __future__ import annotations

import hashlib
import json
import secrets
import threading
import time
from dataclasses import dataclass, field, replace
from typing import Any, Callable

DEFAULT_TTL_S = 120.0
MAX_TTL_S = 600.0
MAX_KEPT = 200  # decided approvals kept for the history list
MAX_REASON = 300
MAX_WHO = 80

PENDING, APPROVED, EXECUTING, EXECUTED = "pending", "approved", "executing", "executed"
FAILED, DENIED, EXPIRED, STALE = "failed", "denied", "expired", "stale"
OPEN = (PENDING,)
FINAL = (EXECUTED, FAILED, DENIED, EXPIRED, STALE)


class ApprovalError(ValueError):
    """Refusal for the caller (HTTP 409), with a message a person can act on."""


class NotFound(LookupError):
    pass


@dataclass(frozen=True)
class Preview:
    """What a human sees before approving, and what binds the execution.

    fingerprint: hash of the thing that will actually run (path points, job lines); the
    approval executes only if re-planning at approve time gives the same fingerprint."""
    title: str
    summary: tuple[str, ...]
    detail: dict
    fingerprint: str
    needs_confirm: bool = False
    confirm_text: str | None = None
    # what it can break (consequences.risks): computed at request time from the live checks, shown
    # on the card and in the dry run; not part of the binding (the state hash and fingerprint are)
    risks: tuple = ()
    # the person's ticks on the card, each its own: ((key, text), ...); approve needs every key true in its
    # body. Empty: the one `confirm` tick (needs_confirm / confirm_text), as before
    confirms: tuple = ()

    def ticks(self) -> tuple:
        if self.confirms:
            return tuple(self.confirms)
        return (("confirm", self.confirm_text or "this action needs confirm: true"),) if self.needs_confirm else ()


@dataclass(frozen=True)
class Action:
    """A gated action. preview(app, params) -> Preview (raises to refuse); execute(app,
    params, approve_body) -> dict (runs it through the existing paths)."""
    name: str
    describe: str
    preview: Callable[[Any, dict], Preview]
    execute: Callable[[Any, dict, dict], dict]
    params_schema: dict = field(default_factory=dict)
    # an action for another machine (a LinuxCNC machine through studio-bridge) binds to that
    # machine's state and readiness instead of this server's Grbl machine; None = the defaults
    state: Callable[[Any, dict], dict] | None = None
    ready: Callable[[str, dict], None] | None = None

    def bound_state(self, app, params: dict) -> dict:
        return self.state(app, params) if self.state is not None else machine_state(app)

    def check_ready(self, state: dict) -> None:
        (self.ready or refuse_unready)(self.name, state)


_ACTIONS: dict[str, Action] = {}


def register_action(action: Action) -> None:
    _ACTIONS[action.name] = action


def actions() -> dict[str, Action]:
    return dict(_ACTIONS)


SIG_DIGITS = 9  # floats compare at 9 significant digits: what survives any JSON round trip


def normalise(obj: Any) -> Any:
    """The same value however it was serialised: JavaScript writes 3.0 as 3 and may print the last
    digit of a float differently, so integral floats become ints, other floats are rounded to
    SIG_DIGITS significant digits, tuples become lists; recursively."""
    if isinstance(obj, bool) or obj is None or isinstance(obj, str):
        return obj
    if isinstance(obj, float):
        if obj != obj or obj in (float("inf"), float("-inf")):
            return str(obj)
        r = float(f"{obj:.{SIG_DIGITS}g}")
        return int(r) if r.is_integer() else r
    if isinstance(obj, int):
        return obj
    if isinstance(obj, dict):
        return {str(k): normalise(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [normalise(v) for v in obj]
    return str(obj)


def canonical(obj: Any) -> str:
    return json.dumps(normalise(obj), sort_keys=True, separators=(",", ":"))


def digest(obj: Any) -> str:
    return hashlib.sha256(canonical(obj).encode()).hexdigest()[:16]


def machine_state(app) -> dict:
    """The facts an approval is bound to. In-memory reads only."""
    svc, jobs = app.svc, app.jobs
    link = svc.link
    s = link.status if link is not None else None
    job = jobs.job
    return {
        "connected": bool(svc.st.connected),
        "homed": svc.box is not None,
        "box": None if svc.box is None else {a: [round(v, 3) for v in svc.box[a]] for a in "XYZ"},
        "work_zero": {a: (None if v is None else round(v, 3)) for a, v in svc.work_zero.items()},
        "job": None if job is None else job.id,
        "air_mm": jobs.air_mm,
        "mpos": None if s is None else [round(v, 2) for v in s.mpos],
        "tripped": svc.wd.tripped if svc.wd else None,
        "alarm": link.alarm if link is not None else None,
    }


def state_hash(app) -> str:
    return digest(machine_state(app))


# actions that are how a machine becomes ready: allowed unhomed (and home/unlock in alarm)
READYING = ("home", "unlock")


def refuse_unready(action: str, state: dict) -> None:
    """Refuse at request time what the kernel would refuse at run time (audit 1, C4): no
    approval card while the watchdog is tripped, while the controller is in alarm (except
    home / unlock, which clear it), or unhomed for anything that moves (except home / unlock)."""
    if state.get("tripped"):
        raise ApprovalError(f"the watchdog is tripped ({state['tripped']}): a person must re-arm at the "
                            f"machine first; no approval can be requested now")
    if action in READYING:
        return
    if state.get("alarm"):
        raise ApprovalError(f"the controller is in alarm ({state['alarm']}): ask for 'unlock' or 'home' first")
    if not state.get("homed"):
        raise ApprovalError("the machine is not homed: ask for 'home' first (motion needs the homed box "
                            "and keep-out zones)")


@dataclass(frozen=True)
class Approval:
    id: str
    action: str
    params: dict
    params_hash: str
    state_hash: str
    state: dict
    preview: Preview
    requested_by: str
    reason: str
    created_at: float
    expires_at: float
    status: str = PENDING
    decided_by: str | None = None
    decided_at: float | None = None
    result: dict | None = None
    error: str | None = None

    def checklist(self) -> list[dict]:
        """The kernel gates as they stood at the request (UX-SPEC 2.3 Run: approval card).
        ok None = not applicable to this action."""
        st, p = self.state, self.preview
        moves = self.action not in ("unlock",)
        if "connected" not in st:   # bound to something other than this server's machine (a Haas save): no motion rows
            return [{"id": k, "label": f"{t} (you confirm)", "ok": False} for k, t in p.ticks()]
        return [
            {"id": "connected", "label": "Machine connected", "ok": bool(st.get("connected"))},
            {"id": "homed", "label": "Homed (box and keep-out zones enforced)",
             "ok": bool(st.get("homed")) if self.action not in ("home", "unlock") else None},
            {"id": "watchdog", "label": "Watchdog armed (no trip)", "ok": not st.get("tripped")},
            {"id": "keep_out", "label": "Path inside the allowed region", "ok": True if moves else None},
            {"id": "router", "label": "Router ON at speed, stock clamped (you confirm)",
             "ok": None if not p.needs_confirm else False},
        ] + [{"id": k, "label": f"{t} (you confirm)", "ok": False} for k, t in p.ticks() if k != "confirm"]

    def card(self, now: float | None = None) -> dict:
        """The JSON the UI renders as an approval card (and the agent polls)."""
        now = time.time() if now is None else now
        p = self.preview
        return {
            "id": self.id, "action": self.action, "command_id": f"studio.control.{self.action}",
            "status": self.status,
            "title": p.title, "summary": list(p.summary),
            "requested_by": self.requested_by, "reason": self.reason,
            "params": self.params, "preview": p.detail,
            "needs_confirm": p.needs_confirm, "confirm_text": p.confirm_text,
            "confirms": [{"key": k, "text": t} for k, t in p.ticks()],
            "checklist": self.checklist(),
            "risks": list(p.risks),
            "created_at": self.created_at, "expires_at": self.expires_at,
            "expires_in_s": max(0.0, round(self.expires_at - now, 1)) if self.status == PENDING else 0.0,
            "binding": {"params_hash": self.params_hash, "state_hash": self.state_hash,
                        "fingerprint": p.fingerprint, "state": self.state},
            "decided_by": self.decided_by, "decided_at": self.decided_at,
            "result": self.result, "error": self.error,
        }


def _clean_text(v: Any, limit: int) -> str:
    return "" if v is None else str(v).replace("\n", " ").strip()[:limit]


class ApprovalStore:
    """Thread-safe in-memory store. Every change bumps `version` and wakes waiters (long
    polls and the SSE stream)."""

    def __init__(self, clock: Callable[[], float] = time.time) -> None:
        self._items: dict[str, Approval] = {}
        self._cv = threading.Condition()
        self._exec_lock = threading.Lock()  # one execution at a time
        self.version = 0
        self.clock = clock

    # ---- internals
    def _put(self, a: Approval) -> Approval:
        self._items[a.id] = a
        self.version += 1
        self._cv.notify_all()
        return a

    def _expire(self) -> None:
        now = self.clock()
        for a in list(self._items.values()):
            if a.status == PENDING and now >= a.expires_at:
                self._put(replace(a, status=EXPIRED, decided_at=now, error="expired before a human approved it"))
        done = [a for a in self._items.values() if a.status in FINAL]
        if len(done) > MAX_KEPT:
            for a in sorted(done, key=lambda x: x.created_at)[: len(done) - MAX_KEPT]:
                self._items.pop(a.id, None)

    # ---- create
    def create(self, app, action: str, params: Any, requested_by: str, reason: Any = None,
               ttl_s: Any = None) -> Approval:
        act = _ACTIONS.get(action) if isinstance(action, str) else None
        if act is None:
            raise ApprovalError(f"unknown action {action!r}; one of: {', '.join(sorted(_ACTIONS))}")
        if params is None:
            params = {}
        if not isinstance(params, dict):
            raise ApprovalError("params: a JSON object")
        ttl = DEFAULT_TTL_S if ttl_s is None else float(ttl_s)
        if not 5.0 <= ttl <= MAX_TTL_S:
            raise ApprovalError(f"ttl_s: 5..{MAX_TTL_S:g}")
        who = _clean_text(requested_by, MAX_WHO) or "agent"
        state = act.bound_state(app, params)
        act.check_ready(state)  # a card that could never run is refused, not queued
        preview = act.preview(app, params)  # raises (refusal) before anything is stored
        from . import consequences as C
        preview = replace(preview, risks=tuple(C.safe(C.risks, app, action, params, preview.detail)))
        now = self.clock()
        a = Approval(id=secrets.token_hex(6), action=action, params=params, params_hash=digest(params),
                     state_hash=digest(state), state=state, preview=preview, requested_by=who,
                     reason=_clean_text(reason, MAX_REASON), created_at=now, expires_at=now + ttl)
        with self._cv:
            self._expire()
            self._put(a)
        try:
            app.svc.note(f"approval requested by {who}: {action} ({a.id}) {preview.title}")
        except Exception:  # noqa: BLE001 - the log must never block the request
            pass
        return a

    # ---- dry run: what create would answer, without a card
    def dry_run(self, app, action: str, params: Any) -> dict:
        """The request checked exactly as create checks it, plus its consequences; nothing is stored
        and nothing moves. {action, ok, refused, title, summary, preview, needs_confirm, risks}."""
        from . import consequences as C
        act = _ACTIONS.get(action) if isinstance(action, str) else None
        if act is None:
            raise ApprovalError(f"unknown action {action!r}; one of: {', '.join(sorted(_ACTIONS))}")
        params = {} if params is None else params
        if not isinstance(params, dict):
            raise ApprovalError("params: a JSON object")
        out: dict = {"action": action, "params": params, "ok": True, "refused": None, "title": None,
                     "summary": [], "preview": None, "needs_confirm": False}
        detail = None
        try:
            act.check_ready(act.bound_state(app, params))
            pv = act.preview(app, params)
            detail = pv.detail
            out.update(title=pv.title, summary=list(pv.summary), preview=pv.detail, needs_confirm=pv.needs_confirm,
                       confirm_text=pv.confirm_text)
        except Exception as exc:  # noqa: BLE001 - the refusal is the answer
            out.update(ok=False, refused=str(exc))
        out["risks"] = C.safe(C.risks, app, action, params, detail)
        return out

    # ---- read
    def get(self, aid: str) -> Approval:
        with self._cv:
            self._expire()
            a = self._items.get(aid)
        if a is None:
            raise NotFound(f"no approval {aid!r}")
        return a

    def list(self, status: str | None = None) -> list[Approval]:
        with self._cv:
            self._expire()
            items = sorted(self._items.values(), key=lambda a: a.created_at, reverse=True)
        return [a for a in items if status is None or a.status == status]

    def wait(self, aid: str, timeout: float) -> Approval:
        """Block until the approval leaves `pending` (or timeout); returns it either way."""
        end = time.monotonic() + max(0.0, timeout)
        with self._cv:
            while True:
                self._expire()
                a = self._items.get(aid)
                if a is None:
                    raise NotFound(f"no approval {aid!r}")
                left = end - time.monotonic()
                if a.status not in (PENDING, APPROVED, EXECUTING) or left <= 0:
                    return a
                self._cv.wait(min(left, 1.0))

    def wait_change(self, version: int, timeout: float) -> int:
        with self._cv:
            if self.version == version:
                self._cv.wait(timeout)
            self._expire()
            return self.version

    # ---- decide
    def deny(self, aid: str, by: str, why: Any = None) -> Approval:
        with self._cv:
            self._expire()
            a = self._items.get(aid)
            if a is None:
                raise NotFound(f"no approval {aid!r}")
            if a.status != PENDING:
                raise ApprovalError(f"approval is {a.status}, not pending")
            return self._put(replace(a, status=DENIED, decided_by=_clean_text(by, MAX_WHO) or "human",
                                     decided_at=self.clock(), error=_clean_text(why, MAX_REASON) or "denied"))

    def approve(self, app, aid: str, by: str, body: dict | None = None) -> Approval:
        """Check the binding, then execute through the action. Returns the final approval
        (executed / failed / stale). Raises ApprovalError if it is not pending."""
        body = body or {}
        with self._cv:
            self._expire()
            a = self._items.get(aid)
            if a is None:
                raise NotFound(f"no approval {aid!r}")
            if a.status != PENDING:
                raise ApprovalError(f"approval is {a.status}, not pending")
            for k, t in a.preview.ticks():
                if body.get(k) is not True:
                    raise ApprovalError(f"{t} (tick it: {k}: true)")
            who = _clean_text(by, MAX_WHO) or "human"
            a = self._put(replace(a, status=APPROVED, decided_by=who, decided_at=self.clock()))
        if not self._exec_lock.acquire(blocking=False):
            return self._finish(a, STALE, error="another approved action is executing")
        try:
            return self._execute(app, a, body)
        finally:
            self._exec_lock.release()

    def _finish(self, a: Approval, status: str, result: dict | None = None, error: str | None = None) -> Approval:
        with self._cv:
            return self._put(replace(a, status=status, result=result, error=error))

    def _execute(self, app, a: Approval, body: dict) -> Approval:
        act = _ACTIONS[a.action]
        if digest(a.params) != a.params_hash:
            return self._finish(a, STALE, error="params changed since the request")
        now_state = act.bound_state(app, a.params)
        if digest(now_state) != a.state_hash:
            changed = sorted(k for k in now_state if now_state[k] != a.state.get(k))
            return self._finish(a, STALE, error=f"machine state changed since the request ({', '.join(changed)}): "
                                               f"ask again")
        try:
            again = act.preview(app, a.params)
        except Exception as exc:  # noqa: BLE001 - any refusal makes the approval stale
            return self._finish(a, STALE, error=f"re-check refused: {exc}")
        if again.fingerprint != a.preview.fingerprint:
            return self._finish(a, STALE, error="the plan is not the one that was approved: ask again")
        with self._cv:
            a = self._put(replace(a, status=EXECUTING))
        try:
            app.svc.note(f"approval {a.id} approved by {a.decided_by}: executing {a.action} for {a.requested_by}")
            result = act.execute(app, a.params, body)
        except Exception as exc:  # noqa: BLE001 - recorded on the approval, shown to both sides
            try:
                app.svc.note(f"approval {a.id} {a.action} failed: {exc}")
            except Exception:  # noqa: BLE001
                pass
            return self._finish(a, FAILED, error=str(exc) or repr(exc))
        return self._finish(a, EXECUTED, result=result if isinstance(result, dict) else {"result": result})
