"""Haas NGC wire formats, shared by the simulator (haas_sim) and the read-only adapter (haas).

Sources (read 2026-12-21; HAAS-DELTA.md lists the links):
  [M]  Haas Mill NGC Operator's Manual 2025, 9.1.76 Setting 143, 9.13-9.14 Machine Data Collection
       (Table T9.1), 6.49 macro variable table (NGC column), 6.70 settings as #20000+N.
  [L]  LAUWIJ/CNC-Monitoring docs/HAAS_TEST_PLAN.md and drivers/haas_mdc.py: captures from a VF-3SS
       on NGC 100.22 (real replies that differ from the manual's examples).
  [C]  german-wings/expert-goggles MTConnectSampleFrames: /probe and /current from a VF-4 on
       REL-100.20 (item ids, components, value formats).
  [B]  bobvawter/mdcmux pkg/message/wire.go: ">" + payload + CRLF framing; refuses ?E.

MDC (Setting 143 = the TCP port; Haas's example 5051; 0 = off) [M]:
  query  "?Q###" + newline (we send CR LF, as TrakHound and Flexxbotics do; [L] sends LF)
  reply  ">" + payload + CR LF; the classic (pre-NGC) control wraps it in STX 0x02 ... ETB 0x17 [L].
         Both are accepted here.
  error  "?, ?Q105" for an unknown command [M]; "?" for a variable that cannot be read [L].
  up to 2 connections; a reply goes to every connection [M].
  ?E#### value WRITES a macro variable [M]. This module can parse it (the simulator must answer a
  real control's way) but the adapter's wire allowlist (READ_QUERY) never lets it out.

Formats marked ASSUMED below are not in Haas's documentation and not in a capture; confirm them
from a capture of John's control (haas.capture()).
"""
from __future__ import annotations

import re
from dataclasses import dataclass

STX, ETB = b"\x02", b"\x17"
EOL = b"\r\n"
MDC_DEFAULT_PORT = 5051  # Haas's own example value for Setting 143 [M]
MTC_DEFAULT_PORT = 8082  # the NGC MTConnect agent [C][L]

# The only MDC queries the adapter may send: identity (Q100-Q104), the three-in-one status
# (Q500) and variable reads (Q600 <var>). Nothing that writes; nothing undocumented.
READ_Q = (100, 101, 102, 104, 500)
_READ_RE = re.compile(rb"^\?Q(100|101|102|104|500)\r\n$|^\?Q600 (\d{1,5})\r\n$")

# ---- macro / system variables, Haas mill NGC numbering [M 6.49]
POS_MACHINE = (5021, 5022, 5023)  # X Y Z; "cannot be read while the machine is in motion" [M]
POS_WORK = (5041, 5042, 5043)
TOOL_IN_SPINDLE = 3026
SPINDLE_RPM = 3027
SPINDLE_LOAD = 1098  # % of the vector drive's rating [M]
SETTING_BASE = 20000  # #20000 + N reads Setting N [M 6.70]
SETTING_UNITS = 9  # Setting 9 Dimensioning. ASSUMED: 0 = inch, 1 = mm
WORK_OFFSETS = ("G54", "G55", "G56", "G57", "G58", "G59")
TOOLS_MAX = 200


def work_offset_vars(code: str) -> tuple[int, ...]:
    """G54 -> (5221, 5222, 5223, 5224, 5225, 5226) X Y Z A B C; 20 apart up to G59 [M]."""
    i = WORK_OFFSETS.index(code)
    base = 5221 + 20 * i
    return tuple(range(base, base + 6))


def tool_vars(n: int) -> dict[str, int]:
    """Tool n (1-200): length geometry #2001-2200, length wear #2201-2400, diameter geometry
    #2401-2600, diameter wear #2601-2800 [M, NGC column]."""
    if not 1 <= n <= TOOLS_MAX:
        raise ValueError(f"tool {n}: 1 to {TOOLS_MAX}")
    return {"length": 2000 + n, "length_wear": 2200 + n, "diameter": 2400 + n, "diameter_wear": 2600 + n}


# ---- the wire
class MdcError(ValueError):
    pass


def query(q: int, var: int | None = None) -> bytes:
    """The bytes for one read query. Refuses anything outside READ_Q / Q600."""
    if q == 600:
        if not (isinstance(var, int) and 1 <= var <= 99999):
            raise MdcError("Q600 needs a variable number 1-99999")
        b = f"?Q600 {var}".encode() + EOL
    elif q in READ_Q and var is None:
        b = f"?Q{q}".encode() + EOL
    else:
        raise MdcError(f"Q{q} is not a read query this adapter sends")
    assert is_read_query(b)
    return b


def is_read_query(b: bytes) -> bool:
    return bool(_READ_RE.match(b))


def unframe_v(raw: bytes) -> tuple[str, str]:
    """One reply -> (payload, framing). Framing names what matched, for the capture's record:
    'ngc' ('>' ... CR LF [M]), 'classic' (STX ... ETB [L]), 'bare' (neither), each with
    '+lf' when the line ended in LF only and '+echo' when the reply repeated its query [M table]."""
    framing = "classic" if STX in raw or ETB in raw else "ngc" if raw.lstrip()[:1] == b">" else "bare"
    if raw.endswith(b"\n") and not raw.endswith(b"\r\n"):
        framing += "+lf"
    s = raw.replace(STX, b"").replace(ETB, b"").decode("ascii", "replace").strip()
    s = s.lstrip(">").strip()
    t = re.sub(r"^Q\d{3}(\s+\d+)?\s+", "", s)  # a reply that echoes its query (the manual's table)
    if t != s:
        framing += "+echo"
    return t, framing


def unframe(raw: bytes) -> str:
    """One reply -> its payload text: STX/ETB, the leading '>' and CR LF removed [M][L]."""
    return unframe_v(raw)[0]


@dataclass(frozen=True)
class Reply:
    ok: bool
    name: str
    fields: tuple[str, ...]
    text: str


def parse(payload: str) -> Reply:
    s = payload.strip()
    if s.startswith("?"):
        return Reply(False, "", (), s)
    parts = [p.strip() for p in s.split(",")]
    return Reply(True, parts[0], tuple(parts[1:]), s)


@dataclass(frozen=True)
class Parsed:
    """A value and the reply format it was read from (None = nothing recognisable)."""
    value: object
    variant: str | None


def _labelled(r: Reply, labels: tuple[str, ...]) -> Parsed:
    """'LABEL, value' [M] / 'LABEL value' / 'LABEL: value' / just 'value'."""
    if not r.ok:
        return Parsed("", None)
    head = r.name.upper()
    for lab in labels:
        if head == lab:
            v = r.fields[0] if r.fields else ""
            return Parsed(v, "label, value") if v else Parsed("", None)
        if head.startswith(lab):
            rest = r.name[len(lab):].strip(" :=#")
            if rest:
                return Parsed(rest, "label value")
    if not r.fields and re.fullmatch(r"[A-Z0-9][A-Z0-9 ./-]*", r.text.upper()):
        return Parsed(r.text.strip(), "value only")
    return Parsed("", None)


def parse_serial_v(r: Reply) -> Parsed:
    """Q100: 'SERIAL NUMBER, 1234567' [M]; 'SERIAL NUMBER 1234567', 'S/N, 1234567', '1234567' ASSUMED."""
    return _labelled(r, ("SERIAL NUMBER", "SERIAL NO", "SERIAL", "S/N", "SN"))


_VERSION = re.compile(r"\b(?:REL-?)?([A-Z]?\d+(?:\.\d+)+[A-Z]?)\b", re.I)


def parse_software_v(r: Reply) -> Parsed:
    """Q101: 'SOFTWARE, VER 100.16.000.1041' [M]; 'SOFTWARE VERSION, 100.17.000.2037' [L];
    the classic control's 'M18.24A' style and a 'REL-' prefix ASSUMED."""
    if not r.ok:
        return Parsed("", None)
    m = _VERSION.search(" ".join(r.fields)) or _VERSION.search(r.name)
    if not m:
        return Parsed("", None)
    head = r.name.upper()
    variant = ("SOFTWARE, VER" if head == "SOFTWARE" and r.fields and r.fields[0].upper().startswith("VER")
               else "SOFTWARE VERSION, value" if head.startswith("SOFTWARE VERSION")
               else "SOFTWARE, value" if head == "SOFTWARE" else "other")
    return Parsed(m.group(1).upper() if m.group(1)[0].isalpha() else m.group(1), variant)


def parse_model_v(r: Reply) -> Parsed:
    """Q102: 'MODEL, VF2D' [M]; 'MODEL VF-2', 'VF-2' ASSUMED."""
    return _labelled(r, ("MODEL",))


def parse_mode_v(r: Reply) -> Parsed:
    """Q104: 'MODE, (MEM)' [M] or 'MODE, MEM' [L]."""
    p = _labelled(r, ("MODE",))
    if not p.variant:
        return p
    v = str(p.value)
    return Parsed(v.strip("() "), f"{p.variant}{' (parenthesised)' if v.startswith('(') else ''}")


def parse_serial(r: Reply) -> str:
    return str(parse_serial_v(r).value)


def parse_software(r: Reply) -> str:
    return str(parse_software_v(r).value)


def parse_model(r: Reply) -> str:
    return str(parse_model_v(r).value)


def parse_mode(r: Reply) -> str:
    return str(parse_mode_v(r).value)


def parse_status_v(r: Reply) -> Parsed:
    """Q500. Idle: 'PROGRAM, O00110, IDLE, PARTS, 4523' [M] ('PROGRAM, , IDLE, PARTS, 380' when the
    file name is not an O-number [L]). Running: 'STATUS, BUSY' [M] or 'STATUS BUSY' [L].
    'PROGRAM, O00110, IDLE' without the part count ASSUMED."""
    if not r.ok:
        return Parsed({"status": "UNKNOWN"}, None)
    if r.name.upper().startswith("STATUS"):
        word = " ".join([r.name[6:].strip(), *r.fields]).strip()
        return Parsed({"status": word.upper() or "BUSY"}, "STATUS, word" if r.fields else "STATUS word")
    if r.name.upper() == "PROGRAM" and len(r.fields) >= 2:
        f = r.fields
        parts = f[3] if len(f) >= 4 and f[2].upper() == "PARTS" else ""
        return Parsed({"program": f[0], "status": f[1].upper(), "parts": int(parts) if parts.isdigit() else None},
                      "PROGRAM, name, status, PARTS, n" if parts else "PROGRAM, name, status")
    return Parsed({"status": "UNKNOWN", "raw": r.text}, None)


def parse_status(r: Reply) -> dict:
    return dict(parse_status_v(r).value)


def parse_macro_v(r: Reply) -> Parsed:
    """Q600: 'MACRO, 24.323' [L] or 'MACRO, 801, 333.339996' [M]: the value is the last field.
    'MACRO 24.323' and a bare number ASSUMED; '?' = cannot be read now (moving) [L]."""
    if not r.ok:
        return Parsed(None, None)
    try:
        if r.name.upper() == "MACRO" and r.fields:
            return Parsed(float(r.fields[-1]), "MACRO, var, value" if len(r.fields) >= 2 else "MACRO, value")
        if r.name.upper().startswith("MACRO"):
            return Parsed(float(r.name.split()[-1]), "MACRO value")
        if not r.fields:
            return Parsed(float(r.name), "value only")
    except ValueError:
        pass
    return Parsed(None, None)


def parse_macro(r: Reply) -> float | None:
    v = parse_macro_v(r).value
    return None if v is None else float(v)


# ---- formats the simulator writes (the inverse of the parsers)
def frame(payload: str, classic: bool = False) -> bytes:
    body = payload.encode("ascii")
    return (STX + body + ETB + EOL) if classic else (b">" + body + EOL)


def fmt_macro(var: int, value: float | None, style: str = "ngc") -> str:
    """style 'ngc' = 'MACRO, 24.323' as captured on NGC 100.22 [L]; 'manual' = the manual's
    'MACRO, 801, 333.339996'. The value's decimals: ASSUMED 6, as in the manual's example."""
    if value is None:
        return "?"
    return f"MACRO, {value:.6f}" if style == "ngc" else f"MACRO, {var}, {value:.6f}"
