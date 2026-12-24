"""Cutters and starting feeds for aluminium on the Shapeoko 4 (router, belt drive).

Feeds are conservative starting points scaled from Carbide 3D's published Shapeoko
chart for 6061 (1/8" 2-flute, 1/4" 2-flute, 90 deg V-bit) and checked against chip load.
Jamie confirms the tool and the router dial before a cut; the job prints both.
"""
from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass(frozen=True)
class Tool:
    key: str
    name: str
    kind: str  # "flat", "vee", "ball", "drill" (twist drill) or "spot" (spot drill)
    dia: float  # mm: cutting diameter (vee: largest diameter)
    flutes: int
    flute_len: float  # mm
    angle: float = 0.0  # vee: included angle; drill / spot: point angle, degrees
    # cutting data for 6061 (mm, mm/min)
    feed: float = 600.0
    plunge: float = 150.0
    doc: float = 0.25  # depth per pass
    stepover: float = 0.4  # fraction of diameter (pocketing)
    router_dial: str = "1 (~10k rpm)"
    # the tool assembly as the shop holds it (intent.toollib); None / 0 = not recorded (catalog tools)
    stickout_mm: float | None = None   # collet face to tip
    runout_um: float = 0.0             # measured TIR at the tip
    holder: str = ""                   # router-collet | er-collet | shrink-fit | other
    helix_deg: float | None = None     # recorded only: no effect on the plan yet
    compliance_mm_per_n: float | None = None  # measured on this assembly (Learn), at stickout_mm
    compliance_source: str = ""
    tool_material: str = ""            # carbide | HSS | cobalt | diamond (the library's); "" = not recorded

    @property
    def r(self) -> float:
        return self.dia / 2

    def vee_k(self) -> float:
        """Vee: half-width per mm of depth (1.0 for 90 deg)."""
        return math.tan(math.radians(self.angle / 2))

    def chip_load(self, rpm: float) -> float:
        return self.feed / (rpm * self.flutes)


TOOLS = {
    "102": Tool("102", '#102 1/8" 2-flute flat', "flat", 3.175, 2, 12.7,
                feed=600.0, plunge=120.0, doc=0.25, stepover=0.35),
    "201": Tool("201", '#201 1/4" 3-flute flat', "flat", 6.35, 3, 19.0,
                feed=900.0, plunge=150.0, doc=0.3, stepover=0.35),
    "112": Tool("112", '#112 1/16" 2-flute flat', "flat", 1.5875, 2, 6.35,
                feed=400.0, plunge=80.0, doc=0.15, stepover=0.35),
    # Jamie's shop (photos 2026-12-18): #101, #102, #201, #251 (downcut, wood only), #302, #501, #502
    "302": Tool("302", '#302 1/2" 60 deg V-cutter', "vee", 12.7, 2, 11.1, angle=60.0,
                feed=450.0, plunge=90.0, doc=0.2, stepover=0.4),
    "501": Tool("501", '#501 60 deg PCB engraver, 0.005" tip', "vee", 3.175, 1, 3.0, angle=60.0,
                feed=250.0, plunge=60.0, doc=0.1, stepover=0.4),
    "502": Tool("502", '#502 40 deg PCB engraver, 0.0025" tip', "vee", 3.175, 1, 3.0, angle=40.0,
                feed=200.0, plunge=50.0, doc=0.08, stepover=0.4),
    # a ball nose (Carbide 3D #101): "ball", so nothing plans it as a flat end mill (audit 1, C8)
    "101": Tool("101", '#101 1/8" 2-flute ball', "ball", 3.175, 2, 12.7,
                feed=500.0, plunge=100.0, doc=0.2, stepover=0.2),
    "301": Tool("301", '#301 1/4" 90 deg V-bit', "vee", 6.35, 2, 6.35, angle=90.0,
                feed=500.0, plunge=100.0, doc=0.25, stepover=0.4),
}

RAPID_XY = 2000.0  # mm/min, sent as G1: our sender never sends G0
RAPID_Z = 500.0
SAFE_Z = 3.0  # above the top of the stock
