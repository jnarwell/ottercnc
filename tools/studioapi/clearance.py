"""Clearance holes: an imported hole whose diameter is a standard clearance size for a screw is a
clearance hole, not a fit, so the planner may drill it (haas path gap 8).

Sizes:
  metric: ISO 273:1979 "Fasteners - Clearance holes for bolts and screws", fine / medium / coarse
          series (said here as close / normal / loose fit). The same diameters are ASME B18.2.8's
          metric table; read 2026-12-25 from amesweb.info/screws/Metric-Clearance-Hole-Chart.aspx
          (which reproduces ASME B18.2.8-1999). ISO 273 gives the tolerance class of each series
          for information: fine H12, medium H13, coarse H14 (ISO 273:1979, as reproduced
          by IS 1821:1987, law.resource.org/pub/in/bis/S01/is.1821.1987.pdf).
  inch:   ASME B18.2.8-1999 (R2021) "Clearance Holes for Bolts, Screws, and Studs", close / normal /
          loose fit, #4 to 1 in: the standard's drill sizes as reproduced by askmachinist.com/guides/
          bolt-clearance-hole-sizes and componentsolutionsgroup.com/blog/clearance-hole-chart (read
          2026-12-25; the two agree on every size both list). Secondary sources: the standard itself
          was not read.

Tolerance: ISO 286-1 IT12 / IT13 / IT14 by size (the H band is 0 to +IT over the size). OtterCNC's
choice: the feature's +/- tolerance is half that band, so a hole recognised as clearance keeps a
band as wide as the standard's around its drawn size. ASME B18.2.8 gives no tolerance class, so an
inch clearance hole takes the ISO 273 class of the same fit (close H12, normal H13, loose H14), also
OtterCNC's choice.
"""
from __future__ import annotations

MATCH_MM = 0.02   # OtterCNC's choice: a drawn size this close to a table size is that size (CAD rounding)

FITS = ("close", "normal", "loose")
IT_GRADE = {"close": 12, "normal": 13, "loose": 14}

# ISO 273 (fine, medium, coarse), mm
ISO_273 = {
    "M1.6": (1.7, 1.8, 2.0), "M2": (2.2, 2.4, 2.6), "M2.5": (2.7, 2.9, 3.1), "M3": (3.2, 3.4, 3.6),
    "M4": (4.3, 4.5, 4.8), "M5": (5.3, 5.5, 5.8), "M6": (6.4, 6.6, 7.0), "M8": (8.4, 9.0, 10.0),
    "M10": (10.5, 11.0, 12.0), "M12": (13.0, 13.5, 14.5), "M14": (15.0, 15.5, 16.5), "M16": (17.0, 17.5, 18.5),
    "M20": (21.0, 22.0, 24.0), "M24": (25.0, 26.0, 28.0), "M30": (31.0, 33.0, 35.0), "M36": (37.0, 39.0, 42.0),
}

# ASME B18.2.8 (close, normal, loose), inch
ASME_B18_2_8 = {
    "#4": (0.120, 0.128, 0.144), "#6": (0.154, 0.170, 0.185), "#8": (0.180, 0.196, 0.213),
    "#10": (0.206, 0.221, 0.238), "1/4": (0.266, 0.281, 0.297), "5/16": (0.328, 0.344, 0.359),
    "3/8": (0.391, 0.406, 0.422), "1/2": (0.531, 0.562, 0.609), "5/8": (0.656, 0.688, 0.734),
    "3/4": (0.781, 0.812, 0.906), "1": (1.031, 1.094, 1.156),
}

# ISO 286-1 standard tolerance grades IT12, IT13, IT14 in mm, by nominal size range (over, up to]
_IT = [(3, (0.10, 0.14, 0.25)), (6, (0.12, 0.18, 0.30)), (10, (0.15, 0.22, 0.36)), (18, (0.18, 0.27, 0.43)),
       (30, (0.21, 0.33, 0.52)), (50, (0.25, 0.39, 0.62)), (80, (0.30, 0.46, 0.74)), (120, (0.35, 0.54, 0.87)),
       (180, (0.40, 0.63, 1.00))]


def it_mm(size_mm: float, grade: int) -> float:
    """ISO 286-1 ITgrade (12, 13 or 14) for a nominal size in mm."""
    col = {12: 0, 13: 1, 14: 2}[grade]
    for top, row in _IT:
        if size_mm <= top:
            return row[col]
    return _IT[-1][1][col]


def _rows():
    for screw, ds in ISO_273.items():
        for fit, d in zip(FITS, ds):
            yield screw, fit, d, "ISO 273"
    for screw, ds in ASME_B18_2_8.items():
        for fit, d in zip(FITS, ds):
            yield f"{screw} in" if "/" in screw or screw == "1" else screw, fit, d * 25.4, "ASME B18.2.8"


def recognise(dia_mm: float, tol_mm: float = MATCH_MM) -> dict | None:
    """{screw, fit, standard, size_mm, tolerance_mm, label} for the nearest clearance size within
    tol_mm of the hole, else None (the hole keeps today's default)."""
    try:
        d = float(dia_mm)
    except (TypeError, ValueError):
        return None
    best = min(_rows(), key=lambda r: abs(r[2] - d))
    screw, fit, size, std = best
    if abs(size - d) > tol_mm:
        return None
    band = it_mm(size, IT_GRADE[fit])
    return {"screw": screw, "fit": fit, "standard": std, "size_mm": round(size, 4),
            "tolerance_mm": round(band / 2.0, 4), "it_band_mm": band,
            "label": f"{screw} clearance, {fit} fit"}
