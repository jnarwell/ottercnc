"""Bridge configuration and secrets, under ~/.config/studio-bridge (or $STUDIO_BRIDGE_HOME).

config.json   {"max_level": "watch"|"override"|"full", "port", "name", "tls_cert", "tls_key",
               "update_url", "hal_pins": {"spindle_load": "<pin>", ...}, "telemetry_max_hz"}
tokens.json   paired Studios: [{"id", "client", "sha256", "created"}]. Only the SHA-256 of each
              token is stored; the token itself is shown once, to the Studio that paired.

`max_level` is the owner's ceiling, set at the LinuxCNC computer (`studio-bridge allow ...`):
Studio can ask for less, never more. Default "watch": nothing is ever commanded.
Files are written 0600, the folder 0700.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import json
import os
import secrets
import tempfile
import threading
import time
from typing import Any, Dict, List, Optional

from . import DEFAULT_PORT

LEVELS = ("watch", "override", "full")
CODE_TTL_S = 600.0
CODE_TRIES = 5
DEFAULTS: Dict[str, Any] = {"max_level": "watch", "port": DEFAULT_PORT, "name": None, "tls_cert": None,
                            "tls_key": None, "update_url": None, "hal_pins": {}, "telemetry_max_hz": 50}


def home() -> str:
    return os.environ.get("STUDIO_BRIDGE_HOME") or os.path.join(os.path.expanduser("~"), ".config", "studio-bridge")


def _write(path: str, data: Any) -> None:
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".tmp")
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(data, f, indent=1)
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def _load(path: str, default: Any) -> Any:
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def level_index(name: str) -> int:
    if name not in LEVELS:
        raise ValueError(f"level must be one of {', '.join(LEVELS)}, not {name!r}")
    return LEVELS.index(name)


class Config:
    def __init__(self, root: Optional[str] = None) -> None:
        self.root = root or home()
        self.path = os.path.join(self.root, "config.json")

    def load(self) -> Dict[str, Any]:
        raw = _load(self.path, {})
        out = dict(DEFAULTS)
        out.update({k: v for k, v in raw.items() if k in DEFAULTS})
        if out["max_level"] not in LEVELS:
            out["max_level"] = "watch"
        return out

    def update(self, **kw: Any) -> Dict[str, Any]:
        cur = {**_load(self.path, {}), **kw}
        if "max_level" in kw:
            level_index(kw["max_level"])
        _write(self.path, cur)
        return self.load()


class Pairing:
    """One pairing code at a time: 6 digits, 10 minutes, 5 tries, single use. Pairing turns the
    code into a long random token; the bridge keeps only its hash."""

    def __init__(self, root: Optional[str] = None, clock=time.time) -> None:
        self.root = root or home()
        self.tokens_path = os.path.join(self.root, "tokens.json")
        self.clock = clock
        self._lock = threading.Lock()
        self._code: Optional[str] = None
        self._expires = 0.0
        self._tries = 0

    def new_code(self) -> str:
        with self._lock:
            self._code = f"{secrets.randbelow(10 ** 6):06d}"
            self._expires = self.clock() + CODE_TTL_S
            self._tries = 0
            return self._code

    def code_state(self) -> Dict[str, Any]:
        with self._lock:
            live = self._code is not None and self.clock() < self._expires
            return {"active": live, "expires_in_s": max(0, int(self._expires - self.clock())) if live else 0}

    def pair(self, code: str, client: str) -> str:
        """The token for a correct code; ValueError with a human message otherwise."""
        with self._lock:
            if self._code is None or self.clock() >= self._expires:
                raise ValueError("no pairing code is active: run `studio-bridge pair` on the LinuxCNC computer "
                                 "for a new one")
            self._tries += 1
            ok = hmac.compare_digest(str(code).strip(), self._code)
            if not ok:
                left = CODE_TRIES - self._tries
                if left <= 0:
                    self._code = None
                    raise ValueError("wrong code too many times: the code is cancelled; make a new one with "
                                     "`studio-bridge pair`")
                raise ValueError(f"wrong pairing code ({left} tries left)")
            self._code = None
        token = secrets.token_urlsafe(32)
        rows = self.tokens()
        rows.append({"id": secrets.token_hex(4), "client": str(client)[:80] or "Studio",
                     "sha256": hashlib.sha256(token.encode()).hexdigest(),
                     "created": dt.datetime.now().isoformat(timespec="seconds")})
        _write(self.tokens_path, rows)
        return token

    def tokens(self) -> List[Dict[str, Any]]:
        rows = _load(self.tokens_path, [])
        return rows if isinstance(rows, list) else []

    def check(self, token: Optional[str]) -> Optional[Dict[str, Any]]:
        if not token:
            return None
        h = hashlib.sha256(str(token).encode()).hexdigest()
        for r in self.tokens():
            if hmac.compare_digest(r.get("sha256", ""), h):
                return r
        return None

    def revoke(self, token_id: str) -> bool:
        rows = self.tokens()
        keep = [r for r in rows if r.get("id") != token_id]
        _write(self.tokens_path, keep)
        return len(keep) != len(rows)
