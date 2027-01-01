"""The outcome spec: what must be achieved, not what the machine should do.

A job is a stock, a material, the tools on hand (keys of cam.tools.TOOLS) and features.
Each feature has geometry and an intent:

    tolerance_mm   size tolerance on the walls it forms (+/-)
    finish         "rough" | "standard" | "fine" | {"ra_um": x}
    priority       "balanced" (default) | "time" | "accuracy" | "tool_life"
                   time: fastest plan inside the tolerance; balanced: of the plans at most 2x
                   the fastest, the fastest that keeps >= 25 % of the tolerance as margin, else
                   the one with the most margin;
                   accuracy: most margin (least predicted error); tool_life: least wear
    keep_out       [[x0, y0, x1, y1], ...] the toolpath may not enter (work mm, top view)
    max_tool_wear  fraction of the tool's life this feature may use (0-1)

Per-job `defaults` fill any intent field a feature leaves out.

Geometry kinds (work mm, stock lower-left at 0,0, top face Z 0):
    pocket  {"rect": [x0, y0, x1, y1]} or {"polygon": [[x, y], ...]} or
            {"text": "ABC", "cap_height": 8, "x": 10, "y": 10, "font": "sans"}; optional "islands": [[x0,y0,x1,y1] | [[x, y], ...], ...]
            (each a rectangle or a polygon left standing inside the pocket)
    bore    {"cx", "cy", "dia"}
    slot    {"a": [x, y], "b": [x, y]}   (full-width, the tool's own diameter)
    profile {"rect"|"polygon": ...} the part outline; options: side "outside"|"inside",
            tabs {count, width, height}, lead {"in": "ramp", "out": "retrace"}, climb (bool).
            Cuts through the stock (depth up to stock z + 0.3) with a flat end mill.
    face    {"rect": ...} (default: the whole stock top); a flat end mill skims `depth`.
    engrave {"text", "cap_height", "x", "y"} (glyph outlines as centrelines) or
            {"paths": [[[x, y], ...], ...]} (open or closed polylines); V-bit or small flat.
    vcarve  {"text", ...} | {"polygon"} | {"rect"}, optional "islands": a V-bit carves the region, its depth set
            by the local width (sharp walls); depth = the deepest it may go (flat floor there).
    chamfer {"paths": ...} | {"rect"} | {"polygon"} (the edges); options.width = chamfer leg
            in mm; a V-bit along the edge at depth = width / tan(half angle).

Pins (optional, per feature): "pin": {"tool", "dial", "ap", "ae", "strategy", "feed"} fix any
of the solver's choices. The solver plans the rest, explains the cost against the unpinned
plan, and refuses (with the reason) a pin that breaks the tolerance or a safety gate.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any

from shapely.geometry import LineString, Point, Polygon, box
from shapely.ops import unary_union

FINISHES = ("rough", "standard", "fine")
PRIORITIES = ("balanced", "time", "accuracy", "tool_life")
KINDS = ("pocket", "bore", "slot", "profile", "face", "engrave", "vcarve", "chamfer")
FLAT_ONLY = ("pocket", "bore", "slot", "profile", "face")   # flat end mill kinds
VEE_ONLY = ("vcarve", "chamfer")                            # V-bit kinds (engrave: either)
PIN_KEYS = ("tool", "dial", "ap", "ae", "strategy", "feed")
SIDES = ("outside", "inside")
OPTION_KEYS = {"profile": {"side", "tabs", "lead", "climb"}, "chamfer": {"width"}, "vcarve": set(),
               "engrave": set(), "face": set(), "pocket": set(), "bore": set(), "slot": set()}
BALANCED_MARGIN = 0.25    # "balanced" keeps at least this share of the tolerance unused ...
BALANCED_TIME_CAP = 2.0   # ... among plans no slower than this multiple of the fastest


@dataclass(frozen=True)
class Material:
    key: str
    kt: float          # N/mm^2 tangential specific cutting force (edge_model.KT reads it from here)
    vc_max: float      # m/min: dry carbide surface-speed ceiling (tool heat)
    fz_scale: float    # chip-load ceiling relative to 6061
    h_min: float       # mm: smallest chip that cuts rather than rubs
    source: str
    label: str = ""
    group: str = "Metals"
    confidence: str = "estimated"   # estimated: a cited figure | default: no citation, a starting guess
    margin: float = 0.3             # relative uncertainty on kt (and the force it predicts)


# Values without a citation are confidence "default" with a wide margin: the solver widens its
# force uncertainty by `margin` and says the material is a guess. A test cut replaces them.
NO_CITE = ("no citation: Studio's starting estimate (order of magnitude for the material class); "
           "treat as a guess until a test cut on scrap or a Learn test measures it")
DEFAULT_MARGIN = 0.8

# ---------------------------------------------------------------- how the cited values are converted
#
# One source per field: Machinery's Handbook 27th ed. (MH) wherever it has the figure; every
# exception says so in its source string.
#
# kt is used as a RATIO to 6061 (model.cut_k scales the measured 6061 force coefficient by
# kt / 750) and absolutely only in the spindle-power ceiling. So a cited kt is the material's
# figure over the SAME SOURCE's 6061-class figure, times the library's 6061 kt (750).
#   MH unit power Kp (Tables 3a/3b, pp. 1084-1086; hp min/in^3, x2.73 = N/mm^2):
#       kt = 750 * Kp / 0.33   (0.33 = MH "Aluminum, rolled (hard)", the 6061 row). MH applies one
#       feed factor C to every material, so it cancels in the ratio.
#   Exception, ISCAR VDI 3323 kc = kc1.1 * h^-mc where MH has no row (Ti-6Al-4V):
#       kt = 750 * kc1.1 H_REF^-mc / (800 H_REF^-0.25)   (800 / 0.25 = ISCAR "Aluminum wrought, hardenable").
#   Exception, wood and PTFE (MH has none), linear mechanistic models F/b = Ks h + Int (N/mm of edge):
#       k = Ks + Int / H_REF, then kt = 750 * k / (800 H_REF^-0.25).
# H_REF = 0.05 mm: the thinnest mean chip the wood papers measured (Goli 2018: 0.041-0.091 mm).
#
# vc_max and fz_scale for metals: MH carbide end-milling tables (Table 10 aluminium p. 1044,
# Table 11 carbon and alloy steels pp. 1045-1048, Table 12 tool steels p. 1049, Table 13
# stainless p. 1050, Table 14 ferrous cast metals p. 1052). Each row gives two feed/speed pairs
# for a 1 in 3-flute end mill, full slot, ~45 min tool life: "Opt." (the heavier feed) and "Avg."
# (the faster speed). The same rule for every material:
#       vc_max   = the uncoated-carbide end-milling Avg. speed (fpm x 0.3048 m/min)
#       fz_scale = the uncoated-carbide end-milling Opt. feed / aluminium's Opt. feed (15)
# Where a material's row has a blank at its own hardness, the nearest hardness band of the same
# row that has the figure is used (named in the source). Where MH has no milling row at all
# (copper alloys, titanium, A2, 12L14), Harvey Tool's general machining guidelines are the
# fallback: top of its carbide SFM range, and its chip loads summed over its 8 diameters over its
# 6061 row. Wood and plastics: AXYZ router chip loads over its aluminium column.
# h_min is not in any of these sources: it is carried from the existing entry named in the source.
H_REF = 0.05
MH = "Machinery's Handbook 27th ed. (Industrial Press 2004)"
MH_KP = f"{MH} Table 3a/3b Power Constants Kp, pp. 1084-1086"
ISCAR = ("ISCAR catalogue p. 1112 'Material Groups' (DIN/ISO 513, VDI 3323) kc1.1 and mc, "
         "iscar.com/lms/wp-content/uploads/2021/04/Materials-group.pdf")
HARVEY = "Harvey Tool General Machining Guidelines, carbide end mill tables (harveytool.com/resources/general-machining-guidelines)"
AXYZ = ("AXYZ 'Typical Chip Load Values for Various Size Cutters' (reproduced at precisionboard.com/297916prec/chi), "
        "3 mm and 6 mm rows, mid-range, over its Aluminium column")
GOLI = "Goli et al. 2018, Materials 11(12):2575 (straight carbide blade, rake 25 deg)"
CURTI = ("Curti et al. 2021, Eur. J. Wood Prod. 79:667-678, Table 5 up-milling helix 0 deg, averaged over grain "
         "angle 0-180 deg (Ks_norm 0.062, Int_norm 5.32e-3 per kg/m^3)")
WOODHB = "USDA Wood Handbook FPL-GTR-190 Table 5-3a, specific gravity at 12% MC (density = SG x 1120 kg/m^3)"
NO_MH = "MH has no row"

_AL_KC11, _AL_MC = 800.0, 0.25          # ISCAR "Aluminum wrought alloy, hardenable" (6061)
_MH_AL = 0.33                            # MH "Aluminum, rolled (hard)" (6061)
_MH_AL_FOPT = 15.0                       # MH Table 10 wrought aluminium, uncoated carbide end milling, Opt. feed
_HARVEY_AL = (.001, .002, .002, .003, .004, .005, .006, .007)   # 2024/6061/7075 row, 1/8 .. 1 in


def kt_mh(kp: float) -> float:
    return round(750.0 * kp / _MH_AL)


def kt_iscar(kc11: float, mc: float) -> float:
    return round(750.0 * kc11 * H_REF ** -mc / (_AL_KC11 * H_REF ** -_AL_MC))


def kt_linear(ks: float, intercept: float) -> float:
    return round(750.0 * (ks + intercept / H_REF) / (_AL_KC11 * H_REF ** -_AL_MC), 1)


def kt_wood(sg12: float) -> float:
    rho = sg12 * 1120.0
    return kt_linear(0.062 * rho, 5.32e-3 * rho)


def sfm(x: float) -> float:
    return round(x * 0.3048)


def fz_mh(f_opt: float) -> float:
    return round(f_opt / _MH_AL_FOPT, 2)


def fz_harvey(row) -> float:
    return round(sum(row) / sum(_HARVEY_AL), 2)


_AXYZ_AL = 0.075 + 0.115                 # Aluminium column, 3 mm and 6 mm mid-range (mm)
FZ_HARDWOOD = round((0.105 + 0.255) / _AXYZ_AL, 2)
FZ_SOFTWOOD_PLY = round((0.125 + 0.305) / _AXYZ_AL, 2)
FZ_MDF = round((0.14 + 0.37) / _AXYZ_AL, 2)
FZ_SOFT_PLASTIC = round((0.125 + 0.25) / _AXYZ_AL, 2)
FZ_HARD_PLASTIC = round((0.175 + 0.275) / _AXYZ_AL, 2)

_H_STEEL = (.0005, .001, .0015, .002, .003, .004, .005, .006)   # Low Alloy 10XX, 11XX, 13XX
_H_HIGH = (.0005, .0005, .001, .001, .001, .0015, .002, .004)   # High Alloy (A-2, O1)
_H_TI = (.0005, .0005, .0005, .001, .001, .0015, .002, .004)    # Titanium alloy (6Al-4V)
_H_CU = (.001, .001, .002, .0025, .003, .004, .004, .005)       # every copper / copper alloy row

_AL_MILL = (f"{MH} Table 10 p. 1044 uncoated carbide end milling, row 'All wrought aluminum alloys, 6061-T651, "
            "5000, 6000, 7000 series' (Opt. 15/620, Avg. 8/2020 fpm)")


def _al(key, label, kp, kp_row, note=""):
    return Material(key, kt_mh(kp), sfm(2020), fz_mh(15), 0.004,
                    f"kt: {MH_KP}, '{kp_row}' Kp {kp:g}{note}; vc_max, fz_scale: {_AL_MILL}; h_min: carried "
                    "from 6061 (uncited)", label, "Aluminium", "estimated", 0.3)


def _wood(key, label, sg, sg_row, fz, fz_row, h_min=0.02, margin=0.5, note=""):
    return Material(key, kt_wood(sg), 2000.0, fz, h_min,
                    f"kt ({NO_MH}): {CURTI}, density from {WOODHB} ({sg_row} SG {sg:g}), k(h={H_REF:g}) over ISCAR "
                    f"Al (see H_REF){note}; fz_scale ({NO_MH}): {AXYZ}, {fz_row} column; vc_max and h_min: carried "
                    "from the wood defaults (uncited: no source gives a wood speed ceiling)",
                    label, "Wood", "estimated", margin)


MATERIALS = {
    # ------------------------------------------------------------ aluminium
    "6061": Material("6061", 750.0, sfm(2020), 1.0, 0.004,
                     f"the anchor for every ratio: kt 750 (edge_model's value, = MH Kp 0.33 'Aluminum, rolled "
                     f"(hard)', {MH_KP}); vc_max: {_AL_MILL}; fz_scale 1 by definition; h_min uncited",
                     "6061 aluminium", "Aluminium", "estimated", 0.3),
    "6082": _al("6082", "6082 aluminium", 0.33, "Aluminum, rolled (hard)"),
    "7075": _al("7075", "7075 aluminium", 0.33, "Aluminum, rolled (hard)"),
    "2024": _al("2024", "2024 aluminium", 0.33, "Aluminum, rolled (hard)"),
    "5052": _al("5052", "5052 aluminium", 0.33, "Aluminum, rolled (hard)",
                note=" (MH does not separate non-heat-treatable wrought alloys; ISCAR row 21 would give 656)"),
    "mic-6": Material("mic-6", kt_mh(0.25), sfm(2020), fz_mh(15), 0.004,
                      f"kt: {MH_KP}, 'Aluminum, cast' Kp 0.25; vc_max, fz_scale: {MH} Table 10 p. 1044, row 'All "
                      "aluminum sand and permanent mold casting alloys' (same Opt. 15/620, Avg. 8/2020 fpm as "
                      "wrought); h_min: carried from 6061 (uncited)",
                      "MIC-6 cast aluminium plate", "Aluminium", "estimated", 0.3),
    # ------------------------------------------------------------ copper alloys (MH 27 has no copper milling table)
    "brass 360": Material("brass 360", kt_mh(0.30), sfm(1500), fz_harvey(_H_CU), 0.004,
                          f"kt: {MH_KP}, 'Brass, leaded' Kp 0.30 (ISCAR row 26 gives {kt_iscar(700, 0.27):g}); "
                          f"vc_max, fz_scale ({NO_MH}: MH 27 has no copper milling table): {HARVEY}, row 'Yellow "
                          "Brass, High Lead Brass, Red Brass' 800-1500 SFM; h_min uncited",
                          "Brass 360", "Copper alloys", "estimated", 0.3),
    "bronze 932": Material("bronze 932", kt_mh(0.50), sfm(1000), fz_harvey(_H_CU), 0.004,
                           f"kt: {MH_KP}, 'Bronze, medium' Kp 0.50 (MH defines only hard 0.91 / medium 0.50; C932, a "
                           "leaded bearing bronze, assigned to medium; ISCAR row 26 gives "
                           f"{kt_iscar(700, 0.27):g}); vc_max, fz_scale ({NO_MH}): {HARVEY}, row 'Alum/Bronze, Low "
                           "Silicon Bronze' 800-1000 SFM (932 not named: assigned); h_min: carried from brass 360 "
                           "(uncited)", "Bronze 932 (SAE 660 bearing bronze)", "Copper alloys", "estimated", 0.5),
    "copper c110": Material("copper c110", kt_mh(0.91), sfm(1000), fz_harvey(_H_CU), 0.004,
                            f"kt: {MH_KP}, 'Copper (pure)' Kp 0.91 (ISCAR row 28 'Electrolytic copper' gives "
                            f"{kt_iscar(700, 0.27):g}: the sources disagree ~3x, so the margin is wide); vc_max, "
                            f"fz_scale ({NO_MH}): {HARVEY}, row 'Nickel Silver, Beryllium Copper, Oxygen-Free "
                            "Copper' 700-1000 SFM (C110 is ETP: nearest row); h_min: carried from brass 360 (uncited)",
                            "Copper C110", "Copper alloys", "estimated", 0.6),
    # ------------------------------------------------------------ steel
    "12l14 steel": Material("12l14 steel", kt_mh(0.42), sfm(735), fz_mh(7), 0.006,
                            f"kt: {MH_KP}, 'Free Machining Steels' 120-140 HB row Kp 0.42 (12L14 is not in that "
                            f"list, 1108-1132: nearest group); vc_max, fz_scale: {MH} Table 11 p. 1045 names 12L14 "
                            "('Leaded') but gives no end-milling data at any hardness, so the row of its base "
                            "composition applies, 'Plain carbon steels 1006-1026' 100-125 HB band (Opt. 7/465, Avg. "
                            "4/735 fpm), the same as 1018: 12L14 cuts more easily than 1018, not less (machinability "
                            "index 170 % against 1018's 78 %, AISI 1212 = 100 %: Engineers Edge, "
                            "engineersedge.com/materials/machinability-steel-aluminum.htm), and no source lets the "
                            "ceiling go higher; h_min: carried from 1018 (uncited)",
                            "12L14 free-machining steel", "Steel", "estimated", 0.4),
    "1018 steel": Material("1018 steel", kt_mh(0.69), sfm(735), fz_mh(7), 0.006,
                           f"kt: {MH_KP}, 'Plain Carbon Steels' 120-140 HB row Kp 0.69 (1018 at 126 HB, AZoM "
                           f"azom.com/article.aspx?ArticleID=6115); vc_max, fz_scale: {MH} Table 11 p. 1045, row "
                           "'Plain carbon steels 1006-1026' 100-125 HB band (Opt. 7/465, Avg. 4/735 fpm; 126 HB sits "
                           "on the band edge and the 125-175 band has no carbide data); h_min uncited",
                           "1018 steel", "Steel", "estimated", 0.3),
    "1045 steel": Material("1045 steel", kt_mh(0.78), sfm(435), fz_mh(7), 0.006,
                           f"kt: {MH_KP}, 'Plain Carbon Steels' 160-180 HB row Kp 0.78; vc_max, fz_scale: {MH} "
                           "Table 11 p. 1046, row 'Plain carbon steels 1027-1052', 275-375 HB band (Opt. 7/210, Avg. "
                           "4/435 fpm), the only band of that row with carbide data; h_min: carried from 1018 "
                           "(uncited)", "1045 steel (160-180 HB)", "Steel", "estimated", 0.3),
    "4140 annealed": Material("4140 annealed", kt_mh(0.69), sfm(270), fz_mh(15), 0.006,
                              f"kt: {MH_KP}, 'Alloy Steels' list incl. 4140, 180-200 HB row Kp 0.69; vc_max, "
                              f"fz_scale: {MH} Table 11 p. 1047, row 'Alloy steels 1330 ... 4140 ...' 175-225 HB "
                              "(Opt. 15/105, Avg. 8/270 fpm); h_min: carried from 1018 (uncited)",
                              "4140 annealed (180-200 HB)", "Steel", "estimated", 0.3),
    "4140 prehard": Material("4140 prehard", kt_mh(0.87), sfm(170), fz_mh(15), 0.006,
                             f"kt: {MH_KP}, 'Alloy Steels' list incl. 4140, 280-300 HB row Kp 0.87; vc_max, "
                             f"fz_scale: {MH} Table 11 p. 1047, same row, 275-325 HB (Opt. 15/45, Avg. 8/170 fpm); "
                             "h_min: carried from 1018 (uncited)",
                             "4140 prehard (280-300 HB, ~28-32 HRC)", "Steel", "estimated", 0.3),
    "a2 annealed": Material("a2 annealed", kt_mh(0.88), sfm(250), fz_harvey(_H_HIGH), 0.006,
                            f"kt: {MH_KP}, 'Tool Steel' 200-250 HB row Kp 0.88; vc_max, fz_scale: {MH} Table 12 "
                            "p. 1049 row 'Cold work, air hardening: A2' has no end-milling data, so the fallback is "
                            f"{HARVEY}, row 'High Alloy A-2/6/10, P-3/10, 01' 100-250 SFM; h_min: carried from 1018 "
                            "(uncited)", "A2 tool steel, annealed (200-250 HB)", "Steel", "estimated", 0.3),
    **{k: Material(k, kt_mh(kp), sfm(455), fz_mh(8), 0.006,
                   f"kt: {MH_KP}, 'Tool Steel' {hb} HB row Kp {kp:g}; vc_max, fz_scale: {MH} Table 12 p. 1049, row "
                   f"'{row}' (Opt. 8/235, Avg. 4/455 fpm); h_min: carried from 1018 (uncited)",
                   label, "Steel", "estimated", 0.3)
       for k, label, hb, kp, row in (("d2 annealed", "D2 tool steel, annealed (200-250 HB)", "200-250", 0.88,
                                      "Cold work, high carbon, high chromium: D2 ...' 200-250 HB"),
                                     ("o1 annealed", "O1 tool steel, annealed (175-200 HB)", "175-200", 0.75,
                                      "Cold work, oil hardening: O1 ...' 175-225 HB"))},
    "grey cast iron": Material("grey cast iron", kt_mh(0.60), sfm(855), fz_mh(5), 0.006,
                               f"kt: {MH_KP}, 'Gray Cast Iron' 180-200 HB row Kp 0.60 (ISCAR row 15 gives "
                               f"{kt_iscar(1150, 0.20):g}); vc_max, fz_scale: {MH} Table 14 p. 1052, rows 'ASTM Class "
                               "20, 25, 30, 35, 40' 120-220 HB (Opt. 5/520, Avg. 3/855 fpm); h_min: carried from 1018 "
                               "(uncited)", "Grey cast iron (class 25-30, 180-200 HB)", "Steel", "estimated", 0.4),
    # stainless: MH Kp 175-200 HB row; ISCAR row 14 austenitic gives 1735, within 6 %
    **{k: Material(k, kt_mh(0.72), sfm(585), fz_mh(7), 0.008,
                   f"kt: {MH_KP}, 'Stainless Steel' 175-200 HB row Kp 0.72 (ISCAR row 14 austenitic: "
                   f"{kt_iscar(2150, 0.20):g}); vc_max, fz_scale: {MH} Table 13 p. 1050, row '{row}' 135-185 HB "
                   f"(Opt. 7/210, Avg. 4/585 fpm); h_min{hm}", k, "Steel", "estimated", 0.3)
       for k, row, hm in (("303 stainless", "(Austenitic): 203EZ, 303, 303Se ...", ": carried from 304 (uncited)"),
                          ("304 stainless", "(Austenitic): 201, 202, 301, 302, 304 ...", " uncited"),
                          ("316 stainless", "(Austenitic): 302B, 309 ... 316, 316L ...", ": carried from 304 (uncited)"))},
    # ------------------------------------------------------------ titanium (MH 27 has no titanium milling table)
    "ti-6al-4v": Material("ti-6al-4v", kt_iscar(2110.0, 0.22), sfm(250), fz_harvey(_H_TI), 0.008,
                          f"kt ({NO_MH}: MH Kp lists only Ti-150A): {ISCAR}, row 37 'Titanium alloys, alpha+beta' "
                          f"kc1.1 2110 mc 0.22 at h {H_REF:g}; vc_max, fz_scale ({NO_MH}): {HARVEY}, row 'Titanium "
                          "Alloy ... 6AL-4V' 50-250 SFM; h_min: carried from 304 stainless (uncited)",
                          "Ti-6Al-4V", "Metals", "estimated", 0.3),
    # ------------------------------------------------------------ wood (MH has no wood rows)
    # wood: the force is far below aluminium's and scales with density (Curti 2021); the chip must
    # stay thick (a thin chip burns), so h_min is high and the chip ceiling generous
    "hard maple": _wood("hard maple", "Hard maple", 0.63, "Maple, sugar", FZ_HARDWOOD, "Hard Woods"),
    "red oak": _wood("red oak", "Red oak", 0.63, "Oak, northern red", FZ_HARDWOOD, "Hard Woods"),
    "walnut": _wood("walnut", "Black walnut", 0.55, "Walnut, black", FZ_HARDWOOD, "Hard Woods"),
    "black cherry": _wood("black cherry", "Black cherry", 0.50, "Cherry, black", FZ_HARDWOOD, "Hard Woods"),
    "white ash": _wood("white ash", "White ash", 0.60, "Ash, white", FZ_HARDWOOD, "Hard Woods"),
    "beech": _wood("beech", "American beech", 0.64, "Beech, American", FZ_HARDWOOD, "Hard Woods"),
    "yellow-poplar": _wood("yellow-poplar", "Yellow-poplar (tulipwood)", 0.42, "Yellow-poplar", FZ_HARDWOOD,
                           "Hard Woods"),
    "basswood": _wood("basswood", "Basswood", 0.37, "Basswood, American", FZ_HARDWOOD, "Hard Woods"),
    "pine": _wood("pine", "Pine (eastern white)", 0.35, "Pine, eastern white", FZ_SOFTWOOD_PLY, "Softwood / Plywood",
                  h_min=0.025),
    "mdf": Material("mdf", kt_linear(31.44, 3.36), 2000.0, FZ_MDF, 0.02,
                    f"kt ({NO_MH}): {GOLI}, Table 3 MDF Ks 31.44 N/mm^2, Int 3.36 N/mm, k(h={H_REF:g}) over ISCAR Al "
                    f"(see H_REF); fz_scale ({NO_MH}): {AXYZ}, MDF / Particle Board column; vc_max and h_min: carried "
                    "from the wood defaults (uncited)", "MDF", "Wood", "estimated", 0.5),
    "birch plywood": _wood("birch plywood", "Birch plywood", 0.62, "Birch, yellow", FZ_SOFTWOOD_PLY,
                           "Softwood / Plywood", margin=0.8,
                           note="; modelled as solid yellow birch: glue lines are not in the model (Atanasov, "
                                "df.tuzvo.sk/sites/default/files/06-02-21.pdf, measured plywood forces above solid "
                                "beech and oak), so the margin is wide"),
    # ------------------------------------------------------------ plastics (MH 27 has no plastics rows)
    # plastics: heat is the limit (they melt and weld to the flute), so vc_max is low and h_min high.
    # No citable cutting force was found for acrylic, HDPE or acetal: their kt stays a guess.
    "acrylic": Material("acrylic", 150.0, 400.0, FZ_HARD_PLASTIC, 0.02,
                        f"kt, vc_max, h_min: {NO_CITE}. fz_scale ({NO_MH}): {AXYZ}, Hard Plastics column (acrylic "
                        "assigned to hard; Harvey's acrylic row gives 1.63)", "Acrylic (cast PMMA)", "Plastics",
                        "default", DEFAULT_MARGIN),
    "hdpe": Material("hdpe", 60.0, 500.0, FZ_SOFT_PLASTIC, 0.03,
                     f"kt, vc_max, h_min: {NO_CITE}. fz_scale ({NO_MH}): {AXYZ}, Soft Plastics column (HDPE assigned "
                     "to soft)", "HDPE", "Plastics", "default", DEFAULT_MARGIN),
    "delrin": Material("delrin", 130.0, 600.0, FZ_HARD_PLASTIC, 0.02,
                       f"kt, vc_max, h_min: {NO_CITE}. fz_scale ({NO_MH}): {AXYZ}, Hard Plastics column (acetal "
                       "assigned to hard)", "Delrin (acetal)", "Plastics", "default", DEFAULT_MARGIN),
    "ptfe": Material("ptfe", kt_linear(20.33, 2.71), 500.0, FZ_SOFT_PLASTIC, 0.03,
                     f"kt ({NO_MH}): {GOLI}, Table 2 PTFE Ks 20.33 N/mm^2, Int 2.71 N/mm, k(h={H_REF:g}) over ISCAR Al "
                     f"(see H_REF); fz_scale ({NO_MH}): {AXYZ}, Soft Plastics column (PTFE assigned to soft); vc_max "
                     "and h_min: carried from hdpe (uncited)", "PTFE (Teflon)", "Plastics", "estimated", 0.5),
    # FR4: glass-fibre epoxy, abrasive: wear (vc) rather than force limits it
    "fr4": Material("fr4", 300.0, 250.0, 0.6, 0.005, NO_CITE, "PCB FR4", "Composites", "default", DEFAULT_MARGIN),
}
WOODS = tuple(k for k, m in MATERIALS.items() if m.group == "Wood")


def material_dict(m: Material) -> dict:
    return {"key": m.key, "label": m.label or m.key, "group": m.group, "kt_n_per_mm2": m.kt,
            "vc_max_m_min": m.vc_max, "fz_scale": m.fz_scale, "h_min_mm": m.h_min,
            "confidence": m.confidence, "margin": m.margin, "source": m.source}


class SpecError(ValueError):
    pass


@dataclass(frozen=True)
class Intent:
    tolerance_mm: float = 0.05
    finish: Any = "standard"
    priority: str = "balanced"
    keep_out: tuple = ()
    max_tool_wear: float = 0.25

    def finish_class(self) -> str:
        """rough|standard|fine; an Ra target maps to fine at <= 1.6 um, else standard."""
        if isinstance(self.finish, dict):
            ra = self.finish.get("ra_um")
            if not isinstance(ra, (int, float)) or ra <= 0:
                raise SpecError(f"finish Ra target must be a positive number, not {ra!r}")
            return "fine" if ra <= 1.6 else "standard"
        return self.finish


@dataclass(frozen=True)
class Feature:
    id: str
    kind: str
    geometry: dict
    depth: float
    intent: Intent
    pin: dict = field(default_factory=dict)
    options: dict = field(default_factory=dict)

    def paths(self) -> list[list[tuple[float, float]]]:
        """engrave / chamfer centrelines: given paths, or the outline rings of the region."""
        g = self.geometry
        if "paths" in g:
            return [[(float(x), float(y)) for x, y in p] for p in g["paths"]]
        from cam.geom import polys
        out = []
        for p in polys(self.region()):
            out.append(list(p.exterior.coords))
            out += [list(h.coords) for h in p.interiors]
        return out

    def region(self):
        """The closed region of rect / polygon / text geometry, its islands left standing. (A V-carve
        read this without the islands and planned to cut a logo's openings away: 2026-12-31.)"""
        g = self.geometry
        if "rect" in g:
            return self._standing(box(*g["rect"]))
        if "polygon" in g:
            return self._standing(Polygon(g["polygon"]).buffer(0))
        if "text" in g:
            from cam import geom
            from shapely import affinity
            t = geom.text(g["text"], float(g["cap_height"]), g.get("font", "sans"))
            return affinity.translate(t, float(g.get("x", 0.0)), float(g.get("y", 0.0)))
        raise SpecError(f"{self.id}: {self.kind} needs rect, polygon or text")

    def area(self):
        """Top-view region the feature removes (slot: the tool decides the width; this is the line;
        engrave / chamfer: the centrelines; profile: the part outline it cuts around)."""
        g = self.geometry
        if self.kind == "bore":
            return Point(g["cx"], g["cy"]).buffer(g["dia"] / 2, quad_segs=64)
        if self.kind == "slot":
            return LineString([tuple(g["a"]), tuple(g["b"])])
        if self.kind in ("engrave", "chamfer"):
            from shapely.geometry import MultiLineString
            return MultiLineString(self.paths())
        if self.kind in ("profile", "face"):
            return self.region()
        if "rect" in g:
            a = box(*g["rect"])
        elif "polygon" in g:
            a = Polygon(g["polygon"]).buffer(0)
        elif "text" in g:
            from cam import geom
            t = geom.text(g["text"], float(g["cap_height"]), g.get("font", "sans"))
            from shapely import affinity
            a = affinity.translate(t, float(g.get("x", 0.0)), float(g.get("y", 0.0)))
        else:
            raise SpecError(f"{self.id}: pocket needs rect, polygon or text")
        return self._standing(a)

    def _standing(self, a):
        """`a` less the geometry's islands."""
        islands = [_island(r) for r in self.geometry.get("islands") or []]
        return a.difference(unary_union(islands)) if islands else a


def _island(r):
    """An island: a rectangle [x0, y0, x1, y1] or a polygon [[x, y], ...]."""
    if len(r) == 4 and all(isinstance(v, (int, float)) for v in r):
        return box(*r)
    return Polygon([tuple(p) for p in r]).buffer(0)


@dataclass(frozen=True)
class JobSpec:
    name: str
    stock: dict          # {"x", "y", "z", "material"}
    tools: tuple         # keys of cam.tools.TOOLS
    features: tuple
    machine: str = "shapeoko-4xl"
    single_tool: bool = True  # the runner has no tool change: one tool per emitted job
    lost_motion_comp: bool = True
    deflection_comp: bool = True
    stack: Any = None         # intent.stack.Stack: what is under and around the part (None: an old job)

    @property
    def material(self) -> Material:
        return MATERIALS[self.stock["material"]]


def _intent(d: dict, base: Intent) -> Intent:
    known = {"tolerance_mm", "finish", "priority", "keep_out", "max_tool_wear"}
    extra = set(d) - known
    if extra:
        raise SpecError(f"unknown intent field(s): {', '.join(sorted(extra))}")
    it = replace(base, **{k: (tuple(tuple(r) for r in v) if k == "keep_out" else v) for k, v in d.items()})
    if not isinstance(it.tolerance_mm, (int, float)) or not 0 < it.tolerance_mm < 5:
        raise SpecError(f"tolerance_mm {it.tolerance_mm!r} must be in (0, 5) mm")
    if it.priority not in PRIORITIES:
        raise SpecError(f"priority {it.priority!r} not in {PRIORITIES}")
    if it.finish_class() not in FINISHES:
        raise SpecError(f"finish {it.finish!r} not in {FINISHES} or {{'ra_um': x}}")
    if not 0 < it.max_tool_wear <= 1:
        raise SpecError(f"max_tool_wear {it.max_tool_wear!r} must be in (0, 1]")
    for r in it.keep_out:
        if len(r) != 4 or r[2] <= r[0] or r[3] <= r[1]:
            raise SpecError(f"keep_out {r!r} must be [x0, y0, x1, y1] with x1 > x0, y1 > y0")
    return it


def _geometry(fid: str, kind: str, g: Any, stock: dict) -> dict:
    if g is None and kind == "face":
        g = {"rect": [0, 0, stock["x"], stock["y"]]}
    if not isinstance(g, dict):
        raise SpecError(f"{fid}: geometry must be an object")
    need = {"bore": ("cx", "cy", "dia"), "slot": ("a", "b")}.get(kind, ())
    miss = [k for k in need if k not in g]
    if miss:
        raise SpecError(f"{fid}: {kind} geometry needs {', '.join(miss)}")
    if kind == "bore" and not g["dia"] > 0:
        raise SpecError(f"{fid}: bore dia must be > 0")
    region = ("rect", "polygon", "text")
    if kind in ("pocket", "profile", "face", "vcarve") and not any(k in g for k in region):
        raise SpecError(f"{fid}: {kind} geometry needs rect, polygon or text")
    if kind in ("profile", "face") and "text" in g:
        raise SpecError(f"{fid}: {kind} of text is not planned: engrave or vcarve the text instead")
    if kind in ("engrave", "chamfer") and not any(k in g for k in ("paths",) + region):
        raise SpecError(f"{fid}: {kind} geometry needs paths (polylines), rect, polygon or text")
    if "paths" in g:
        ps = g["paths"]
        if (not isinstance(ps, list) or not ps or len(ps) > 2000
                or any(not isinstance(p, list) or len(p) < 2 for p in ps)):
            raise SpecError(f"{fid}: paths must be 1..2000 polylines of >= 2 [x, y] points")
        for p in ps:
            for q in p:
                if not (isinstance(q, (list, tuple)) and len(q) == 2
                        and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in q)):
                    raise SpecError(f"{fid}: path point {q!r} must be [x, y]")
    if "islands" in g:
        isl = g["islands"]
        ok = isinstance(isl, list) and len(isl) <= 2000 and all(
            isinstance(r, list) and ((len(r) == 4 and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in r))
                                     or (3 <= len(r) <= 2000 and all(isinstance(q, (list, tuple)) and len(q) == 2
                                                                    and all(isinstance(v, (int, float)) for v in q) for q in r)))
            for r in isl)
        if not ok:
            raise SpecError(f"{fid}: islands must be rectangles [x0, y0, x1, y1] or polygons [[x, y], ...]")
    if "text" in g:
        if not isinstance(g["text"], str) or not g["text"].strip() or len(g["text"]) > 200:
            raise SpecError(f"{fid}: text must be 1..200 characters")
        if not isinstance(g.get("cap_height"), (int, float)) or not 0.5 <= g["cap_height"] <= 500:
            raise SpecError(f"{fid}: text needs cap_height in [0.5, 500] mm")
        from cam.geom import FONTS
        if g.get("font", "sans") not in FONTS:
            raise SpecError(f"{fid}: text font must be one of {', '.join(FONTS)}")
    return dict(g)


def _options(fid: str, kind: str, o: Any) -> dict:
    o = dict(o or {})
    extra = set(o) - OPTION_KEYS[kind]
    if extra:
        raise SpecError(f"{fid}: unknown {kind} option(s): {', '.join(sorted(extra))}")
    if kind == "profile":
        side = o.setdefault("side", "outside")
        if side not in SIDES:
            raise SpecError(f"{fid}: profile side {side!r} not in {SIDES}")
        tabs = {"count": 4, "width": 4.0, "height": 0.6, **(o.get("tabs") or {})}
        if set(tabs) - {"count", "width", "height"}:
            raise SpecError(f"{fid}: tabs are {{count, width, height}}")
        if not (isinstance(tabs["count"], int) and 0 <= tabs["count"] <= 32):
            raise SpecError(f"{fid}: tabs.count must be an integer 0..32")
        for k, lo, hi in (("width", 0.5, 50.0), ("height", 0.1, 20.0)):
            if not isinstance(tabs[k], (int, float)) or not lo <= tabs[k] <= hi:
                raise SpecError(f"{fid}: tabs.{k} must be in [{lo}, {hi}] mm")
        o["tabs"] = tabs
        lead = {"in": "ramp", "out": "retrace", **(o.get("lead") or {})}
        if lead != {"in": "ramp", "out": "retrace"}:
            raise SpecError(f"{fid}: lead is {{\"in\": \"ramp\", \"out\": \"retrace\"}}: the cutter ramps in "
                            f"along the contour (no plunge) and retraces while lifting out; arc leads "
                            f"into uncut stock are not planned")
        o["lead"] = lead
        o["climb"] = bool(o.get("climb", True))
    if kind == "chamfer":
        w = o.get("width")
        if not isinstance(w, (int, float)) or not 0.05 <= w <= 10:
            raise SpecError(f"{fid}: chamfer needs options.width (the leg, mm) in [0.05, 10]")
    return o


def _pin(fid: str, p: Any, tools: tuple) -> dict:
    if p is None:
        return {}
    if not isinstance(p, dict):
        raise SpecError(f"{fid}: pin must be an object with any of {PIN_KEYS}")
    extra = set(p) - set(PIN_KEYS)
    if extra:
        raise SpecError(f"{fid}: unknown pin(s) {', '.join(sorted(extra))}: pins are {', '.join(PIN_KEYS)}")
    out = {}
    if "tool" in p:
        if str(p["tool"]) not in tools:
            raise SpecError(f"{fid}: pinned tool {p['tool']!r} is not in the job's tools {list(tools)}")
        out["tool"] = str(p["tool"])
    if "dial" in p:
        if not isinstance(p["dial"], int) or isinstance(p["dial"], bool):
            raise SpecError(f"{fid}: pinned dial must be an integer")
        out["dial"] = p["dial"]
    for k, lo, hi in (("ap", 0.01, 25.0), ("ae", 0.02, 1.0), ("feed", 10.0, 20000.0)):
        if k in p:
            v = p[k]
            if not isinstance(v, (int, float)) or isinstance(v, bool) or not lo <= v <= hi:
                raise SpecError(f"{fid}: pinned {k} must be a number in [{lo}, {hi}]")
            out[k] = float(v)
    if "strategy" in p:
        out["strategy"] = parse_strategy(fid, p["strategy"])
    return out


def parse_strategy(fid: str, v: Any) -> str:
    """"single" | "rough+finish" (any allowance) | "rough+finish 0.1 mm" (that allowance)."""
    s = str(v).strip()
    if s in ("single", "rough+finish"):
        return s
    import re
    m = re.fullmatch(r"rough\+finish\s+([0-9.]+)\s*(mm)?", s)
    if not m:
        raise SpecError(f"{fid}: pinned strategy {v!r}: use 'single', 'rough+finish' or 'rough+finish 0.1 mm'")
    return f"rough+finish {float(m.group(1)):g} mm"


def from_dict(d: dict) -> JobSpec:
    """Validate and build a JobSpec from plain JSON (the API's input)."""
    if not isinstance(d, dict):
        raise SpecError("job spec must be an object")
    from cam.tools import TOOLS
    st = d.get("stock") or {}
    for k in ("x", "y", "z"):
        if not isinstance(st.get(k), (int, float)) or st[k] <= 0:
            raise SpecError(f"stock.{k} must be a positive number")
    mat = st.get("material", "6061")
    if mat not in MATERIALS:
        raise SpecError(f"material {mat!r} not in {sorted(MATERIALS)}")
    tools = tuple(str(t) for t in (d.get("tools") or ("102", "201", "112")))
    for t in tools:
        if t not in TOOLS:
            raise SpecError(f"tool {t!r} not in the library ({', '.join(TOOLS)})")
    base = _intent(d.get("defaults") or {}, Intent())
    from intent import stack as STK
    try:
        stk = STK.from_dict(d.get("stack"), st)
    except STK.StackError as exc:
        raise SpecError(str(exc)) from None
    # a through-cut may go past the stock by the stack's own amount (into a sacrificial sheet, through
    # open space); the plan's job_spec carries that depth and is read back here when it is written
    below = max(0.3, stk.below_mm() if stk else 0.0)
    feats, seen = [], set()
    for i, f in enumerate(d.get("features") or ()):
        fid = str(f.get("id") or f"f{i + 1}")
        if fid in seen:
            raise SpecError(f"duplicate feature id {fid!r}")
        seen.add(fid)
        kind = f.get("kind")
        if kind not in KINDS:
            raise SpecError(f"{fid}: kind {kind!r} is not planned (kinds: {', '.join(KINDS)})")
        _tools_for(fid, kind, tools, f.get("pin"))
        depth = f.get("depth")
        if kind == "chamfer" and not depth:
            depth = 0.0  # set by the width and the V-bit's angle
        elif not isinstance(depth, (int, float)) or isinstance(depth, bool) or not 0 < depth <= st["z"] + below + 1e-9:
            raise SpecError(f"{fid}: depth {depth!r} must be in (0, stock z + {below:g}]")
        geo = _geometry(fid, kind, f.get("geometry"), st)
        if kind == "slot" and geo.get("width"):
            kind, geo = "pocket", _slot_outline(fid, geo)
        opts = f.get("options")
        if kind in ("profile", "face") and geo.get("islands"):
            raise SpecError(f"{fid}: a {kind} has no islands: use a pocket or a vcarve")
        if kind == "chamfer" and "width" in geo:
            # the Studio document keeps the leg on the geometry: read only from options, every chamfer
            # added on the page was refused for having no width
            opts = {"width": geo["width"], **(opts or {})}
            geo = {k: v for k, v in geo.items() if k not in ("width", "edge")}
        if kind == "profile":
            # the Studio document keeps a profile's side and tabs on its geometry; they were read
            # only from options, so a drawn cut-out (inside) was planned as an outside profile and
            # the tabs set on the part were replaced by the defaults (round 2, n14). Options win.
            opts = {**{k: geo[k] for k in ("side", "tabs") if k in geo}, **(opts or {})}
            geo = {k: v for k, v in geo.items() if k not in ("side", "tabs")}
        feats.append(Feature(fid, kind, geo, float(depth),
                             _intent(f.get("intent") or {}, base), _pin(fid, f.get("pin"), tools),
                             _options(fid, kind, opts)))
    if not feats:
        raise SpecError("no features")
    stock = {"x": st["x"], "y": st["y"], "z": st["z"], "material": mat}
    bot = st.get("bottom")  # stock left under the part (a face-off setup takes it off): a hole to the part's
    if isinstance(bot, (int, float)) and not isinstance(bot, bool) and 0 < bot < st["z"]:  # bottom goes through it
        stock["bottom"] = float(bot)
    return JobSpec(str(d.get("name") or "studio-job"), stock,
                   tools, tuple(feats), str(d.get("machine") or "shapeoko-4xl"),
                   bool(d.get("single_tool", True)), bool(d.get("lost_motion_comp", True)),
                   bool(d.get("deflection_comp", True)), stk)


def _slot_outline(fid: str, g: dict) -> dict:
    """A slot with a drawn width: the pocket it is (the line widened to the width, round ends), so a
    smaller tool clears it and a finish pass holds the width to the tolerance (round 2, N5). Without
    a width the slot is one pass of whatever tool is planned."""
    w = g["width"]
    if not isinstance(w, (int, float)) or isinstance(w, bool) or not 0 < w <= 500:
        raise SpecError(f"{fid}: slot width must be in (0, 500] mm")
    if tuple(g["a"]) == tuple(g["b"]):
        raise SpecError(f"{fid}: a slot needs a length (start and end are the same point)")
    ring = LineString([tuple(g["a"]), tuple(g["b"])]).buffer(w / 2.0, quad_segs=16).exterior.coords
    return {"polygon": [[round(x, 4), round(y, 4)] for x, y in list(ring)[:-1]], "slot": dict(g)}


def _tools_for(fid: str, kind: str, tools: tuple, pin: Any) -> None:
    """Refuse early, naming the real problem, when no tool in the job can cut this kind."""
    from cam.tools import TOOLS
    kinds = {TOOLS[t].kind for t in tools}
    if kind == "bore" and kinds & {"flat", "drill"}:
        return
    if kind in FLAT_ONLY and "flat" not in kinds:
        raise SpecError(f"{fid}: a {kind} needs a flat end mill; the job's tools have none ({list(tools)}: "
                        f"{', '.join(sorted(kinds))})")
    if kind in VEE_ONLY and "vee" not in kinds:
        vees = [k for k, t in TOOLS.items() if t.kind == "vee"]
        raise SpecError(f"{fid}: a {kind} is cut with a V-bit; add one of {vees} to the job's tools")


def to_dict(s: JobSpec) -> dict:
    def it(i: Intent) -> dict:
        return {"tolerance_mm": i.tolerance_mm, "finish": i.finish, "priority": i.priority,
                "keep_out": [list(r) for r in i.keep_out], "max_tool_wear": i.max_tool_wear}
    return {"name": s.name, "stock": dict(s.stock), "tools": list(s.tools), "machine": s.machine,
            "single_tool": s.single_tool, "lost_motion_comp": s.lost_motion_comp,
            "deflection_comp": s.deflection_comp,
            "features": [{"id": f.id, "kind": f.kind, "geometry": f.geometry, "depth": f.depth,
                          "intent": it(f.intent), **({"pin": dict(f.pin)} if f.pin else {}),
                          **({"options": dict(f.options)} if f.options else {})} for f in s.features],
            **({"stack": _stack_dict(s.stack)} if s.stack is not None else {})}


def _stack_dict(st) -> dict:
    from intent import stack as STK
    return STK.to_dict(st)
