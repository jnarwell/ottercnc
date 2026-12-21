"""A reader for LinuxCNC INI files, written from the INI chapter of the LinuxCNC docs
(docs/src/config/ini-config.adoc, GFDL), not from LinuxCNC's own parser.

What the docs say and this reader does:
  - sections in [BRACKETS]; `KEY = value`; whitespace around '=' and at the ends is ignored;
  - a line whose first non-blank character is '#' or ';' is a comment. A '#' later in a line is
    part of the value (LinuxCNC does not strip trailing comments, so neither do we);
  - a key may appear more than once in a section ([HAL] HALFILE, [HALUI] MDI_COMMAND): all
    values are kept in order; `get` returns the first, as LinuxCNC's lookup does;
  - `#INCLUDE path` pulls another file in at that point (2.9+ docs), relative to the INI's folder;
  - `[SECTION]KEY` inside a value is replaced by that entry's value when it exists (the INI
    substitution the docs describe for 2.9+); unknown references are left as written.

Values stay strings; callers convert with `num`/`integer`/`flag`, which never raise and return the
default on junk, so a hand-edited INI cannot crash discovery.
"""
from __future__ import annotations

import os
import re
from typing import Dict, Iterable, List, Optional, Tuple

_SUB = re.compile(r"\[([A-Za-z0-9_]+)\]([A-Za-z0-9_]+)")
MAX_INCLUDE_DEPTH = 8


class IniError(ValueError):
    pass


class Ini:
    def __init__(self, path: Optional[str], sections: Dict[str, List[Tuple[str, str]]],
                 warnings: List[str]) -> None:
        self.path = path
        self._s = sections
        self.warnings = list(warnings)

    # ---- construction
    @classmethod
    def read(cls, path: str) -> "Ini":
        sections: Dict[str, List[Tuple[str, str]]] = {}
        warnings: List[str] = []
        _read_into(os.path.abspath(path), sections, warnings, 0)
        return cls(os.path.abspath(path), sections, warnings)

    @classmethod
    def parse(cls, text: str, path: Optional[str] = None) -> "Ini":
        sections: Dict[str, List[Tuple[str, str]]] = {}
        warnings: List[str] = []
        base = os.path.dirname(path) if path else os.getcwd()
        _parse_lines(text.splitlines(), base, path or "<text>", sections, warnings, 0)
        return cls(path, sections, warnings)

    # ---- lookup
    def sections(self) -> List[str]:
        return list(self._s)

    def has(self, section: str) -> bool:
        return section in self._s

    def items(self, section: str) -> List[Tuple[str, str]]:
        return [(k, self._subst(v)) for k, v in self._s.get(section, [])]

    def get(self, section: str, key: str, default: Optional[str] = None) -> Optional[str]:
        for k, v in self._s.get(section, []):
            if k == key:
                return self._subst(v)
        return default

    def getall(self, section: str, key: str) -> List[str]:
        return [self._subst(v) for k, v in self._s.get(section, []) if k == key]

    def num(self, section: str, key: str, default: Optional[float] = None) -> Optional[float]:
        v = self.get(section, key)
        if v is None:
            return default
        try:
            return float(v.split()[0])
        except (ValueError, IndexError):
            return default

    def integer(self, section: str, key: str, default: Optional[int] = None) -> Optional[int]:
        f = self.num(section, key)
        return default if f is None or f != int(f) else int(f)

    def flag(self, section: str, key: str, default: bool = False) -> bool:
        v = self.get(section, key)
        if v is None:
            return default
        return v.strip().lower() in ("1", "yes", "true", "on")

    def matching(self, pattern: str) -> List[str]:
        rx = re.compile(pattern)
        return [s for s in self._s if rx.fullmatch(s)]

    def _subst(self, v: str) -> str:
        def rep(m: "re.Match[str]") -> str:
            for k, x in self._s.get(m.group(1), []):
                if k == m.group(2):
                    return x
            return m.group(0)
        return _SUB.sub(rep, v) if "[" in v else v

    def as_dict(self) -> Dict[str, Dict[str, object]]:
        """Section -> key -> value (a list when the key repeats). For display and debugging."""
        out: Dict[str, Dict[str, object]] = {}
        for s, kv in self._s.items():
            d: Dict[str, object] = {}
            for k, v in kv:
                v = self._subst(v)
                if k in d:
                    prev = d[k]
                    d[k] = (prev if isinstance(prev, list) else [prev]) + [v]
                else:
                    d[k] = v
            out[s] = d
        return out


def _read_into(path: str, sections, warnings, depth: int) -> None:
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            lines = f.read().splitlines()
    except OSError as exc:
        raise IniError(f"cannot read INI {path}: {exc.strerror or exc}") from exc
    _parse_lines(lines, os.path.dirname(path), path, sections, warnings, depth)


def _parse_lines(lines: Iterable[str], base: str, where: str, sections, warnings, depth: int) -> None:
    cur: Optional[str] = None
    for n, raw in enumerate(lines, 1):
        s = raw.strip()
        if not s:
            continue
        if s.upper().startswith("#INCLUDE"):
            target = s[len("#INCLUDE"):].strip()
            if not target:
                warnings.append(f"{where}:{n}: #INCLUDE without a file")
                continue
            if depth >= MAX_INCLUDE_DEPTH:
                warnings.append(f"{where}:{n}: #INCLUDE nested deeper than {MAX_INCLUDE_DEPTH}; ignored")
                continue
            p = os.path.expanduser(target)
            p = p if os.path.isabs(p) else os.path.join(base, p)
            try:
                _read_into(p, sections, warnings, depth + 1)
            except IniError as exc:
                warnings.append(f"{where}:{n}: {exc}")
            continue
        if s[0] in "#;":
            continue
        if s.startswith("["):
            end = s.find("]")
            if end < 0:
                warnings.append(f"{where}:{n}: section header without ']': {s[:40]!r}")
                continue
            cur = s[1:end].strip()
            sections.setdefault(cur, [])
            continue
        if "=" not in s:
            warnings.append(f"{where}:{n}: not KEY = value: {s[:40]!r}")
            continue
        if cur is None:
            warnings.append(f"{where}:{n}: entry before any [SECTION]: {s[:40]!r}")
            continue
        k, _, v = s.partition("=")
        sections[cur].append((k.strip(), v.strip()))
