"""What a Haas says about itself, read on connect: model, serial, software version, control
generation, options and the data items its MTConnect agent publishes. Nobody types these in.

    raw = read_raw(reader)            # the exact replies: MDC lines and MTConnect XML (reads only)
    found = interpret(raw)            # pure: identity, generation, options, data items, formats

interpret() also runs on a stored capture (machines/<id>/captures/*.json), so a capture from a
real control says which reply format matched for every query (formats), without a code change.

Sources per field (first that answers wins; every one that answered is kept under "seen"):
  model     MTConnect Description@model, then MDC Q102
  serial    MTConnect Description@serialNumber, then MDC Q100
  software  MTConnect Description@softwareVersion ('REL-' dropped), then MDC Q101
Generation: NGC or classic, from the evidence available (MDC framing, the software version's
shape, the MTConnect header's sender); each piece of evidence is listed.
"""
from __future__ import annotations

import datetime as dt
import re
import time
import xml.etree.ElementTree as ET

from controllers import haas_mtc as M
from controllers import haas_proto as HP

IDENTITY_QUERIES = ((100, None), (101, None), (102, None), (104, None))
MTC_PAGES = ("/probe", "/current")
_PARSERS = {"?Q100": ("serial", HP.parse_serial_v), "?Q101": ("software", HP.parse_software_v),
            "?Q102": ("model", HP.parse_model_v), "?Q104": ("mode", HP.parse_mode_v),
            "?Q500": ("status", HP.parse_status_v)}


def _key(q: int, var: int | None) -> str:
    return HP.query(q, var).decode().strip()


def read_raw(reader, queries=IDENTITY_QUERIES, pages=MTC_PAGES, gap_s: float = 0.02) -> dict:
    """The control's replies exactly as they came (MDC lines latin-1, MTConnect XML). Read only:
    MDC through reader.ask_raw (the adapter's allowlisted wire), MTConnect through reader._get
    (GET /probe and /current only). A query that fails is recorded with its error, not skipped."""
    found = reader.found or reader.probe()
    out = {"taken": dt.datetime.now().isoformat(timespec="seconds"), "host": reader.host,
           "ports": {"mtconnect": reader.mtc_port, "mdc": reader.mdc_port},
           "found": {"mtconnect": found.mtconnect, "mdc": found.mdc}, "mdc": {}, "mtconnect": {}, "errors": {}}
    if found.mtconnect:
        for p in pages:
            try:
                out["mtconnect"][p] = reader._get(p)
            except Exception as exc:  # noqa: BLE001 - recorded, the rest still read
                out["errors"][p] = str(exc) or type(exc).__name__
    if found.mdc:
        for q, var in queries:
            k = _key(q, var)
            try:
                out["mdc"][k] = reader.ask_raw(q, var).decode("latin-1")
            except Exception as exc:  # noqa: BLE001
                out["errors"][k] = str(exc) or type(exc).__name__
            if gap_s:
                time.sleep(gap_s)
    return out


def _mdc_formats(mdc: dict) -> tuple[dict, dict]:
    """(values by field, formats by query)."""
    vals, fmts = {}, {}
    for k, raw in mdc.items():
        payload, framing = HP.unframe_v(raw.encode("latin-1"))
        r = HP.parse(payload)
        if k in _PARSERS:
            name, fn = _PARSERS[k]
            p = fn(r)
        elif k.startswith("?Q600"):
            name, p = k, HP.parse_macro_v(r)
        else:
            continue
        fmts[k] = {"framing": framing, "variant": p.variant, "ok": r.ok and p.variant is not None}
        if p.variant is not None and p.value not in ("", None):
            vals[name] = p.value
    return vals, fmts


_NGC_VERSION = re.compile(r"^1\d\d\.\d+")
_CLASSIC_VERSION = re.compile(r"^(M|L)?\d{1,2}\.\d{2}[A-Z]?$", re.I)


def generation(framings: list[str], software: str, sender: str, mtconnect: bool) -> dict:
    """NGC or classic, with every piece of evidence. Strong evidence: MDC framing and the version's
    shape; weak: an MTConnect agent answering (classic controls had none built in)."""
    ev = []
    if any(f.startswith("classic") for f in framings):
        ev.append(("classic", "MDC replies framed STX ... ETB (classic control)"))
    if any(f.startswith("ngc") for f in framings):
        ev.append(("NGC", "MDC replies start with '>' (Next Generation Control)"))
    if software and _NGC_VERSION.match(software):
        ev.append(("NGC", f"software {software}: 100.x is NGC"))
    elif software and _CLASSIC_VERSION.match(software):
        ev.append(("classic", f"software {software}: classic control numbering"))
    if sender.upper() == "NGC":
        ev.append(("NGC", "MTConnect header sender=NGC"))
    votes = {g: sum(1 for x, _ in ev if x == g) for g in ("NGC", "classic")}
    if not ev and mtconnect:
        ev.append(("NGC", "an MTConnect agent answers (weak: classic controls have none built in)"))
        votes["NGC"] = 1
    gen = "unknown" if votes["NGC"] == votes["classic"] else max(votes, key=votes.get)
    return {"generation": gen, "evidence": [t for _, t in ev], "conflict": bool(votes["NGC"] and votes["classic"])}


def interpret(raw: dict) -> dict:
    """Pure: the replies -> identity, generation, options, data items and which formats matched."""
    mt = raw.get("mtconnect") or {}
    formats: dict = {"mdc": {}, "mtconnect": {}}
    seen: dict[str, dict] = {"model": {}, "serial": {}, "software": {}}
    probe = cur = None
    if mt.get("/probe"):
        try:
            probe = M.parse_probe(mt["/probe"])
            formats["mtconnect"]["/probe"] = {**probe.formats, "sender": probe.sender or None,
                                              "version": probe.version or None, "items": len(probe.items)}
            for k in seen:
                if getattr(probe, k):
                    seen[k][f"mtconnect {probe.formats.get(k, '')}".strip()] = getattr(probe, k)
        except ET.ParseError as exc:
            formats["mtconnect"]["/probe"] = {"error": f"not XML: {exc}"}
    if mt.get("/current"):
        try:
            cur = M.Current(mt["/current"], probe)
            M.position(cur), M.alarms(cur), M.limits(cur), M.control_units(cur)
            for w in ("execution", "program", "mode", "parts", "rpm", "max_rpm"):
                M.item(cur, w)
            formats["mtconnect"]["/current"] = {**cur.used, "observations": len(cur.obs)}
        except ET.ParseError as exc:
            formats["mtconnect"]["/current"] = {"error": f"not XML: {exc}"}
    vals, formats["mdc"] = _mdc_formats(raw.get("mdc") or {})
    for k, q in (("serial", "Q100"), ("software", "Q101"), ("model", "Q102")):
        if vals.get(k):
            seen[k][f"mdc {q}"] = str(vals[k])
    ident = {"manufacturer": (probe.manufacturer if probe and probe.manufacturer else "Haas")}
    source = {}
    for k in ("model", "serial", "software"):
        first = next(iter(seen[k].items()), None)
        ident[k] = first[1] if first else ""
        source[k] = first[0] if first else None
    framings = [f["framing"] for f in formats["mdc"].values()]
    gen = generation(framings, ident["software"], probe.sender if probe else "", bool(probe))
    opts = M.options(cur, probe) if cur is not None else (M.options(M.Current("<x/>"), probe) if probe else {})
    units = M.control_units(cur) if cur is not None else (None, "no MTConnect")
    return {"control": {"units": units[0], "units_how": units[1],
                        "probing": M.probing(cur) if cur is not None else None,
                        "netshare": probe.netshare if probe else "",
                        "availability": M.item(cur, "availability") if cur is not None else None,
                        "devices": list(probe.devices) if probe else []},
            "identity": {**ident, "generation": gen["generation"], "source": source, "seen": seen,
                         "description": probe.description if probe else "", "machine_type": probe.machine_type if probe else "",
                         "mode": vals.get("mode", "")},
            "generation": gen, "options": opts,
            "data_items": [i.public() for i in probe.items] if probe else [],
            "formats": formats, "services": dict(raw.get("found") or {}), "read_at": raw.get("taken", "")}


def discover(reader) -> dict:
    """read_raw + interpret: what the control says about itself, and the replies it said it with."""
    raw = read_raw(reader)
    return {**interpret(raw), "raw": raw}
