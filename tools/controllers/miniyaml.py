"""The YAML subset FluidNC config files and `$CD` (Config/Dump) use: nested mappings by
indentation, scalars, '#' comments, simple "- item" lists. PyYAML is not a dependency here,
and FluidNC's own parser is equally small (it reads only this subset)."""
from __future__ import annotations

import re
from typing import Any

_NUM = re.compile(r"^-?(\d+\.?\d*|\.\d+)([eE][-+]?\d+)?$")


class YamlError(ValueError):
    pass


def _scalar(v: str) -> Any:
    v = v.strip()
    if len(v) >= 2 and v[0] == v[-1] and v[0] in "'\"":
        return v[1:-1]
    low = v.lower()
    if low in ("true", "yes", "on"):
        return True
    if low in ("false", "no", "off"):
        return False
    if low in ("", "null", "~"):
        return None
    if _NUM.match(v):
        return float(v) if any(c in v for c in ".eE") else int(v)
    return v


def _strip_comment(line: str) -> str:
    out, quote = [], None
    for c in line:
        if quote:
            if c == quote:
                quote = None
        elif c in "'\"":
            quote = c
        elif c == "#":
            break
        out.append(c)
    return "".join(out).rstrip()


def loads(text: str) -> dict:
    rows = []
    for n, raw in enumerate(text.splitlines(), 1):
        if "\t" in raw[:len(raw) - len(raw.lstrip())]:
            raise YamlError(f"line {n}: tab in indentation")
        s = _strip_comment(raw)
        if s.strip():
            rows.append((n, len(s) - len(s.lstrip()), s.strip()))
    root: dict = {}
    stack: list[tuple[int, Any]] = [(-1, root)]
    pending: tuple[dict, str, int] | None = None  # a "key:" whose children decide map vs list
    for n, ind, s in rows:
        while stack and ind <= stack[-1][0]:
            stack.pop()
        if not stack:
            raise YamlError(f"line {n}: bad indentation")
        if pending is not None:
            pdict, pkey, pind = pending
            pending = None
            if ind > pind:
                child: Any = [] if s.startswith("- ") or s == "-" else {}
                pdict[pkey] = child
                stack.append((pind, child))
        parent = stack[-1][1]
        if s.startswith("- ") or s == "-":
            if not isinstance(parent, list):
                raise YamlError(f"line {n}: list item outside a list")
            parent.append(_scalar(s[1:]))
            continue
        key, sep, val = s.partition(":")
        if not sep:
            raise YamlError(f"line {n}: expected 'key: value'")
        if not isinstance(parent, dict):
            raise YamlError(f"line {n}: mapping entry inside a list")
        key = key.strip()
        if val.strip():
            parent[key] = _scalar(val)
        else:
            parent[key] = None
            pending = (parent, key, ind)
    return root


def get(d: dict, path: str, default: Any = None) -> Any:
    """get(cfg, "axes/x/steps_per_mm")"""
    cur: Any = d
    for part in path.strip("/").split("/"):
        if not isinstance(cur, dict) or part not in cur:
            return default
        cur = cur[part]
    return cur
