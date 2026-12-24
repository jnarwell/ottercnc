"""Telemetry client for tester builds: a queue on disk, batched POSTs to the site, retry with backoff.

Nothing is queued or sent until the person has seen the consent step (or the Settings switch) and
sharing is on (tester.may_send). What goes:

  usage        the app's own events: screens opened, first-run steps, tests started (names only)
  intake       the first-run answers
  profile      a machine profile snapshot whenever profile.json changes (schema version + sha)
  calibration  one profile value a Learn test set (history.jsonl: before, after, sigma, test)
  learn        a finished Learn session (test, phase, accepted keys, the error if it failed)
  outcome      a part check: predicted vs measured error per feature (no names, no sizes)
  control_capture  a raw capture of a networked control's replies (Haas: MTConnect + MDC), gzip +
               base64, split into parts of at most CAPTURE_PART_BYTES, whole captures up to
               CAPTURE_MAX_BYTES raw (larger ones are skipped and say so in the log)

Raw captures come from capture sources (the hook below). A source is a function
    pending(machine_dir: Path) -> list[{"id": str, "path": Path, "source": str, "taken": str}]
listing the capture files saved in that machine's folder and marked for upload; it may also have
    pending.mark_sent(machine_dir: Path, capture_id: str) -> None
which is called once every part of that capture is queued. Register one with
register_capture_source(fn); the Haas controller's is picked up by name when it exists
(controllers.haas.captures_for_upload). Sources are responsible for leaving out program text.

What never goes: anything about the simulator's machines (they are the bundled examples), part geometry, G-code, job names, camera frames, audio, file paths (any home
path left in a profile source is cut to ~), the machine's own name and id (sent as a hash keyed by
the install id, so profiles connect over time without naming anyone).

Files, in tester.folder(app):
  queue.jsonl      events waiting to be sent (survives restarts and days offline)
  cursor.json      what has been read already (profile shas, history lines, sessions)
  sent/<ms>.json   every batch, as sent, with its answer: the "What we sent" view reads these
"""
from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

from . import tester as T

URL = "https://www.ottercnc.org/api/telemetry"
URL_ENV = "OTTERCNC_TELEMETRY_URL"     # tests and QA point this at a local fake ("off" = never send)
SCHEMA = 1
KINDS = ("usage", "intake", "profile", "calibration", "learn", "outcome", "control_capture")
CAPTURE_MAX_BYTES = 4_000_000        # raw, per capture
CAPTURE_PART_BYTES = 45_000          # base64 text per event (the site caps an event at 64 KB)
CAPTURE_MAX_PARTS = 40
CAPTURE_SOURCE_NAMES = ("controllers.haas:captures_for_upload",)
# every name the app sends (app.track in tools/studio/js); website/functions/api/telemetry.js keeps the same list
USAGE_NAMES = ("app_open", "tab", "first_run_step", "first_run_done", "add_machine_step", "configure_step", "plan_view", "plan_step",
               "learn_start", "job_new", "settings_open")
MAX_BATCH_EVENTS = 200
MAX_BATCH_BYTES = 200_000
MAX_EVENT_BYTES = 60_000
MAX_QUEUE = 5000
KEEP_SENT = 200
TICK_S = 30.0
BACKOFF_MIN_S, BACKOFF_MAX_S = 30.0, 3600.0
DETAIL_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,47}$")
HOME_RE = re.compile(r"(/Users/|/home/|[A-Za-z]:\\\\?Users\\\\?)[^/\\\s\"']+")

_LOCK = threading.RLock()


# ---------------------------------------------------------------- helpers
def url() -> str | None:
    v = os.environ.get(URL_ENV)
    if v is None:
        return URL
    v = v.strip()
    return None if v in ("", "off") else v


def _now_ms() -> int:
    return int(time.time() * 1000)


def scrub(v):
    """A copy with home-folder paths cut to ~ (a profile's `source` can hold a run folder)."""
    if isinstance(v, str):
        return HOME_RE.sub("~", v)
    if isinstance(v, list):
        return [scrub(x) for x in v]
    if isinstance(v, dict):
        return {k: scrub(x) for k, x in v.items()}
    return v


def machine_ref(app, mid: str) -> str:
    """The machine as the dataset sees it: stable per install, not the name the person typed."""
    iid = T.install_id(app, create=False) or ""
    return "m-" + hashlib.sha256(f"{iid}|{mid}".encode()).hexdigest()[:12]


def event(kind: str, **data) -> dict:
    if kind not in KINDS:
        raise ValueError(f"unknown telemetry kind {kind!r}")
    return {"id": uuid.uuid4().hex[:20], "kind": kind, "ts": _now_ms(), **data}


def _paths(app) -> dict:
    f = T.folder(app)
    return {"queue": f / "queue.jsonl", "cursor": f / "cursor.json", "sent": f / "sent", "state": f / "sender.json"}


# ---------------------------------------------------------------- queue
def enqueue(app, events: list[dict]) -> int:
    """Append events (only once sharing is consented and on). Returns how many were queued."""
    if not events or not T.may_send(app):
        return 0
    keep = [e for e in events if len(json.dumps(e)) <= MAX_EVENT_BYTES]
    p = _paths(app)["queue"]
    with _LOCK:
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "a") as f:
            for e in keep:
                f.write(json.dumps(e, separators=(",", ":")) + "\n")
        q = read_queue(app)
        if len(q) > MAX_QUEUE:                      # a long time offline: the oldest usage goes first
            usage = [e for e in q if e["kind"] == "usage"]
            drop = {e["id"] for e in usage[: len(q) - MAX_QUEUE]}
            _write_queue(app, [e for e in q if e["id"] not in drop])
    return len(keep)


def read_queue(app) -> list[dict]:
    p = _paths(app)["queue"]
    out = []
    try:
        lines = p.read_text().splitlines()
    except OSError:
        return []
    for ln in lines:
        try:
            e = json.loads(ln)
        except ValueError:
            continue
        if isinstance(e, dict) and e.get("kind") in KINDS:
            out.append(e)
    return out


def _write_queue(app, events: list[dict]) -> None:
    p = _paths(app)["queue"]
    text = "".join(json.dumps(e, separators=(",", ":")) + "\n" for e in events)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(text)
    os.replace(tmp, p)


def drop_queue(app) -> int:
    """Sharing turned off: what was waiting is not sent later either. Returns how many went."""
    p = _paths(app)["queue"]
    with _LOCK:
        n = len(read_queue(app))
        p.unlink(missing_ok=True)
    return n


def usage(app, name, detail=None) -> int:
    if name not in USAGE_NAMES:
        raise T.TesterError(f"name: one of {', '.join(USAGE_NAMES)}")
    if detail is not None and (not isinstance(detail, str) or not DETAIL_RE.match(detail)):
        raise T.TesterError("detail: a short lowercase word (letters, digits, - _ .)")
    return enqueue(app, [event("usage", name=name, **({"detail": detail} if detail else {}))])


def note_intake(app, intake: dict) -> None:
    """The intake changed: the next collect() sends it (sooner if the sender is running)."""
    wake(app)


# ---------------------------------------------------------------- collect: files -> events
def _sha(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True).encode()).hexdigest()[:16]


def _schema_version(prof: dict):
    """learn.profile's rule: a file without schema_version is version 0 (the first format)."""
    v = prof.get("schema_version", 0)
    return v if isinstance(v, (int, str)) and not isinstance(v, bool) else None


def _coverage(prof: dict) -> tuple[int, int]:
    ps = prof.get("params") if isinstance(prof.get("params"), dict) else {}
    meas = sum(1 for p in ps.values() if isinstance(p, dict) and p.get("confidence") == "measured")
    return meas, len(ps)


def profile_event(app, mid: str, prof: dict, sha: str) -> dict:
    snap = scrub({k: v for k, v in prof.items() if k not in ("id", "name")})
    meas, total = _coverage(prof)
    return event("profile", machine=machine_ref(app, mid), schema_version=_schema_version(prof), sha=sha,
                 measured=meas, total=total, profile=snap)


def _num(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _val(v):
    return v if isinstance(v, (int, float, list)) and not isinstance(v, bool) else None


def history_events(app, mid: str, lines: list[dict]) -> list[dict]:
    out = []
    ref = machine_ref(app, mid)
    for ln in lines:
        ev = ln.get("evidence") if isinstance(ln.get("evidence"), dict) else {}
        if ln.get("key") and isinstance(ln.get("after"), dict):
            b = ln.get("before") if isinstance(ln.get("before"), dict) else {}
            a = ln["after"]
            out.append(event("calibration", machine=ref, key=str(ln["key"])[:64], unit=str(a.get("unit") or "")[:16],
                             before=_val(b.get("value")), before_confidence=b.get("confidence"),
                             after=_val(a.get("value")), confidence=a.get("confidence"), sigma=_num(a.get("sigma")),
                             test=str(ev.get("test") or "")[:64] or None, session=str(ev.get("session") or "")[:40] or None,
                             at=str(ln.get("ts") or "")[:19]))
        elif ev.get("event") == "part-check" and isinstance(ev.get("features"), list):
            feats = [{"what": str(f.get("what") or "")[:40] or None, "tolerance_mm": _num(f.get("tolerance_mm")),
                      "predicted_error_mm": _num(f.get("predicted_error_mm")), "error_mm": _num(f.get("error_mm")),
                      "ok": f.get("ok") if isinstance(f.get("ok"), bool) else None}
                     for f in ev["features"][:200] if isinstance(f, dict)]
            out.append(event("outcome", machine=ref, at=str(ln.get("ts") or "")[:19], features=feats,
                             n=len(feats), in_tolerance=sum(1 for f in feats if f["ok"])))
    return out


def learn_events(app, mid: str, state: dict, seen: set) -> tuple[list[dict], set]:
    out, ref = [], machine_ref(app, mid)
    now_seen = set(seen)
    for row in state.get("log") or []:
        sid = str(row.get("id") or "")
        if not sid or sid in now_seen:
            continue
        now_seen.add(sid)
        out.append(event("learn", machine=ref, test=str(row.get("test_id") or "")[:64], phase=row.get("phase"),
                         started=str(row.get("started") or "")[:19], ended=str(row.get("ended") or "")[:19]))
    for tid, t in (state.get("tests") or {}).items():
        key = f"failed:{tid}:{t.get('session')}:{t.get('date')}"
        if isinstance(t, dict) and t.get("status") == "failed" and key not in now_seen:
            now_seen.add(key)
            out.append(event("learn", machine=ref, test=str(tid)[:64], phase="failed",
                             error=scrub(str(t.get("error") or ""))[:300]))
    return out, now_seen


# ---------------------------------------------------------------- raw control captures (hook)
_CAPTURE_SOURCES: list = []


def register_capture_source(fn) -> None:
    if fn not in _CAPTURE_SOURCES:
        _CAPTURE_SOURCES.append(fn)


def capture_sources() -> list:
    out = list(_CAPTURE_SOURCES)
    import importlib
    for name in CAPTURE_SOURCE_NAMES:
        mod, _, attr = name.partition(":")
        try:
            fn = getattr(importlib.import_module(mod), attr, None)
        except Exception:  # noqa: BLE001 - a source that is not in this copy is simply absent
            fn = None
        if fn is not None and fn not in out:
            out.append(fn)
    return out


def capture_events(app, mid: str, cap: dict) -> list[dict]:
    """One capture file -> its control_capture events (gzip + base64, in parts). [] when too big."""
    import base64
    import gzip
    raw = Path(cap["path"]).read_bytes()
    if len(raw) > CAPTURE_MAX_BYTES:
        return []
    text = base64.b64encode(gzip.compress(scrub(raw.decode("utf-8", "replace")).encode(), 9)).decode()
    parts = [text[i:i + CAPTURE_PART_BYTES] for i in range(0, len(text), CAPTURE_PART_BYTES)] or [""]
    if len(parts) > CAPTURE_MAX_PARTS:
        return []
    sha = hashlib.sha256(raw).hexdigest()[:16]
    cid = re.sub(r"[^A-Za-z0-9_.-]", "-", str(cap.get("id") or sha))[:40]
    return [event("control_capture", machine=machine_ref(app, mid), capture=cid, source=str(cap.get("source") or "control")[:20],
                  taken=str(cap.get("taken") or "")[:19], bytes=len(raw), sha=sha, encoding="gzip+base64",
                  part=i + 1, parts=len(parts), data=p) for i, p in enumerate(parts)]


def collect_captures(app, mid: str, d: Path, sent: set) -> tuple[list[dict], set]:
    out, now_sent = [], set(sent)
    for src in capture_sources():
        try:
            caps = src(d) or []
        except Exception as exc:  # noqa: BLE001 - one broken source never stops the rest of the data
            print(f"telemetry: capture source {getattr(src, '__name__', src)}: {exc}", file=sys.stderr)
            continue
        for cap in caps:
            key = f"{getattr(src, '__name__', 'src')}:{cap.get('id')}"
            if key in now_sent or not cap.get("path"):
                continue
            try:
                evs = capture_events(app, mid, cap)
            except OSError:
                continue
            now_sent.add(key)
            out.extend(evs)
            mark = getattr(src, "mark_sent", None)
            if mark is not None:
                try:
                    mark(d, cap.get("id"))
                except Exception:  # noqa: BLE001 - marking is the source's bookkeeping; ours is the cursor
                    pass
    return out, now_sent


def _machines_root(app) -> Path:
    root = getattr(app, "machines_root", None)
    if root:
        return Path(root)
    from learn import profile as P
    return P.MACHINES_ROOT


def collect(app) -> int:
    """Read what changed since last time (intake, profiles, history, Learn sessions) into the queue."""
    if not T.may_send(app):
        return 0
    from . import settings as S
    paths = _paths(app)
    with _LOCK:
        cur = T._read_json(paths["cursor"], {})
        prof_sha = dict(cur.get("profiles") or {})
        hist_n = dict(cur.get("history") or {})
        sessions = {k: set(v) for k, v in (cur.get("sessions") or {}).items()}
        captures = {k: set(v) for k, v in (cur.get("captures") or {}).items()}
        events: list[dict] = []
        intake = T.load_intake(app)
        isha = _sha({k: intake.get(k) for k in T.INTAKE_FIELDS})
        if T.answered(intake) and isha != cur.get("intake"):
            events.append(event("intake", answers={k: intake.get(k) for k in T.INTAKE_FIELDS}))
        root = _machines_root(app)
        from agentapi import simjobs
        # the simulator's machines are the bundled example profiles and simulated Learn and
        # capture results, not this person's machine: nothing about them is sent (settings.md 9)
        machines = [] if simjobs.is_sim(app) else S.load(app).get("machines") or []
        for m in machines:
            mid = m["id"]
            d = root / mid
            try:
                prof = json.loads((d / "profile.json").read_text())
            except (OSError, ValueError):
                continue
            sha = _sha(prof)
            if prof_sha.get(mid) != sha:
                events.append(profile_event(app, mid, prof, sha))
                prof_sha[mid] = sha
            try:
                lines = (d / "history.jsonl").read_text().splitlines()
            except OSError:
                lines = []
            start = int(hist_n.get(mid, 0))
            if start > len(lines):
                start = 0                                       # the file was replaced: read it again
            new = []
            for ln in lines[start:]:
                try:
                    new.append(json.loads(ln))
                except ValueError:
                    continue
            events.extend(history_events(app, mid, new))
            hist_n[mid] = len(lines)
            state = T._read_json(d / "learn_state.json", {})
            evs, seen = learn_events(app, mid, state, sessions.get(mid, set()))
            events.extend(evs)
            sessions[mid] = seen
            evs, done = collect_captures(app, mid, d, captures.get(mid, set()))
            events.extend(evs)
            captures[mid] = done
        n = enqueue(app, events)
        T.write_json(paths["cursor"], {"intake": isha if T.answered(intake) else cur.get("intake"),
                                       "profiles": prof_sha, "history": hist_n,
                                       "sessions": {k: sorted(v)[-500:] for k, v in sessions.items()},
                                       "captures": {k: sorted(v)[-2000:] for k, v in captures.items()}})
    return n


# ---------------------------------------------------------------- send
def app_info(app) -> dict:
    from agentapi import simjobs
    return {"version": _version(), "os": platform.system().lower()[:16], "build": "tester" if T.is_tester_build() else "public",
            "sim": bool(simjobs.is_sim(app))}


def _version() -> str:
    v = os.environ.get("OTTERCNC_VERSION")
    if v:
        return v[:32]
    here = Path(__file__).resolve()
    for p in (here.parents[1] / "version.json", here.parents[2] / "desktop" / "build" / "version.json",
              Path(getattr(sys, "_MEIPASS", "/nonexistent")) / "version.json"):
        try:
            return str(json.loads(p.read_text()).get("version") or "dev")[:32]
        except (OSError, ValueError, AttributeError):
            continue
    return "dev"


def take_batch(events: list[dict]) -> list[dict]:
    out, size = [], 0
    for e in events[:MAX_BATCH_EVENTS]:
        n = len(json.dumps(e)) + 1
        if out and size + n > MAX_BATCH_BYTES:
            break
        out.append(e)
        size += n
    return out


def _post(target: str, body: dict) -> tuple[int, str]:
    data = json.dumps(body, separators=(",", ":")).encode()
    r = urllib.request.Request(target, data=data, method="POST",
                               headers={"Content-Type": "application/json", "User-Agent": f"OtterCNC/{_version()}"})
    try:
        with urllib.request.urlopen(r, timeout=15) as resp:
            return resp.status, resp.read(2000).decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read(2000).decode("utf-8", "replace")


def _log_batch(app, body: dict, status: str, code: int | None, answer: str) -> None:
    d = _paths(app)["sent"]
    d.mkdir(parents=True, exist_ok=True)
    T.write_json(d / f"{body['sent_at']}.json", {"at": body["sent_at"], "status": status, "code": code,
                                                 "answer": answer[:300], "body": body})
    files = sorted(d.glob("*.json"))
    for f in files[:-KEEP_SENT]:
        f.unlink(missing_ok=True)


def sender_state(app) -> dict:
    return T._read_json(_paths(app)["state"], {"backoff_s": 0, "next_try": 0, "last_error": None, "last_ok": None})


def flush(app, now: float | None = None, post=_post) -> dict:
    """Send one batch if one is due. Returns what happened ({sent, refused, error, waiting})."""
    now = time.time() if now is None else now
    target = url()
    if not T.may_send(app) or target is None:
        return {"waiting": "sharing off" if target else "sending off"}
    with _LOCK:
        st = sender_state(app)
        if now < st.get("next_try", 0):
            return {"waiting": "backoff"}
        q = read_queue(app)
        batch = take_batch(q)
        if not batch:
            return {"sent": 0}
        body = {"v": SCHEMA, "install": T.install_id(app), "sent_at": _now_ms(), "app": app_info(app), "events": batch}
    try:
        code, answer = post(target, body)
    except (OSError, ValueError) as exc:
        code, answer = None, str(exc)
    with _LOCK:
        ids = {e["id"] for e in batch}
        if code is not None and 200 <= code < 300:
            _write_queue(app, [e for e in read_queue(app) if e["id"] not in ids])
            _log_batch(app, body, "sent", code, answer)
            T.write_json(_paths(app)["state"], {"backoff_s": 0, "next_try": 0, "last_error": None, "last_ok": now})
            return {"sent": len(batch)}
        if code in (400, 413, 422):           # the site will never take this batch: keep it in the log, drop it
            _write_queue(app, [e for e in read_queue(app) if e["id"] not in ids])
            _log_batch(app, body, "refused", code, answer)
            T.write_json(_paths(app)["state"], {**st, "last_error": f"refused ({code}): {answer[:120]}"})
            return {"refused": len(batch), "code": code}
        back = min(BACKOFF_MAX_S, max(BACKOFF_MIN_S, float(st.get("backoff_s") or 0) * 2))
        err = f"HTTP {code}" if code is not None else f"offline ({answer[:100]})"
        T.write_json(_paths(app)["state"], {**st, "backoff_s": back, "next_try": now + back, "last_error": err})
        return {"error": err, "retry_in_s": back}


def sent_log(app, limit: int = 50) -> dict:
    d = _paths(app)["sent"]
    rows = []
    for f in sorted(d.glob("*.json"), reverse=True)[:limit] if d.exists() else []:
        rec = T._read_json(f, {})
        if rec:
            rows.append(rec)
    st = sender_state(app)
    q = read_queue(app)
    return {"batches": rows, "queued": len(q), "pending": q[:50], "last_error": st.get("last_error"),
            "next_try": st.get("next_try") or None, "url": url(), "sharing": T.load_sharing(app)}


# ---------------------------------------------------------------- the background sender
_WAKE: dict[int, threading.Event] = {}


def wake(app) -> None:
    ev = _WAKE.get(id(app))
    if ev is not None:
        ev.set()


def start_sender(app, tick: float = TICK_S) -> threading.Thread | None:
    """A daemon thread: every tick (or when woken), collect and send what is due. Does nothing at
    all while sharing is off or consent has not been given."""
    if id(app) in _WAKE:
        return None
    ev = threading.Event()
    _WAKE[id(app)] = ev

    def loop() -> None:
        while True:
            ev.wait(tick)
            ev.clear()
            try:
                if T.may_send(app):
                    collect(app)
                    for _ in range(5):                  # a backlog drains a few batches per tick
                        r = flush(app)
                        if not r.get("sent"):
                            break
            except Exception as exc:  # noqa: BLE001 - telemetry never takes the app down; say why once per tick
                print(f"telemetry: {type(exc).__name__}: {exc}", file=sys.stderr)

    t = threading.Thread(target=loop, name="telemetry", daemon=True)
    t.start()
    return t
