"""MTConnect replies from a Haas agent (/probe, /current), read tolerantly.

What we have seen is one capture (a VF-4 on REL-100.20 [C] in haas_proto) plus the MTConnect
standard. Every place where a real agent could plausibly differ is read both ways, and the way
that matched is reported, so a capture from another control confirms the format without a
code change:

  namespace     any MTConnect version (1.2 .. 2.x) and any prefix: tags are matched by local name
  identity      Description attributes (model, serialNumber, manufacturer, softwareVersion) [C];
                the same names on the Device element; Description text ("Haas VF-2 S/N 123");
                a SoftwareVersion / Configuration element (MTConnect 2.x)
  data items    by id (Haas's own ids, as captured), else by name, else by type (+ subType)
  value lists   comma separated [C] or space separated (the standard's PATH_POSITION)
  position      one PATH_POSITION "x,y,z" [C], or three Linear POSITION items (X, Y, Z)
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

    def public(self) -> dict:
        return {"id": self.id, "name": self.name, "type": self.type, "subType": self.sub_type,
                "category": self.category, "component": self.component}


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


def parse_probe(xml: str) -> Probe:
    root = ET.fromstring(xml)
    header = next((e for e in root.iter() if local(e.tag) == "Header"), None)
    device = next((e for e in root.iter() if local(e.tag) == "Device"), None)
    desc = next((e for e in root.iter() if local(e.tag) == "Description"), None)
    da = dict(desc.attrib) if desc is not None else {}
    dv = dict(device.attrib) if device is not None else {}
    text = " ".join("".join(desc.itertext()).split()) if desc is not None else ""
    formats: dict[str, str] = {}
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
            e = next((e for e in root.iter() if local(e.tag) in ("SoftwareVersion", "FirmwareVersion")), None)
            if e is not None and (e.text or "").strip():
                got[key], formats[key] = e.text.strip(), f"<{local(e.tag)}>"
    for key, rx in _TEXT_PATTERNS.items():
        if key not in got and text:
            m = rx.search(text)
            if m:
                got[key], formats[key] = m.group(1), "Description text"
    items = tuple(DataItem(e.get("id") or "", e.get("name") or "", e.get("type") or "", e.get("subType") or "",
                           e.get("category") or "", comp)
                  for comp, e in _components(root) if local(e.tag) == "DataItem")
    return Probe(manufacturer=got.get("manufacturer", ""), model=got.get("model", ""), serial=got.get("serial", ""),
                 software=software_of(got.get("software", "")), machine_type=da.get("machineType", ""),
                 description=text, device_name=dv.get("name", ""), uuid=dv.get("uuid", ""),
                 sender=(header.get("sender") if header is not None else "") or "",
                 version=(header.get("version") if header is not None else "") or "", items=items, formats=formats)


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
    """A /current page, looked up by id first, then name, then type."""

    def __init__(self, xml: str) -> None:
        root = ET.fromstring(xml)
        self.root = root
        header = next((e for e in root.iter() if local(e.tag) == "Header"), None)
        self.sender = (header.get("sender") if header is not None else "") or ""
        self.obs: list[Obs] = []
        for cs in (e for e in root.iter() if local(e.tag) == "ComponentStream"):
            comp = cs.get("name") or cs.get("component") or ""
            for e in cs.iter():
                if e.get("dataItemId"):
                    t = " ".join("".join(e.itertext()).split())
                    self.obs.append(Obs(e.get("dataItemId"), e.get("name") or "", local(e.tag), e.get("subType") or "",
                                        comp, t, e))
        if not self.obs:  # no ComponentStream wrapper (seen in hand-made test pages)
            for e in root.iter():
                if e.get("dataItemId"):
                    self.obs.append(Obs(e.get("dataItemId"), e.get("name") or "", local(e.tag), e.get("subType") or "",
                                        "", " ".join("".join(e.itertext()).split()), e))
        self.by_id = {o.id: o for o in self.obs}
        self.used: dict[str, str] = {}  # what -> how it was found (for the capture's format record)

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


# The Haas ids are from the VF-4 capture [C]; names and types are the fallbacks.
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
}


def item(cur: Current, what: str) -> str | None:
    return cur.text(what, **ITEMS[what])


def position(cur: Current) -> tuple[float, float, float] | None:
    """Machine position, mm: one PATH_POSITION list [C], or X / Y / Z Linear POSITION items."""
    vals, how = floats(item(cur, "position"))
    if len(vals) >= 3 and None not in vals[:3]:
        cur.used["position_list"] = how
        return (vals[0], vals[1], vals[2])
    xyz = []
    for a in "XYZ":
        t = cur.text(f"position_{a}", ids=(f"{a}act", f"{a.lower()}act", f"{a}pos", f"{a.lower()}pos"),
                     names=(f"{a}act", f"{a}abs", f"{a}pos"), tags=("Position",), sub_type="ACTUAL", component=a)
        v, _ = floats(t)
        xyz.append(v[0] if v else None)
    if None in xyz:
        return None
    cur.used["position_list"] = "three Linear items"
    return (xyz[0], xyz[1], xyz[2])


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
    comps = {"Controloptionsfeatures", "ControlOptionsFeatures", "Options", "Features"}
    out = {}
    for o in cur.obs:
        if o.component in comps or o.component.lower() in {c.lower() for c in comps}:
            out[o.name or o.id] = o.text
    if not out and probe is not None:  # the probe says what the options are even when /current is thin
        for i in probe.items:
            if i.component.lower() in {c.lower() for c in comps}:
                out[i.name or i.id] = ""
    return out
