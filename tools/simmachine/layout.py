"""Where the simulated instruments sit, from the machine's bed and travel.

The rule was set on the Shapeoko 4 XL bench (sim.py's constants, travel 865 x 456 x 95 mm) and
reproduces it exactly there; on another machine:

  dials and force gauges  the same offsets from home (back-right: X 0, Y 0) as on the Shapeoko, so
                          they keep the room the tests were sized for (the scale test's 60 mm
                          back-off, the gauge's 4 mm half width); where the travel is shorter than
                          the corner group needs, the offsets shrink by the travel's ratio
  plate                   the Shapeoko's 400 x 300 mm plate centred at the same fraction of the
                          travel, never larger than 400 x 300 (it is one plate), smaller on a small
                          machine (same fraction of the travel as on the Shapeoko)
  tool-length sensor      40 mm in from the X home end, 36 mm in from the Y far end (as on the Shapeoko)
  bed top (reference tool) sim.bed.top_z_mm (the reference tool's tip on the bed, machine Z) where the
                          profile gives it and Z can reach it; else 10 mm above the bottom of Z travel
                          (the Shapeoko: -85 on 95), marked assumed (a mill's sim.bed.nose_top_z_mm,
                          the table below the spindle nose, then gives the reference tool's length)
  sensor top              13 mm above the bed top (the Shapeoko: -72 over -85)

Machine coordinates throughout (home 0, travel negative). On a moving-table machine (a VMC) the
instruments ride on the table: their machine coordinates are where the tool meets them, the same
numbers, so nothing changes in the simulator's physics.
"""
from __future__ import annotations

REF_TRAVEL = (865.0, 456.0, 95.0)  # the Shapeoko 4 XL bench the constants were set on
Y_TIP = (-30.0, -120.0)
X_TIP = (-60.0, -60.0)
GAUGE_Y = (-150.0, -200.0)
GAUGE_X = (-100.0, -260.0)
PLATE_C = (-400.0, -250.0)
PLATE_WH = (400.0, 300.0)
SENSOR_IN = (40.0, 36.0)  # mm in from the X home end and from the Y far end
SENSOR_R = 8.0
BED_ABOVE_BOTTOM = 10.0
SENSOR_ABOVE_BED = 13.0
# the corner group needs this much travel (furthest instrument + its half width + the scale test's
# back-off room): X: gauge Y seat at 150 + 4 mm + 10 clear; Y: gauge X seat at 260 + 4 + 10
CORNER_NEEDS = (164.0, 274.0)


def layout_for(travel: dict | tuple, bed: dict | None = None) -> dict:
    """Instrument places for a machine of this travel ({"X","Y","Z"} or (x, y, z), mm) and bed."""
    tx, ty, tz = (travel["X"], travel["Y"], travel["Z"]) if isinstance(travel, dict) else travel
    bed = bed or {}
    kx, ky = min(1.0, (tx - 2.0) / CORNER_NEEDS[0]), min(1.0, (ty - 2.0) / CORNER_NEEDS[1])

    def corner(p: tuple) -> tuple:
        return (round(p[0] * kx, 3), round(p[1] * ky, 3))

    fx, fy = tx / REF_TRAVEL[0], ty / REF_TRAVEL[1]
    cx, cy = PLATE_C[0] * fx, PLATE_C[1] * fy
    w, h = min(PLATE_WH[0], PLATE_WH[0] * fx), min(PLATE_WH[1], PLATE_WH[1] * fy)
    top = bed.get("top_z_mm")
    bed_z = float(top) if top is not None else -(tz - BED_ABOVE_BOTTOM)
    why = None
    if top is not None and bed_z + SENSOR_ABOVE_BED > -1.0 or top is not None and bed_z < -tz + 1.0:
        why = (f"sim.bed.top_z_mm {float(top):g} is out of the reach of Z (travel {tz:g} mm) for the reference tool; "
               f"assumed {BED_ABOVE_BOTTOM:g} mm above the bottom of Z travel instead")
        bed_z = -(tz - BED_ABOVE_BOTTOM)
    elif top is None and bed.get("nose_top_z_mm") is not None:  # a mill: the table below the spindle nose
        L = -float(bed["nose_top_z_mm"]) - (tz - BED_ABOVE_BOTTOM)
        why = (f"assumed: the reference tool reaches the table {BED_ABOVE_BOTTOM:g} mm above the bottom of Z travel, "
               f"i.e. {L:g} mm from the spindle nose (the table is {-float(bed['nose_top_z_mm']):g} mm below the nose at Z home, "
               "sim.bed.nose_top_z_mm)")
    sensor = (-SENSOR_IN[0], round(-(ty - SENSOR_IN[1]), 3), SENSOR_R, round(bed_z + SENSOR_ABOVE_BED, 3))
    out = {"y_tip": corner(Y_TIP), "x_tip": corner(X_TIP), "gauge_y": corner(GAUGE_Y), "gauge_x": corner(GAUGE_X),
           "plate_box": (round(cx - w / 2, 3), round(cy - h / 2, 3), round(cx + w / 2, 3), round(cy + h / 2, 3)),
           "sensor": sensor, "bed_z": round(bed_z, 3),
           "bed_z_source": why or ("sim.bed.top_z_mm" if top is not None else
           f"assumed: {BED_ABOVE_BOTTOM:g} mm above the bottom of Z travel for the reference tool (as on the Shapeoko bench)")}
    return out
