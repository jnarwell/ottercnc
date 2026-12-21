"""Every learn test as data.

A LearnTest says what it measures (profile keys), why in one line, the equipment, the setup
steps (each with an illustration hint and, where the software can tell, a check), how long,
how risky, whether it cuts metal, whether the simulator can run it, what must come first, the
builder that makes the existing suite/job for it, and the analysis that turns its recording
into profile values. Nothing here re-implements a test: builders call suites.py, newtests.py,
gaugetest.py, cam/ladders.py, cam/jobs.py.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path

from learn import checks as C
from learn.analyses import ANALYSES
from learn.profile import KEYS

RISKS = ("none", "low", "medium", "high")


@dataclass(frozen=True)
class Equipment:
    id: str
    label: str
    detail: str
    rank: int  # 0 always there, 1 most shops have it, 2 a measuring tool to buy, 3 specialised


@dataclass(frozen=True)
class SetupStep:
    text: str
    illustration: str  # key for a 3D view / picture in the UI
    check: C.Check | None = None


@dataclass(frozen=True)
class LearnTest:
    id: str
    title: str
    measures: tuple[str, ...]
    why: str
    equipment: tuple[str, ...]
    setup: tuple[SetupStep, ...]
    minutes: float
    risk: str
    cuts_metal: bool
    sim_ok: bool  # the whole test runs on the simulator (SimGrbl + SimBench / simaudio)
    prereqs: tuple[str, ...]
    builder: str  # "<module>.<function>" this test is built from (documentation + build())
    analysis: str  # key in learn.analyses.ANALYSES
    kinds: tuple[str, ...] = ("router", "mill")
    stale_days: int = 180  # after this long the result is due again
    estimates: tuple[str, ...] = ()  # keys this test can only fill as "estimated", never "measured"
    controllers: tuple[str, ...] = ()  # only for these controller families (empty: any)


EQUIPMENT = {e.id: e for e in (
    Equipment("computer", "Computer connected to the controller", "USB cable; nothing else", 0),
    Equipment("dial_indicator", "Dial indicator + magnetic base", "0.0005 in (12.7 um) per division, ~1 mm travel", 2),
    Equipment("pin_quarter", "1/4 in pin gauge", "goes in the collet as the touch pin", 2),
    Equipment("pin_gauges", "Pin gauge set", ".061-.250 in in .001 in steps (reads slot/bore sizes to 25 um)", 2),
    Equipment("calipers", "Calipers", "0.01 mm digital", 1),
    Equipment("micrometer", "Micrometer", "0-25 mm, for the shim and the pin", 2),
    Equipment("shim", "Shim / feeler blade", "0.03-0.25 mm, measured with the micrometer", 1),
    Equipment("block_123", "1-2-3 block", "ground, for the 2 in scale step", 2),
    Equipment("force_gauge", "Force gauge (digital, 50 N)", "with a clamp; display readable by the camera", 3),
    Equipment("microphone", "USB microphone", "on the machine frame, gain set so the loudest dial does not clip", 2),
    Equipment("camera", "Camera on a stand", "phone or USB, aimed at the dial / gauge display", 1),
    Equipment("plate_6061", "6061 scrap plate", ">= 140 x 170 mm, 3 mm or thicker, flat", 1),
    Equipment("plate_steel", "1018 steel scrap flat", ">= 80 x 60 mm, ~6 mm thick", 2),
    Equipment("tool_102", "#102 1/8 in 2-flute flat", "carbide", 1),
    Equipment("tool_201", "#201 1/4 in 3-flute flat", "carbide (a new AlTiN one for steel)", 1),
    Equipment("clamps", "Clamps", "hold-downs for the plate, outside the cut area", 1),
    Equipment("screwdriver", "Screwdriver", "its handle taps the bit", 1),
    Equipment("ear_protection", "Ear protection", "", 1),
    Equipment("v_bit", "V-bit or pen holder", "marks a point with a 0.2 mm plunge", 1),
    Equipment("scrap_sheet", "Scrap sheet (MDF or ply)", "covers the marked area, clamped flat", 1),
    Equipment("steel_rule_300", "Steel rule 300 mm", "0.5 mm graduations, read under the microscope to ~5 um", 1),
    Equipment("steel_rule_600", "Steel rule 600 mm", "0.5 mm graduations", 2),
    Equipment("usb_microscope", "USB microscope", "on the spindle mount, crosshair overlay", 2),
    Equipment("touch_plate", "Touch plate + probe clip", "plate thickness micrometered; needs a configured probe", 2),
    Equipment("tool_sensor", "Fixed tool-length sensor (BitSetter style)", "needs a configured probe", 3),
    Equipment("tram_arm", "Tram arm for the dial", "holds the dial at a known radius from the spindle axis", 3),
    Equipment("surfacing_bit", "Surfacing / fly-cut bit", "for facing the spoilboard", 2),
)}


def _s(text: str, ill: str, check: C.Check | None = None) -> SetupStep:
    return SetupStep(text, ill, check)


PATH_CLEAR = "Nothing in the machine's path"
_POWER = (_s("Machine connected and Idle", "machine.connected", C.IDLE),)
_HOME = (_s("Home the machine (Home button); the homed box and any keep-out zones apply from here", "machine.home",
            C.HOMED),)


def _dial_setup(axis: str) -> tuple[SetupStep, ...]:
    side = "in front of the pin (pin moves -Y into the tip)" if axis == "Y" else "to the right of the pin (pin moves +X into it)"
    return (*_POWER, *_HOME,
            _s("1/4 in pin gauge in the collet", "collet.pin", C.PIN_IN_COLLET),
            _s(f"Dial base on the table, indicator {side}, out of the machine's path", f"dial.mount.{axis.lower()}",
               C.KEEP_OUT),
            _s(f"Plunger along {axis} only: square to the pin face, no side or Z load on the stylus", "dial.plunger_axis",
               C.PLUNGER_AXIS),
            _s("Jog the pin to ~1 mm from the tip, Z so the tip meets the pin's middle", "dial.approach"),
            _s("Camera on the dial face; lock the reader on the needle", "camera.dial", C.DIAL_LOCK),
            _s("Clear travel behind the pin for the test", "machine.clear_travel", C.CLEAR_TRAVEL))


def _gauge_setup(axis: str) -> tuple[SetupStep, ...]:
    d = "-Y" if axis == "Y" else "+X"
    return (*_POWER, *_HOME,
            _s("1/4 in pin gauge in the collet", "collet.pin", C.PIN_IN_COLLET),
            _s(f"Force gauge clamped on the table, its tip facing the pin along {axis} (pin pushes {d}), out of "
               "the machine's path", f"gauge.mount.{axis.lower()}", C.KEEP_OUT),
            _s(f"Gauge axis along {axis}: the pin must load the gauge tip along its own axis only",
               "gauge.axis", C.PLUNGER_AXIS),
            _s("Camera on the gauge display; reader sees the number", "camera.gauge", C.GAUGE_READABLE),
            _s("Jog the pin onto the gauge tip lightly (under 1 N)", "gauge.approach"))


def _sound_setup(extra: tuple[SetupStep, ...] = ()) -> tuple[SetupStep, ...]:
    return (_s("Microphone on the machine frame near the router, cable clear of the gantry", "mic.mount"),
            _s("Set the mic gain with the router at the highest dial you will use: peak below 0.9 of full scale",
               "mic.gain", C.MIC_NOT_CLIPPING),
            *extra)


def _cut_setup(tool: str, plate: str) -> tuple[SetupStep, ...]:
    return (*_POWER, *_HOME,
            _s(f"{plate} clamped flat; clamps outside the cut area shown in the preview", "stock.clamp", C.STOCK_CLAMPED),
            _s("Plate thickness measured with calipers (three places, enter the thinnest)", "stock.calipers",
               C.PLATE_THICKNESS),
            _s(f"Tool {tool} in the collet", "collet.tool", C.TOOL_IN_COLLET),
            _s("Work zero at the plate's lower-left corner, Z on its top face", "stock.work_zero", C.WORK_ZERO),
            _s(PATH_CLEAR, "machine.keep_out", C.KEEP_OUT),
            _s("Ear protection on", "operator.ears", C.EAR_PROTECTION),
            _s("Air cut first (Z raised), watch it end to end", "job.air_cut", C.AIR_CUT_FIRST))


def _mark_setup() -> tuple[SetupStep, ...]:
    return (*_POWER, *_HOME,
            _s("Scrap sheet clamped flat over the marked area", "stock.scrap", C.SCRAP_SHEET),
            _s("V-bit (or pen) in the collet", "collet.tool", C.TOOL_IN_COLLET),
            _s("Work zero at the first mark, Z on the sheet's top face", "stock.work_zero", C.WORK_ZERO),
            _s(PATH_CLEAR, "machine.keep_out", C.KEEP_OUT),
            _s("Air cut first (Z raised), watch it end to end", "job.air_cut", C.AIR_CUT_FIRST))


def _probe_setup(extra: tuple[SetupStep, ...] = ()) -> tuple[SetupStep, ...]:
    return (*_POWER, *_HOME,
            _s("Probe configured (Control > Probe is enabled, not greyed out)", "probe.configured", C.PROBE_CONFIGURED),
            *extra,
            _s(PATH_CLEAR, "machine.keep_out", C.KEEP_OUT))


ALL_AXES = tuple(k for k in KEYS if k.startswith(("max_rate", "accel")))

TESTS: tuple[LearnTest, ...] = (
    LearnTest(
        "controller-settings", "Read the controller's settings",
        tuple(k for k in KEYS if k.startswith(("steps_per_mm", "max_rate", "accel", "travel", "runner_feed_cap"))),
        "Every plan starts from what the controller will actually do: steps per mm, max rates, accelerations.",
        ("computer",), (*_POWER,), 1, "none", False, True, (), "policy.QUERIES ($$)", "controller_settings",
        kinds=("router", "mill", "lathe", "printer"), stale_days=365,
        estimates=tuple(k for k in KEYS if k.startswith(("steps_per_mm", "travel"))), controllers=("grbl", "fluidnc")),
    LearnTest(
        "travel-check", "Measure the travel of each axis",
        ("travel_x_mm", "travel_y_mm", "travel_z_mm"),
        "The homing span in the controller can be wrong (12-13: $131=850 on a 456 mm axis); planning needs the real box.",
        ("computer",), (*_POWER, *_HOME, _s("Jog slowly to each end of each axis and stop just short of the hard stop",
                                 "machine.travel_ends")),
        6, "low", False, True, ("controller-settings",), "service.home + operator jog", "travel",
        kinds=("router", "mill", "lathe", "printer"), stale_days=730),
    LearnTest(
        "motion-timing", "Do the axes follow the planned acceleration?",
        ALL_AXES,
        "If moves take longer than planned the machine is skipping or stalling; cycle-time predictions need it.",
        ("microphone",),
        (*_POWER, _s("Router OFF; bit 10 mm up with 25 mm clear all round", "machine.clear_25", C.ROUTER_OFF),
         *_sound_setup()),
        3, "low", False, True, ("controller-settings",), "suites.motion_sound (S3) + serial_stats.analyse",
        "motion_timing", kinds=("router", "mill", "printer")),
    LearnTest(
        "spindle-speed", "Spindle speed at every dial setting",
        ("spindle_dial_rpm", "spindle_power_w"),
        "Chip load is feed / (rpm x flutes); the dial's printed numbers are 1-7 % off (12-19 chatter map).",
        ("microphone", "ear_protection"),
        _sound_setup((_s("Bit in the collet, clear of the plate, machine still", "collet.tool_clear"),
                      _s("Ear protection on", "operator.ears", C.EAR_PROTECTION))),
        4, "low", False, True, (), "suites.sound_tests (S1-spindle-dials)", "spindle", kinds=("router",)),
    LearnTest(
        "tap-test", "Tap test: the ringing frequencies of the bit and router",
        ("chatter_lines_hz",),
        "Chatter sits on these lines; spindle speeds whose tooth pass divides them are the stable pockets.",
        ("microphone", "screwdriver"),
        _sound_setup((_s("Router OFF and stopped", "router.off", C.ROUTER_OFF),)),
        2, "none", False, True, ("spindle-speed",), "suites.sound_tests (S2-tap)", "tap"),
    LearnTest(
        "lost-motion-y", "Lost motion (backlash) on Y",
        ("lost_motion_y_um",),
        "A reversal leaves this much behind; compensation and every slot width depend on it.",
        ("dial_indicator", "pin_quarter", "camera"), _dial_setup("Y"),
        15, "low", False, True, ("controller-settings",),
        "suites.suites('Y-')['machine'][:2] (M1-repeat, M2-reversal; G1-gain-shim first with a shim)",
        "lost_motion_y", stale_days=90),
    LearnTest(
        "lost-motion-x", "Lost motion (backlash) on X",
        ("lost_motion_x_um",),
        "X lost 129 um on reversal on the Shapeoko: the largest error on the machine, and compensable.",
        ("dial_indicator", "pin_quarter", "camera"), _dial_setup("X"),
        15, "low", False, True, ("controller-settings",),
        "suites.suites('X+')['machine'][:2] (M1-repeat-X+, M2-reversal-X+ at 0.25 mm)", "lost_motion_x",
        stale_days=90),
    LearnTest(
        "scale-y", "Is a commanded mm a real mm? (Y, 1-2-3 block)",
        ("steps_per_mm_y",),
        "Sizes across a part scale with this; a 0.1 % error is 50 um over 50 mm.",
        ("dial_indicator", "pin_quarter", "camera", "block_123"),
        (*_dial_setup("Y"), _s("1-2-3 block between pin and tip, 1 in side along Y, square", "block.short_side")),
        20, "low", False, True, ("lost-motion-y",), "suites.scale_block (S1-block-scale)", "scale_y",
        stale_days=365),
    LearnTest(
        "scale-x", "Is a commanded mm a real mm? (X, 1-2-3 block)",
        ("steps_per_mm_x",),
        "Sizes across a part scale with this; a 0.1 % error is 50 um over 50 mm.",
        ("dial_indicator", "pin_quarter", "camera", "block_123"),
        (*_dial_setup("X"), _s("1-2-3 block between pin and tip, 1 in side along X, square", "block.short_side")),
        20, "low", False, True, ("lost-motion-x",), "suites.scale_block on X+ (S1-block-scale-X+)", "scale_x",
        stale_days=365),
    LearnTest(
        "stiffness-y", "Stiffness at the tool on Y (force gauge)",
        ("stiffness_y_n_per_mm",),
        "Cutting force / stiffness = how far the wall moves; it sets every finishing feed.",
        ("force_gauge", "pin_quarter", "camera"), _gauge_setup("Y"),
        12, "medium", False, True, ("controller-settings",), "gaugetest.GaugeTest (G2; G3 with a dial on the nut)",
        "stiffness_y"),
    LearnTest(
        "stiffness-x", "Stiffness at the tool on X (force gauge)",
        ("stiffness_x_n_per_mm",),
        "Cutting force / stiffness = how far the wall moves; X is the softer axis on a belt gantry.",
        ("force_gauge", "pin_quarter", "camera"), _gauge_setup("X"),
        12, "medium", False, True, ("controller-settings",), "gaugetest.GaugeTest on X (G2)", "stiffness_x"),
    LearnTest(
        "deflection-tool", "Deflection at the bit per newton",
        ("deflection_tool_mm_per_n",),
        "What the wall actually sees: machine + router + collet + bit, pushed where the cut pushes.",
        ("dial_indicator", "force_gauge", "camera", "tool_102"),
        (*_POWER, *_HOME, _s("Tool in the collet, stick-out as in production", "collet.tool", C.TOOL_IN_COLLET),
         _s("Dial on the table, stylus on the bit shank 5 mm above the flutes, along X", "dial.on_bit"),
         _s("Plunger along X only: nothing loads it sideways or in Z", "dial.plunger_axis", C.PLUNGER_AXIS),
         _s("Camera on the dial; reader locked", "camera.dial", C.DIAL_LOCK),
         _s("Force gauge in hand; you will push the bit near its tip along X", "gauge.hand")),
        10, "low", False, False, ("stiffness-x",), "suites._hand_force (F1, pushed at the bit)", "deflection_tool"),
    LearnTest(
        "blind-matrix", "Lost motion from cut slots, no indicator (blind matrix)",
        ("lost_motion_x_um",),
        "Recovers X lost motion from 16 slots and pin gauges (12-19: 132 um vs 129 on the dial).",
        ("plate_6061", "tool_102", "pin_gauges", "calipers", "clamps", "ear_protection"),
        _cut_setup("#102 1/8 in 2-flute", "6061 plate"),
        60, "medium", True, True, ("controller-settings",), "cam.jobs.matrix_plan + matrix_job", "blind_matrix",
        stale_days=180),
    LearnTest(
        "chatter-map", "Chatter map: ramped slots at every dial",
        ("chatter_lines_hz", "cut_force_k_n_per_mm2", "chatter_onset_ap_mm", "mic_clipped_dials"),
        "Where each speed turns unstable, and how far thick chips push the slot sideways (the cutting force).",
        ("plate_6061", "tool_201", "microphone", "calipers", "clamps", "ear_protection"),
        (*_cut_setup("#201 1/4 in 3-flute", "6061 plate"), *_sound_setup()),
        35, "medium", True, True, ("spindle-speed", "tap-test", "stiffness-x"), "cam.ladders.write_chatter_map",
        "chatter_map", kinds=("router", "mill")),
    LearnTest(
        "steel-ladder", "Steel ladder: depth x chip load in 1018",
        ("cut_force_k_n_per_mm2",),
        "Steel's cutting force on this machine; stops at the first failing cell.",
        ("plate_steel", "tool_201", "microphone", "calipers", "clamps", "ear_protection"),
        (*_cut_setup("#201 1/4 in 3-flute (new, AlTiN)", "1018 flat"), *_sound_setup()),
        40, "high", True, True, ("chatter-map",), "cam.ladders.write_steel_job", "steel_ladder"),
    # ---- from the prior-art passes (docs/prior-art/sender-failures.md "Learn", proposed-patches-linuxcnc.md P-L1)
    LearnTest(
        "xy-squareness", "Is the gantry square? (three marks of an L)",
        ("squareness_xy_deg",),
        "Out of square shows as diagonals that differ: a 0.1 deg error moves a 300 mm side's corner 0.5 mm.",
        ("v_bit", "scrap_sheet", "steel_rule_600", "clamps"), _mark_setup(),
        15, "low", False, False, ("travel-check",), "prior_art.calib.squareness (marks at 0, +X 300, +Y 300)",
        "xy_squareness", kinds=("router", "mill"), stale_days=365),
    LearnTest(
        "scale-long", "Is a commanded mm a real mm over 500 mm?",
        ("steps_per_mm_x", "steps_per_mm_y"),
        "The 1-2-3 block checks 25 mm; belts stretch, so the long move is what parts across the bed see.",
        ("v_bit", "scrap_sheet", "steel_rule_600", "clamps"), _mark_setup(),
        10, "low", False, False, ("scale-x",), "prior_art.calib.scale_steps (mark, move 500 mm, mark)",
        "scale_long", kinds=("router", "mill"), stale_days=365),
    LearnTest(
        "surface-map", "Plate / spoilboard flatness (height map)",
        ("surface_tilt_mm_per_m", "surface_residual_mm"),
        "12-19: the plate sat 0.3-0.6 mm off flat; tilt is fixed by a re-zero or shim, the rest only by a map.",
        ("touch_plate",), _probe_setup((_s("Probe clip on the bit, plate surface clean", "probe.clip"),)),
        15, "low", False, False, ("travel-check",), "prior_art.heightmap.plan_grid + probe_plan + plane",
        "surface_map", kinds=("router", "mill")),
    LearnTest(
        "probe-repeatability", "Touch-probe repeatability and the plate as the machine sees it",
        ("probe_repeat_um", "probe_plate_mm"),
        "Every probed zero carries this scatter; the plate's effective thickness is what the Z zero uses.",
        ("touch_plate", "micrometer"), _probe_setup((_s("Plate on the stock top, clip on the bit", "probe.plate"),)),
        8, "low", False, False, (), "prior_art.probing.probe_plan (10 two-stage touches)", "probe_repeatability",
        kinds=("router", "mill")),
    LearnTest(
        "tool-length-sensor", "Tool-length sensor: repeatability and sign of the offset",
        ("tool_sensor_repeat_um",),
        "A tool change moves Z zero by the measured length difference; a wrong sign doubles the error.",
        ("tool_sensor", "calipers", "tool_102", "tool_201"), _probe_setup(),
        12, "low", False, False, ("probe-repeatability",), "prior_art.probing.ToolSetter (A, B, 5 repeats each)",
        "tool_length_sensor", kinds=("router", "mill")),
    LearnTest(
        "spindle-tram", "Is the router square to the table? (tram)",
        ("spindle_tram_x_mm_per_m", "spindle_tram_y_mm_per_m"),
        "A tilted router leaves ridges between facing passes and a stepped floor (gSender #970).",
        ("dial_indicator", "tram_arm"),
        (*_POWER, *_HOME, _s("Router OFF; dial on the tram arm at a measured radius", "tram.arm", C.ROUTER_OFF),
         _s("Plunger vertical, on the table only: no side load on the stylus while the arm is turned by hand",
            "dial.plunger_axis", C.PLUNGER_AXIS),
         _s(PATH_CLEAR, "machine.keep_out", C.KEEP_OUT)),
        15, "low", False, False, ("travel-check",), "operator sweep: dial read at 0 / 90 / 180 / 270 deg", "spindle_tram",
        kinds=("router", "mill"), stale_days=180),
    LearnTest(
        "surfacing-pass", "Spoilboard flatness after a facing pass",
        ("spoilboard_flatness_mm",),
        "After facing, the board should be flat to the tram; what is left is tram or a sagging gantry.",
        ("surfacing_bit", "calipers", "clamps", "ear_protection"),
        (*_POWER, *_HOME, _s("Surfacing bit in the collet", "collet.tool", C.TOOL_IN_COLLET),
         _s("Work zero at the board's corner, Z on its highest point", "stock.work_zero", C.WORK_ZERO),
         _s(PATH_CLEAR, "machine.keep_out", C.KEEP_OUT),
         _s("Ear protection on", "operator.ears", C.EAR_PROTECTION),
         _s("Air cut first (Z raised), watch it end to end", "job.air_cut", C.AIR_CUT_FIRST)),
        30, "medium", False, False, ("spindle-tram",), "facing job checked by prior_art.joblint.lint",
        "surfacing_pass", kinds=("router", "mill")),
    LearnTest(
        "axis_error_map_x", "X position error along the travel (belt/screw map)",
        ("pitch_error_x_um_per_m", "lost_motion_x_um", "periodic_error_x_um"),
        "Sizes are right but positions drift over the bed: belt stretch and pulley run-out are repeatable, "
        "so they can be mapped and compensated like LinuxCNC's COMP_FILE (lostmotion map).",
        ("computer", "usb_microscope", "steel_rule_300"),
        (*_POWER, *_HOME, _s("300 mm rule taped along X", "rule.along_x", C.RULE_ALIGNED),
         _s("Microscope on the spindle mount, graduations in focus", "microscope.focus", C.MICROSCOPE_FOCUS),
         _s("Clear travel along X for the whole run", "machine.clear_travel", C.CLEAR_TRAVEL),
         _s(PATH_CLEAR, "machine.keep_out", C.KEEP_OUT)),
        25, "low", False, False, ("lost-motion-x",), "axiscomp.mapping.plan_targets + plan_moves (ISO 230-2 style)",
        "axis_error_map_x", kinds=("router", "mill"), stale_days=180),
)

# LinuxCNC through studio-bridge: Studio only watches; the operator moves the machine at
# LinuxCNC's own UI (learn/lcnc_analyses.py). Builders are "linuxcnc.*": run via controllers.lcnc_api.
_LCNC_ON = (_s("studio-bridge paired, LinuxCNC running (any GUI)", "linuxcnc.bridge"),
            _s("At the machine: E-stop released, machine on, all joints homed", "linuxcnc.on_homed"))
_LCNC_KINDS = ("router", "mill", "lathe")
TESTS = TESTS + (
    LearnTest(
        "linuxcnc-config", "Read the LinuxCNC configuration",
        tuple(k for k in KEYS if k.startswith(("max_rate", "accel", "travel", "steps_per_mm")))
        + ("ferror_limit_mm", "axis_map"),
        "Rates, accelerations, soft limits, scales and f-error limits: what LinuxCNC will actually do.",
        ("computer",), _LCNC_ON[:1], 1, "none", False, True, (), "linuxcnc.describe", "linuxcnc_config",
        kinds=_LCNC_KINDS, stale_days=365, controllers=("linuxcnc",),
        estimates=tuple(k for k in KEYS if k.startswith(("steps_per_mm", "travel"))) + ("axis_map",)),
    LearnTest(
        "linuxcnc-servo-lag", "Servo lag and friction from following error",
        ("servo_lag_s", "servo_accel_lag_s2", "servo_friction_mm"),
        "On a servo machine every joint reports its following error: lag and friction come free, no sensor to mount.",
        ("computer",),
        (*_LCNC_ON, _s("At the machine, move each axis back and forth at a few speeds (MDI or the GUI's jog) "
                       "while Studio records; Studio sends nothing", "linuxcnc.operator_moves")),
        3, "low", False, True, ("linuxcnc-config",), "linuxcnc.record (sample op, ~200 Hz)", "servo_lag",
        kinds=_LCNC_KINDS, controllers=("linuxcnc",), estimates=("servo_accel_lag_s2", "servo_friction_mm")),
    LearnTest(
        "linuxcnc-axis-map", "Which joint drives which axis (gantry pairs)",
        ("axis_map",),
        "Confirms the kinematics by watching: each axis's joints, and how closely gantry sides track.",
        ("computer",),
        (*_LCNC_ON, _s("At the machine, jog each axis in turn by 10 mm or more while Studio records",
                       "linuxcnc.operator_jogs")),
        2, "low", False, True, ("linuxcnc-config",), "linuxcnc.record (sample op)", "axis_map",
        kinds=_LCNC_KINDS, controllers=("linuxcnc",)),
    LearnTest(
        "linuxcnc-loop-stiffness", "Servo loop stiffness (force gauge + following error)",
        ("loop_stiffness_n_per_mm",),
        "Force per mm of following error: with it, (cut - air) f-error becomes cutting force on every job.",
        ("computer", "force_gauge"),
        (*_LCNC_ON, _s("Machine holding position; push the spindle nose along one axis with the gauge, "
                       "3+ forces; Studio reads f-error at each", "linuxcnc.push"),
         _s("Gauge along that axis only: no side or Z load on the gauge's tip", "dial.plunger_axis",
            C.PLUNGER_AXIS)),
        8, "low", False, False, ("linuxcnc-servo-lag",), "linuxcnc.pushes (f-error per entered force)",
        "loop_stiffness", kinds=_LCNC_KINDS, controllers=("linuxcnc",)),
)

# Haas VMCs (controllers/haas.py, learn/haas_learn.py, learn/haas_passive.py). Studio only reads a
# Haas, so its tests are reads: what the control reports, and spindle load during the
# machinist's own programs. Nothing here moves the machine.
_HAAS_ON = (_s("Haas on the network: Setting 143 = 5051 and/or MTConnect on", "haas.network"),)
TESTS = TESTS + (
    LearnTest(
        "haas-control", "Read the Haas control",
        ("travel_x_mm", "travel_y_mm", "travel_z_mm", "spindle_max_rpm"),
        "Model, software, travels, max rpm, tool table and work offsets: read when Studio connects.",
        ("computer",), _HAAS_ON, 1, "none", False, True, (), "controllers.haas.HaasReader", "haas_control",
        kinds=("mill",), stale_days=30, controllers=("haas",),
        estimates=("travel_x_mm", "travel_y_mm", "travel_z_mm")),
    LearnTest(
        "haas-passive-load", "Cutting force from spindle load, during your own programs",
        ("cut_force_k_n_per_mm2",),
        "Spindle load against the cut Studio knows from the program: no extra machine time.",
        ("computer",),
        (*_HAAS_ON, _s("Run a program Studio wrote (Save for the machine) as you normally would", "haas.own_program")),
        1, "none", False, True, ("haas-control",), "learn.haas_passive.PassiveLearner", "haas_passive",
        kinds=("mill",), controllers=("haas",), estimates=("cut_force_k_n_per_mm2",)),
)

BY_ID = {t.id: t for t in TESTS}


def fits(t: LearnTest, controller: str | None) -> bool:
    """Is this test for a machine with this controller string (the profile's `controller`)? An
    unknown/empty controller is taken as Grbl-family, so LinuxCNC- and Haas-only tests stay hidden.
    A Haas gets only its own (read-only) tests."""
    if controller is not None and "haas" in controller.lower():
        return "haas" in t.controllers  # Studio only reads a Haas: tests that drive the machine do not apply
    if controller is None or not t.controllers:
        return True
    c = controller.lower()
    if not c:
        return "linuxcnc" not in t.controllers and "haas" not in t.controllers
    return any(x in c for x in t.controllers)


def get(test_id: str) -> LearnTest:
    if test_id not in BY_ID:
        raise KeyError(f"no learn test {test_id!r}")
    return BY_ID[test_id]


def for_kind(kind: str, controller: str | None = None) -> list[LearnTest]:
    return [t for t in TESTS if kind in t.kinds and fits(t, controller)]


def step_text(s: SetupStep, zone_names: tuple[str, ...] = ()) -> str:
    """A keep-out step names the machine's zones when it has any; else it reads PATH_CLEAR."""
    if s.check is C.KEEP_OUT and zone_names:
        return f"{s.text}, and nothing in its keep-out zones ({', '.join(zone_names)})"
    return s.text


def to_dict(t: LearnTest, zone_names: tuple[str, ...] = ()) -> dict:
    return {"id": t.id, "title": t.title, "measures": list(t.measures), "why": t.why,
            "equipment": [{"id": e, "label": EQUIPMENT[e].label, "detail": EQUIPMENT[e].detail} for e in t.equipment],
            "setup": [{"text": step_text(s, zone_names), "illustration": s.illustration,
                       "check": None if s.check is None else {
                           "id": s.check.id, "kind": s.check.kind, "text": s.check.text, "critical": s.check.critical,
                           "observe": s.check.observe, "op": s.check.op, "threshold": s.check.threshold,
                           "unit": s.check.unit, "lesson": s.check.lesson}} for s in t.setup],
            "minutes": t.minutes, "risk": t.risk, "cuts_metal": t.cuts_metal, "sim_ok": t.sim_ok,
            "prereqs": list(t.prereqs), "builder": t.builder, "analysis": t.analysis, "kinds": list(t.kinds),
            "stale_days": t.stale_days, "estimates": list(t.estimates), "controllers": list(t.controllers)}


# ---- builders: the existing suites/jobs for each test ------------------------------------------------
def _suite(setup: str, names: tuple[str, ...], first: int | None = None):
    import suites
    s = suites.suites(setup)
    out = [t for n in names for t in s[n]]
    return out[:first] if first else out


def build(test_id: str, ctx: dict | None = None) -> dict:
    """The existing test program(s) or job for a learn test. Suite tests return program.Test
    objects (run by executor.Executor); job tests write a job folder under ctx['out'] (a path the
    caller chose) and return its meta; query tests return the lines to send."""
    ctx = dict(ctx or {})
    t = get(test_id)
    if test_id == "controller-settings":
        return {"kind": "query", "lines": ["$$", "$I"]}
    if t.builder.startswith("linuxcnc."):
        return {"kind": "observe", "via": "studio-bridge", "what": t.builder,
                "steps": [s.text for s in t.setup]}
    if test_id == "travel-check":
        return {"kind": "operator", "steps": ["home", "jog each axis end to end", "read MPos at each end"]}
    if test_id in ("motion-timing", "spindle-speed", "tap-test"):
        import suites
        snd = {x.key: x for x in suites.sound_tests()}
        key = {"motion-timing": "S3-motion", "spindle-speed": "S1-spindle-dials", "tap-test": "S2-tap"}[test_id]
        return {"kind": "suite", "tests": [snd[key]]}
    if test_id in ("lost-motion-y", "lost-motion-x"):
        setup = "Y-" if test_id.endswith("y") else "X+"
        tests = _suite(setup, ("machine",), first=2)
        if ctx.get("with_gain"):
            tests = _suite(setup, ("gain",)) + tests
        return {"kind": "suite", "tests": tests}
    if test_id in ("scale-y", "scale-x"):
        return {"kind": "suite", "tests": _suite("Y-" if test_id.endswith("y") else "X+", ("scale",))}
    if test_id in ("stiffness-y", "stiffness-x"):
        axis = "Y" if test_id.endswith("y") else "X"
        if ctx.get("with_dial"):
            return {"kind": "suite", "tests": _suite("Y-" if axis == "Y" else "X+", ("gauge-dial",))}
        from program import TouchSpec
        touch = TouchSpec() if axis == "Y" else TouchSpec(axis="X", toward=+1)
        return {"kind": "gaugetest", "touch": touch, "cap_N": 50.0, "module": "gaugetest.GaugeTest"}
    if test_id in ("xy-squareness", "scale-long"):
        sq = test_id == "xy-squareness"
        marks = [(0.0, 0.0), (300.0, 0.0), (0.0, 300.0)] if sq else [(0.0, 0.0), (500.0, 0.0)]
        return {"kind": "operator", "marks": marks, "steps": [
            "air cut the marks first", "mark each point with a 0.2 mm plunge",
            "measure X leg, Y leg and diagonal" if sq else "measure between the marks with the 600 mm rule"]}
    if test_id == "axis_error_map_x":
        from axiscomp import mapping
        lo, hi = float(ctx.get("lo", -290.0)), float(ctx.get("hi", -10.0))
        targets = mapping.plan_targets(lo, hi, n=int(ctx.get("n", 11)))
        return {"kind": "operator", "targets": targets,
                "moves": mapping.plan_moves(targets, overrun=float(ctx.get("overrun", 0.5)), runs=int(ctx.get("runs", 5))),
                "steps": ["approach each target from beyond by the overrun", "settle 0.3 s",
                          "read the graduation under the crosshair to 5 um"]}
    if test_id in ("surface-map", "probe-repeatability", "tool-length-sensor"):
        from service import probe_why
        why = probe_why()
        if why:
            return {"kind": "refused", "why": why}
        raise KeyError(f"{test_id}: probe executor not in this build")
    if test_id in ("spindle-tram", "surfacing-pass"):
        return {"kind": "operator", "steps": ["tram: dial at 0/90/180/270 deg on the arm, router off"]
                if test_id == "spindle-tram" else ["generate a facing job; it must pass prior_art.joblint.lint",
                                                   "air cut", "face", "read heights over the board"]}
    if test_id == "deflection-tool":
        import suites
        from program import TouchSpec
        tt = suites._hand_force(
            "F1-deflection-tool", "Deflection at the bit, hand-applied force",
            "Push the bit near its tip with the gauge and hold; the dial on the shank reads how far the tool moves.",
            "the bit, 5 mm above its tip", "+X (toward the dial)", (5, 10, 15, 20, 15, 10, 5),
            "Dial stylus on the bit shank along X, force gauge in hand")
        return {"kind": "suite", "tests": [replace(tt, touch=TouchSpec(axis="X", toward=+1))]}
    out = Path(ctx["out"]) if ctx.get("out") else None
    if out is None:
        raise ValueError(f"{test_id}: a job test needs ctx['out'] (folder to write the job to)")
    thick = float(ctx.get("plate_thickness_mm") or 0)
    if thick <= 0:
        raise ValueError(f"{test_id}: measure the plate thickness first (setup check plate_thickness)")
    if test_id == "chatter-map":
        from cam import ladders
        return {"kind": "job", "meta": ladders.write_chatter_map(out, "chatter-map", float(ctx.get("box_w", 141.5)),
                                                                 float(ctx.get("box_h", 169.9)), thick), "dir": str(out)}
    if test_id == "steel-ladder":
        from cam import ladders
        return {"kind": "job", "meta": ladders.write_steel_job(
            out, "steel-ladder", float(ctx.get("x0", 8.0)), float(ctx.get("y0", 8.0)), thick, "1018",
            (float(ctx.get("box_w", 80.0)), float(ctx.get("box_h", 60.0)))), "dir": str(out)}
    if test_id == "blind-matrix":
        from cam import geom, jobs
        stock = geom.Stock(float(ctx.get("box_w", 141.5)), float(ctx.get("box_h", 169.9)), thick)
        return {"kind": "jobs", "runs": [jobs.matrix_job(stock, r) for r in jobs.matrix_plan()]}
    raise KeyError(f"no builder for {t.id}")


def plan_check(test_id: str, ctx: dict | None = None) -> dict:
    """The simulator's first gate: build the test and walk every move through the existing
    preflight (program.preflight) or G-code bounds (the ladder writers refuse bad geometry).
    No hardware, no server."""
    b = build(test_id, ctx)
    if b["kind"] == "suite":
        from program import preflight
        from policy import Refused
        plans, est = [], 0.0
        for x in b["tests"]:
            try:
                p = preflight(x)
            except Refused as exc:
                return {"ok": False, "error": f"{x.key}: {exc}", "plans": plans}
            plans.append({"key": x.key, "moves": p.moves, "reads": p.reads, "prompts": p.prompts,
                          "est_s": round(p.est_s, 1), "max_depth_mm": p.max_depth_mm, "max_away_mm": p.max_away_mm})
            est += p.est_s
        return {"ok": True, "kind": "suite", "plans": plans, "est_s": round(est, 1)}
    if b["kind"] == "job":
        return {"ok": True, "kind": "job", "dir": b["dir"], "lines": b["meta"].get("lines")}
    if b["kind"] == "jobs":
        return {"ok": True, "kind": "jobs", "runs": len(b["runs"])}
    if b["kind"] == "refused":
        return {"ok": False, "kind": "refused", "error": b["why"]}
    return {"ok": True, "kind": b["kind"]}


def problems() -> list[str]:
    """Catalog completeness: what a UI or the tests would trip over."""
    out = []
    for t in TESTS:
        if not t.measures or any(k not in KEYS for k in t.measures):
            out.append(f"{t.id}: measures {t.measures}")
        if not t.equipment:
            out.append(f"{t.id}: no equipment listed")
        if not t.setup:
            out.append(f"{t.id}: no setup steps")
        if t.analysis not in ANALYSES:
            out.append(f"{t.id}: analysis {t.analysis!r} not mapped")
        if any(e not in EQUIPMENT for e in t.equipment):
            out.append(f"{t.id}: unknown equipment")
        if t.risk not in RISKS or t.minutes <= 0:
            out.append(f"{t.id}: risk/minutes")
        if any(k not in t.measures for k in t.estimates):
            out.append(f"{t.id}: estimates a key it does not measure")
        if any(p not in BY_ID for p in t.prereqs):
            out.append(f"{t.id}: unknown prereq")
        if t.cuts_metal and not any(s.check is C.AIR_CUT_FIRST for s in t.setup):
            out.append(f"{t.id}: cuts metal without an air-cut-first check")
    return out
