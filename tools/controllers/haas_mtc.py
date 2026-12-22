"""MTConnect replies from a Haas agent (/probe, /current), read tolerantly.

Real replies this reads, each a test fixture in fixtures/haas_mtc/ with its source in the header:
  [C]   a VF-4 on REL-100.20 (haas_proto [C])
  [V1]  a VF-6/40 on REL-100.21.000.1101: xyzact, LinearPositiveLimit lists
  [V2]  the same VF-6/40 on REL-100.21.000.1133: per-axis items (x_axis_actual_position,
        x_axis_linear_limit_positive) and no xyzact; device name "VF-6/40"
  [U]   a UMC-500SS on REL-100.22.000.1014 (2025): per-axis items; one page with alarm 107
  [D]   the MTConnect Institute demo agent (MTConnect 2.8): an Agent device and two machines in one
        reply, UNAVAILABLE values, X Y Z as Linear POSITION items in machine and work coordinates
  [A]   the cppagent Haas device file (MTConnect 1.1, device "Haas_1") and its 1.3 sample
Every Haas agent above says MTConnect 1.2 and units="MILLIMETER" (also with Setting 9 = inch:
[V1] reports Dimensioning 0 and a 1626 mm X span, the VF-6's 64 in). Where a real agent could
plausibly differ it is read both ways, and the way that matched is reported, so a capture from
another control confirms the format without a code change:

  namespace     any MTConnect version (1.2 .. 2.x) and any prefix: tags are matched by local name
  device        one agent may serve several machines [D]: the Haas (Description@manufacturer),
                else the only or first Device; an <Agent> device is never the machine
  identity      Description attributes (model, serialNumber, manufacturer, softwareVersion) [C];
                the same names on the Device element; Description text ("Haas VF-2 S/N 123");
                a SoftwareVersion / Configuration element (MTConnect 2.x)
  data items    by id (Haas's own ids, as captured), else by name, else by type (+ subType)
  value lists   comma separated [C] or space separated (the standard's PATH_POSITION)
  position      one PATH_POSITION "x,y,z" [C][V1], per-axis PathPosition items [V2][U], or three Linear
                POSITION items (X, Y, Z) [D][A], machine coordinates first (coordinateSystemIdRef [D])
  limits        LinearPositive/NegativeLimit lists [C][V1], or per-axis items [V2][U]
  software      "REL-100.20.000.1110" [C] or "100.20.000.1110"
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field

UNAVAILABLE = ("", "UNAVAILABLE")


def local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


# ---------------------------------------------------------------- /probe
@dataclass(frozen=True)
class DataItem:
    id: str
    name: str
    type: str
    sub_type: str
    category: str
    component: str  # the component's name (or its element name), e.g. "Controller", "X"
    units: str = ""  # MILLIMETER [V1] ...; the standard reports in its own units whatever the control uses
    coord: str = ""  # MACHINE / WORK / OBJECT from coordinateSystem or coordinateSystemIdRef [D], else ""

    def public(self) -> dict:
        return {"id": self.id, "name": self.name, "type": self.type, "subType": self.sub_type,
                "category": self.category, "component": self.component, "units": self.units, "coord": self.coord}


@dataclass(frozen=True)
class Probe:
    manufacturer: str = ""
    model: str = ""
    serial: str = ""
    software: str = ""
    machine_type: str = ""
    description: str = ""
    device_name: str = ""
    uuid: str = ""
    sender: str = ""
    version: str = ""
    items: tuple[DataItem, ...] = ()
    formats: dict = field(default_factory=dict)  # field -> which variant matched
    netshare: str = ""  # Description@netshareHostname [V2][U]: the control's Net Share name
    devices: tuple[str, ...] = ()  # every machine the agent serves (names), the chosen one included

    def item_ids(self) -> list[str]:
        return sorted(i.id for i in self.items if i.id)


def software_of(s: str) -> str:
    """'REL-100.20.000.1110' / 'Rel 100.20' / '100.20.000.1110' -> '100.20.000.1110'."""
    s = (s or "").strip()
    return re.sub(r"^(REL|RELEASE|VER|VERSION)[-\s:]*", "", s, flags=re.I).strip()


_TEXT_PATTERNS = {
    "serial": re.compile(r"\b(?:S/?N|SERIAL(?:\s*NUMBER)?)[\s:#.-]*([A-Z0-9-]{3,})", re.I),
    "software": re.compile(r"\b(?:REL|VER(?:SION)?|SOFTWARE)[\s:-]*([A-Z]?\d+(?:\.\d+)+[A-Z]?)", re.I),
    "model": re.compile(r"\b((?:VF|UMC|DM|DT|TM|MINIMILL|VM|GR|EC|ST|DS|TL|GM|VC|OM|CM)-?\d*[A-Z0-9-]*)\b", re.I),
}


def _components(root: ET.Element):
    """(component name, element) for every element, the name of the nearest component above."""
    out = []

    def walk(e: ET.Element, comp: str) -> None:
        tag = local(e.tag)
        name = comp
        if e.get("id") and tag not in ("DataItem", "Description") and e.find("./*") is not None:
            name = e.get("name") or tag
        out.append((name, e))
        for c in e:
            walk(c, name)
    walk(root, "")
    return out


def _root(xml: str) -> ET.Element:
    return ET.fromstring((xml or "").lstrip())  # a reply that starts with a blank line still reads


def _pick_device(devs: list[ET.Element], want: str | None = None) -> tuple[ET.Element | None, str]:
    """The machine this reader is for, and how it was chosen. An <Agent> element (MTConnect 1.7+, [D])
    is not a <Device>, so it is never picked."""
    if not devs:
        return None, "no Device"
    if want:
        hit = next((d for d in devs if want in (d.get("name"), d.get("uuid"), d.get("id"))), None)
        if hit is not None:
            return hit, "named"
    if len(devs) == 1:
        return devs[0], "only device"

    def maker(d):
        de = next((e for e in d if local(e.tag) == "Description"), None)
        return " ".join([(de.get("manufacturer") or "") if de is not None else "", "".join(de.itertext()) if de is not None else ""])
    haas = [d for d in devs if "haas" in maker(d).lower()]
    if haas:
        return haas[0], f"Haas among {len(devs)} devices"
    return devs[0], f"first of {len(devs)} devices"


def parse_probe(xml: str, device: str | None = None) -> Probe:
    root = _root(xml)
    header = next((e for e in root.iter() if local(e.tag) == "Header"), None)
    devs = [e for e in root.iter() if local(e.tag) == "Device"]
    device_el, how = _pick_device(devs, device)
    scope = device_el if device_el is not None else root
    desc = next((e for e in scope.iter() if local(e.tag) == "Description"), None)
    da = dict(desc.attrib) if desc is not None else {}
    dv = dict(device_el.attrib) if device_el is not None else {}
    text = " ".join("".join(desc.itertext()).split()) if desc is not None else ""
    formats: dict[str, str] = {"device": how}
    got: dict[str, str] = {}
    for key, attrs in (("manufacturer", ("manufacturer",)), ("model", ("model",)),
                       ("serial", ("serialNumber", "serialnumber", "serial")),
                       ("software", ("softwareVersion", "softwareversion"))):
        for where, d in (("Description@", da), ("Device@", dv)):
            a = next((a for a in attrs if d.get(a)), None)
            if a:
                got[key], formats[key] = d[a], f"{where}{a}"
                break
    for key in ("software",):  # MTConnect 2.x: <Configuration><SoftwareVersion>.. or a SoftwareVersion element
        if key not in got:
            e = next((e for e in scope.iter() if local(e.tag) in ("SoftwareVersion", "FirmwareVersion")), None)
            if e is not None and (e.text or "").strip():
                got[key], formats[key] = e.text.strip(), f"<{local(e.tag)}>"
    for key, rx in _TEXT_PATTERNS.items():
        if key not in got and text:
            m = rx.search(text)
            if m:
                got[key], formats[key] = m.group(1), "Description text"
    systems = {e.get("id"): (e.get("type") or "").upper() for e in scope.iter() if local(e.tag) == "CoordinateSystem"}

    def coord(e: ET.Element) -> str:
        return (e.get("coordinateSystem") or systems.get(e.get("coordinateSystemIdRef") or "", "")).upper()
    items = tuple(DataItem(e.get("id") or "", e.get("name") or "", e.get("type") or "", e.get("subType") or "",
                           e.get("category") or "", comp, e.get("units") or "", coord(e))
                  for comp, e in _components(scope) if local(e.tag) == "DataItem")
    units = sorted({i.units for i in items if i.units and i.type in ("POSITION", "PATH_POSITION")})
    if units:
        formats["position_units"] = ",".join(units)
    return Probe(manufacturer=got.get("manufacturer", ""), model=got.get("model", ""), serial=got.get("serial", ""),
                 software=software_of(got.get("software", "")), machine_type=da.get("machineType", ""),
                 description=text, device_name=dv.get("name", ""), uuid=dv.get("uuid", ""),
                 sender=(header.get("sender") if header is not None else "") or "",
                 version=(header.get("version") if header is not None else "") or "", items=items, formats=formats,
                 netshare=da.get("netshareHostname", ""), devices=tuple(d.get("name") or d.get("id") or "" for d in devs))


# ---------------------------------------------------------------- /current
@dataclass(frozen=True)
class Obs:
    id: str
    name: str
    tag: str  # the element's local name, e.g. "PathPosition", "Position", "Execution"
    sub_type: str
    component: str  # the ComponentStream's name
    text: str
    el: ET.Element


class Current:
    """A /current page, looked up by id first, then name, then type. probe: the same agent's /probe,
    so that only the chosen machine's DeviceStream is read when the agent serves several [D], and
    position items are told apart by coordinate system."""

    def __init__(self, xml: str, probe: Probe | None = None) -> None:
        root = _root(xml)
        self.root = root
        self.probe = probe
        header = next((e for e in root.iter() if local(e.tag) == "Header"), None)
        self.sender = (header.get("sender") if header is not None else "") or ""
        self.obs: list[Obs] = []
        streams = [e for e in root.iter() if local(e.tag) == "DeviceStream"]
        scope = root
        if len(streams) > 1:
            want = {probe.device_name, probe.uuid} - {""} if probe is not None else set()
            pick = next((d for d in streams if {d.get("name"), d.get("uuid")} & want), None)
            if pick is None:  # no probe: the stream that is not the agent's own
                pick = next((d for d in streams if d.get("name") != "Agent"), streams[0])
            scope = pick
        self.device = scope.get("name") or ""
        for cs in (e for e in scope.iter() if local(e.tag) == "ComponentStream"):
            comp = cs.get("name") or cs.get("component") or ""
            for e in cs.iter():
                if e.get("dataItemId"):
                    t = " ".join("".join(e.itertext()).split())
                    self.obs.append(Obs(e.get("dataItemId"), e.get("name") or "", local(e.tag), e.get("subType") or "",
                                        comp, t, e))
        if not self.obs:  # no ComponentStream wrapper (seen in hand-made test pages)
            for e in scope.iter():
                if e.get("dataItemId"):
                    self.obs.append(Obs(e.get("dataItemId"), e.get("name") or "", local(e.tag), e.get("subType") or "",
                                        "", " ".join("".join(e.itertext()).split()), e))
        self.by_id = {o.id: o for o in self.obs}
        self.used: dict[str, str] = {}  # what -> how it was found (for the capture's format record)
        self.meta = {i.id: i for i in probe.items} if probe is not None else {}

    def find(self, what: str, ids=(), names=(), tags=(), sub_type: str | None = None, component: str | None = None) -> Obs | None:
        for i in ids:
            if i in self.by_id:
                self.used[what] = f"id {i}"
                return self.by_id[i]
        low = {n.lower() for n in names}
        for o in self.obs:
            if o.name and o.name.lower() in low:
                self.used[what] = f"name {o.name}"
                return o
        for o in self.obs:
            if o.tag in tags and (sub_type is None or o.sub_type in ("", sub_type)) and \
                    (component is None or o.component.upper() == component.upper()):
                self.used[what] = f"type {o.tag}{'/' + component if component else ''}"
                return o
        return None

    def text(self, what: str, **kw) -> str | None:
        o = self.find(what, **kw)
        if o is None or o.text in UNAVAILABLE:
            return None
        return o.text


def floats(s: str | None) -> tuple[list[float | None], str]:
    """'1.0,2.0,3.0' (comma [C]) or '1.0 2.0 3.0' (space, the standard) -> ([1.0, 2.0, 3.0], how)."""
    s = (s or "").strip()
    if not s:
        return [], "empty"
    how = "comma" if "," in s else "space" if re.search(r"\S\s+\S", s) else "single"
    parts = s.split(",") if how == "comma" else s.split()
    out: list[float | None] = []
    for x in parts:
        try:
            out.append(float(x.strip()))
        except ValueError:
            out.append(None)
    return out, how


# The Haas ids are from the captures [C][V1][V2][U]; names and types are the fallbacks.
ITEMS = {
    "execution": dict(ids=("rstat",), names=("RunStatus", "Execution"), tags=("Execution",)),
    "program": dict(ids=("ncprog",), names=("Program",), tags=("Program",)),
    "mode": dict(ids=("mode",), names=("Mode", "ControllerMode"), tags=("ControllerMode",)),
    "parts": dict(ids=("m30c1",), names=("M30Counter1", "PartCount"), tags=("PartCount",)),
    "rpm": dict(ids=("sspeed",), names=("SpindleSpeed", "RotaryVelocity"), tags=("SpindleSpeed", "RotaryVelocity")),
    "position": dict(ids=("xyzact",), names=("XYZActual",), tags=("PathPosition",), sub_type="ACTUAL"),
    "pos_limit": dict(ids=("linearposlimit",), names=("LinearPositiveLimit",)),
    "neg_limit": dict(ids=("linearneglimit",), names=("LinearNegativeLimit",)),
    "max_rpm": dict(ids=("maxpurchspindlesp",), names=("MaxPurchSpindleSpeed",)),
    "pocket": dict(ids=("pocket",), names=("Pocket",)),
    "alarms": dict(ids=("aalarms",), names=("ActiveAlarms",)),
    "dimensioning": dict(ids=("dimensioning",), names=("Dimensioning",)),  # Setting 9 [V1][V2][U]
    "probe_type": dict(ids=("probetype",), names=("ProbeType",)),  # per tool, the tool offsets' Probe Type column [V1][U]
    "tool_type": dict(ids=("tooltype",), names=("ToolType",)),
    "edge_measure": dict(ids=("edgemeasure",), names=("EdgeMeasure",)),
    "availability": dict(ids=("avail",), names=("Availability",), tags=("Availability",)),
}


def item(cur: Current, what: str) -> str | None:
    return cur.text(what, **ITEMS[what])


def _axis_item(cur: Current, what: str, a: str, kind: str) -> str | None:
    """A per-axis Haas item [V2][U]: x_axis_actual_position, x_axis_linear_limit_positive, ..."""
    lo = a.lower()
    return cur.text(f"{what}_{a}", ids=(f"{lo}_axis_{kind}",), names=(f"{a}_Axis_{kind.title()}",))


def _linear(cur: Current, a: str) -> str | None:
    """X / Y / Z as Linear POSITION items [D][A], machine coordinates before work coordinates."""
    cands = [o for o in cur.obs if o.tag == "Position" and o.component.upper() == a and o.sub_type in ("", "ACTUAL")]
    if not cands:
        return None

    def rank(o: Obs) -> tuple:
        c = cur.meta[o.id].coord if o.id in cur.meta else ""
        nm = (o.name or o.id).lower()
        return (0 if c == "MACHINE" else 2 if c in ("WORK", "OBJECT") else 1,
                0 if nm.endswith(("abs", "act")) else 2 if nm.endswith("pos") else 1)
    for o in sorted(cands, key=rank):
        if o.text not in UNAVAILABLE:
            c = cur.meta[o.id].coord if o.id in cur.meta else ""
            cur.used[f"position_{a}"] = f"Linear {o.id}" + (f" ({c.lower()} coordinates)" if c else "")
            return o.text
    return None


def position(cur: Current) -> tuple[float, float, float] | None:
    """Machine position, mm: one PATH_POSITION list [C][V1], per-axis PathPosition items [V2][U], or
    X / Y / Z Linear POSITION items in machine coordinates [D][A]."""
    o = cur.find("position", ids=ITEMS["position"]["ids"], names=ITEMS["position"]["names"])
    vals, how = floats(o.text if o is not None and o.text not in UNAVAILABLE else None)
    if len(vals) >= 3 and None not in vals[:3]:
        cur.used["position_list"] = how
        return (vals[0], vals[1], vals[2])
    for name, get in (("per-axis Haas items", lambda a: _axis_item(cur, "position", a, "actual_position")),
                      ("three Linear items", lambda a: _linear(cur, a))):
        xyz = [(floats(get(a))[0] or [None])[0] for a in "XYZ"]
        if None not in xyz:
            cur.used["position_list"] = name
            return (xyz[0], xyz[1], xyz[2])
    o = cur.find("position_path", tags=("PathPosition",), sub_type="ACTUAL")  # a standard path position, last
    vals, how = floats(o.text if o is not None and o.text not in UNAVAILABLE else None)
    if len(vals) >= 3 and None not in vals[:3]:
        cur.used["position_list"] = f"PathPosition {o.id} ({how})"
        return (vals[0], vals[1], vals[2])
    return None


def limits(cur: Current) -> tuple[list, list, str] | None:
    """(positive, negative, how): the soft limits per axis X Y Z in mm, from the lists [C][V1] or the
    per-axis items [V2][U]. None when the agent publishes neither."""
    hi, lo = floats(item(cur, "pos_limit"))[0], floats(item(cur, "neg_limit"))[0]
    if len(hi) >= 3 and len(lo) >= 3:
        return hi[:3], lo[:3], "lists"
    hi = [(floats(_axis_item(cur, "pos_limit", a, "linear_limit_positive"))[0] or [None])[0] for a in "XYZ"]
    lo = [(floats(_axis_item(cur, "neg_limit", a, "linear_limit_negative"))[0] or [None])[0] for a in "XYZ"]
    if any(v is not None for v in hi + lo):
        return hi, lo, "per-axis items"
    return None


def control_units(cur: Current) -> tuple[str | None, str]:
    """('inch' | 'mm' | None, how): the control's Setting 9 as the agent publishes it (Dimensioning
    [V1][V2][U]). The coding 0 = inch, 1 = mm is UNVERIFIED: Setting 9's page lists INCH then MM,
    and every real sample (US shops) says 0. The agent's own values stay in millimetres either way."""
    v = item(cur, "dimensioning")
    if v is None:
        return None, "not published"
    t = v.strip().upper()
    if t in ("0", "INCH", "IN"):
        return "inch", f"Dimensioning {v} (0 = inch, unverified)"
    if t in ("1", "MM", "METRIC"):
        return "mm", f"Dimensioning {v} (1 = mm, unverified)"
    return None, f"Dimensioning {v!r} not understood"


def probing(cur: Current) -> dict:
    """What the tool table says about probing [V1][U]: tools set to be measured by the tool setter
    (Probe Type 1 or 2 measure length, Haas WIPS operation), tools of type PROBE, edge heights set."""
    pt = [int(v) for v in floats(item(cur, "probe_type"))[0] if v is not None]
    types = [t.strip().upper() for t in (item(cur, "tool_type") or "").split(",") if t.strip()]
    edge = [v for v in floats(item(cur, "edge_measure"))[0] if v]
    return {"published": item(cur, "probe_type") is not None,
            "tools_probe_type": [i + 1 for i, v in enumerate(pt) if v > 0],
            "probe_type_values": sorted({v for v in pt if v > 0}),
            "probe_tools": [i + 1 for i, t in enumerate(types) if "PROBE" in t],
            "edge_measure_set": len(edge)}


def alarms(cur: Current) -> list[dict]:
    """Haas's ActiveAlarms message [C], else standard Condition Fault elements."""
    o = cur.find("alarms", **ITEMS["alarms"])
    out = []
    if o is not None:
        out = [{"code": _int(a.get("alarmNumber") or a.get("nativeCode")), "text": " ".join("".join(a.itertext()).split())}
               for a in o.el.iter() if local(a.tag) == "Alarm"]
        if out:
            cur.used["alarm_format"] = "Haas <Alarm alarmNumber>"
            return out
    for o in cur.obs:
        if o.tag == "Fault" and (o.text or o.el.get("nativeCode")):
            out.append({"code": _int(o.el.get("nativeCode")), "text": o.text or o.el.get("nativeCode") or ""})
    if out:
        cur.used["alarm_format"] = "Condition Fault"
    return out


def _int(s) -> int:
    try:
        return int(float(s))
    except (TypeError, ValueError):
        return 0


def options(cur: Current, probe: Probe | None = None) -> dict[str, str]:
    """Every item of the control's options / features component, name -> value as the control says it."""
    comps = {"Controloptionsfeatures", "ControlOptionsFeatures", "Options", "Features",
             "Coolant", "AuxiliaryEquipment"}  # [V1][V2][U]: what is purchased and what is fitted
    out = {}
    for o in cur.obs:
        if o.component in comps or o.component.lower() in {c.lower() for c in comps}:
            out[o.name or o.id] = o.text
    if not out and probe is not None:  # the probe says what the options are even when /current is thin
        for i in probe.items:
            if i.component.lower() in {c.lower() for c in comps}:
                out[i.name or i.id] = ""
    return out
