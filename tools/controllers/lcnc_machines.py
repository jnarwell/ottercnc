"""LinuxCNC machines in Studio's Machines registry.

A LinuxCNC machine is an ordinary machine profile (learn/profile.py: machines/<id>/profile.json,
controller "LinuxCNC <version> via studio-bridge") plus machines/<id>/linuxcnc.json saying where
its bridge is. The token never sits next to the profile (profiles are committed, shared, copied):
it lives in a 0600 file under the token folder (~/.config/studio/bridges/<id>.token, or
$STUDIO_BRIDGE_TOKENS; a --sim server keeps its own beside its copy of machines/).
"""
from __future__ import annotations

import json
import os
import re
import threading
from pathlib import Path

from learn import profile as P

LINK = "linuxcnc.json"
LINK_FIELDS = ("host", "port", "tls", "fingerprint", "bridge_name", "bridge_version", "ini", "added", "level")


class MachineError(ValueError):
    pass


def tokens_dir(machines_root: Path | None) -> Path:
    env = os.environ.get("STUDIO_BRIDGE_TOKENS")
    if env:
        return Path(env).expanduser()
    if machines_root is not None and Path(machines_root).resolve() != P.MACHINES_ROOT.resolve():
        return Path(machines_root).parent / "bridge-tokens"
    return Path.home() / ".config" / "studio" / "bridges"


def _token_path(mid: str, root: Path | None) -> Path:
    return tokens_dir(root) / f"{P.check_id(mid)}.token"


def save_token(mid: str, token: str, root: Path | None) -> None:
    d = tokens_dir(root)
    d.mkdir(parents=True, exist_ok=True)
    os.chmod(d, 0o700)
    p = _token_path(mid, root)
    fd = os.open(str(p), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(token)


def load_token(mid: str, root: Path | None) -> str | None:
    p = _token_path(mid, root)
    return p.read_text().strip() if p.exists() else None


def link(mid: str, root: Path | None) -> dict | None:
    p = P.machine_dir(mid, root) / LINK
    if not p.exists():
        return None
    try:
        d = json.loads(p.read_text())
    except ValueError as exc:
        raise MachineError(f"{p}: not valid JSON ({exc})") from exc
    return {k: d.get(k) for k in LINK_FIELDS}


def save_link(mid: str, data: dict, root: Path | None) -> dict:
    d = {k: data.get(k) for k in LINK_FIELDS}
    if not d["host"] or not isinstance(d["port"], int):
        raise MachineError("a bridge link needs host and port")
    P.write_json(P.machine_dir(mid, root) / LINK, d)
    return d


def slug(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", (name or "").lower()).strip("-")[:40]
    return s or "linuxcnc"


def free_id(base: str, root: Path | None) -> str:
    mid, n = base, 2
    while (P.machine_dir(mid, root) / "profile.json").exists():
        mid, n = f"{base}-{n}", n + 1
    return mid


def ids(root: Path | None) -> list[str]:
    r = Path(root) if root else P.MACHINES_ROOT
    return sorted(p.parent.name for p in r.glob(f"*/{LINK}")) if r.exists() else []


def forget(mid: str, root: Path | None) -> None:
    p = P.machine_dir(mid, root) / LINK
    if p.exists():
        p.unlink()
    t = _token_path(mid, root)
    if t.exists():
        t.unlink()


class Clients:
    """One live BridgeClient per LinuxCNC machine, opened on first use, kept on the app."""

    def __init__(self) -> None:
        self._c: dict[str, object] = {}
        self._lock = threading.Lock()

    def get(self, mid: str, root: Path | None, factory=None):
        from controllers.linuxcnc import BridgeClient
        with self._lock:
            c = self._c.get(mid)
            if c is not None:
                return c
            ln = link(mid, root)
            if ln is None:
                raise MachineError(f"{mid} is not a LinuxCNC machine")
            tok = load_token(mid, root)
            if not tok:
                raise MachineError(f"no token for {mid}: pair again (Add machine -> LinuxCNC)")
            c = (factory or BridgeClient)(ln["host"], ln["port"], tok, tls=bool(ln.get("tls")),
                                          fingerprint=ln.get("fingerprint"), level=ln.get("level") or "watch")
            c.start()
            self._c[mid] = c
            return c

    def drop(self, mid: str) -> None:
        with self._lock:
            c = self._c.pop(mid, None)
        if c is not None:
            c.close()

    def close(self) -> None:
        for mid in list(self._c):
            self.drop(mid)


def clients(app) -> Clients:
    c = getattr(app, "lcnc_clients", None)
    if c is None:
        c = Clients()
        try:
            app.lcnc_clients = c
        except AttributeError:
            pass
    return c
