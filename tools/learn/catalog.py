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
    sim_ok: bool  # the whole test runs on the simulator (SimGrbl + SimBench / simaudio), to Review. False
    # where the simulator has no model of the instrument or the result: the cutting tests (no simulated
    # plate to measure). The force gauge and the probe have simulated ones (sim.SimGauge, sim.SimProbe)
    prereqs: tuple[str, ...]
    builder: str  # "<module>.<function>" this test is built from (documentation + build())
    analysis: str  # key in learn.analyses.ANALYSES
    kinds: tuple[str, ...] = ("router", "mill")
    stale_days: int = 180  # after this long the result is due again
    estimates: tuple[str, ...] = ()  # keys this test can only fill as "estimated", never "measured"
    controllers: tuple[str, ...] = ()  # only for these controller families (empty: any)


EQUIPMENT = {e.id: e for e in (
    Equipment("computer", "Computer connected to the controller", "USB cable", 0),
    Equipment("network", "Computer on the same network as the control", "Ethernet to the Haas", 0),
    Equipment("dial_indicator", "Dial indicator + magnetic base", "0.01 mm or 0.0005 in per division", 2),
    Equipment("pin_quarter", "1/4 in pin gauge", "Held in the collet as the touch pin", 2),
    Equipment("pin_gauges", "Pin gauge set", "0.061 to 0.250 in, in 0.001 in steps", 2),
    Equipment("calipers", "Calipers", "Digital, 0.01 mm", 1),
    Equipment("micrometer", "Micrometer", "0 to 25 mm", 2),
    Equipment("shim", "Shim / feeler blade", "0.03 to 0.25 mm, measured with the micrometer", 1),
    Equipment("block_123", "1-2-3 block", "Ground, 1 x 2 x 3 in", 2),
    Equipment("force_gauge", "Force gauge (digital, 50 N)", "Clamped to the table, display facing the camera", 3),
    Equipment("microphone", "USB microphone", "Mounted on the machine frame", 2),
    Equipment("camera", "Camera on a stand", "Phone or USB, aimed at the dial or gauge display", 1),
    Equipment("plate_6061", "6061 scrap plate", "At least 140 x 170 mm, 3 mm or thicker, flat", 1),
    Equipment("plate_steel", "1018 steel scrap flat", "At least 80 x 60 mm, about 6 mm thick", 2),
    Equipment("tool_102", "1/8 in 2-flute flat end mill", "Carbide", 1),
    Equipment("tool_201", "1/4 in 3-flute flat end mill", "Carbide; a new AlTiN-coated one for steel", 1),
    Equipment("clamps", "Clamps", "Hold-downs for the plate, outside the cut area", 1),
    Equipment("screwdriver", "Screwdriver", "To tap the bit with the handle", 1),
    Equipment("ear_protection", "Ear protection", "", 1),
    Equipment("v_bit", "V-bit or pen holder", "Marks each point with a 0.2 mm plunge", 1),
    Equipment("scrap_sheet", "Scrap sheet (MDF or ply)", "Clamped flat over the marked area", 1),
    Equipment("steel_rule_300", "Steel rule 300 mm", "0.5 mm graduations", 1),
    Equipment("steel_rule_600", "Steel rule 600 mm", "0.5 mm graduations", 2),
    Equipment("usb_microscope", "USB microscope", "Mounted beside the spindle", 2),
    Equipment("touch_plate", "Touch plate + probe clip", "Plate thickness measured; needs a probe set up for this machine", 2),
    Equipment("tool_sensor", "Fixed tool-length sensor", "Needs a probe set up for this machine", 3),
    Equipment("tram_arm", "Tram arm for the dial", "Holds the dial at a known radius from the spindle", 3),
    Equipment("surfacing_bit", "Surfacing / fly-cut bit", "For facing the spoilboard", 2),
)}


def _s(text: str, ill: str, check: C.Check | None = None) -> SetupStep:
    return SetupStep(text, ill, check)


PATH_CLEAR = "Nothing in the machine's path"
KEEP_OUT_TEXT = "The tool outside the keep-out zones"
_POWER = (_s("Machine connected and Idle", "machine.connected", C.IDLE),)
_HOME = (_s("Home the machine", "machine.home",
            C.HOMED),)


def _dial_setup(axis: str, block: bool = False) -> tuple[SetupStep, ...]:
    side = "in front of the pin (pin moves -Y into the tip)" if axis == "Y" else "to the right of the pin (pin moves +X into it)"
    return (*_POWER, *_HOME,
            _s("1/4 in pin gauge in the collet", "collet.pin", C.PIN_IN_COLLET),
            _s(f"Dial base on the table, indicator {side}, out of the machine's path", f"dial.mount.{axis.lower()}",
               C.DIAL_PLACED),
            _s(PATH_CLEAR, "machine.path", C.PATH_CLEAR),
            _s(KEEP_OUT_TEXT, "machine.keep_out", C.KEEP_OUT),
            _s(f"Plunger along {axis} only: square to the pin face, no side or Z load on the stylus", "dial.plunger_axis",
               C.PLUNGER_AXIS),
            # with a block, the pin touches the block, not the tip: the step says so (hunt2 learn minor 7)
            *((_s(f"1-2-3 block between pin and tip, 1 in side along {axis}, square", "block.short_side"),
               _s("Jog the pin to within about 4 mm of the block, the block at the middle of the pin", "dial.approach"))
              if block else (_s("Jog the pin to about 1 mm from the tip, the tip at the middle of the pin", "dial.approach"),)),
            _s("Camera on the dial face, reading the needle", "camera.dial", C.DIAL_LOCK),
            _s("Clear travel behind the pin for the test", "machine.clear_travel", C.CLEAR_TRAVEL))


def _gauge_setup(axis: str) -> tuple[SetupStep, ...]:
    d = "-Y" if axis == "Y" else "+X"
    return (*_POWER, *_HOME,
            _s("1/4 in pin gauge in the collet", "collet.pin", C.PIN_IN_COLLET),
            _s(f"Force gauge clamped on the table, its tip facing the pin along {axis} (pin pushes {d}), out of "
               "the machine's path", f"gauge.mount.{axis.lower()}", C.GAUGE_PLACED),
            _s(PATH_CLEAR, "machine.path", C.PATH_CLEAR),
            _s(KEEP_OUT_TEXT, "machine.keep_out", C.KEEP_OUT),
            _s(f"Gauge axis along {axis}: the pin must load the gauge tip along its own axis only",
               "gauge.axis", C.GAUGE_AXIS),
            _s("Camera on the gauge display, reading the number", "camera.gauge", C.GAUGE_READABLE),
            _s("Jog the pin onto the gauge tip lightly (under 1 N)", "gauge.approach"))


def _sound_setup(extra: tuple[SetupStep, ...] = ()) -> tuple[SetupStep, ...]:
    return (_s("Microphone on the machine frame near the spindle, cable clear of the gantry", "mic.mount"),
            _s("Set the microphone gain at the fastest spindle speed you will use, so it does not clip",
               "mic.gain", C.MIC_GAIN_SET),
            _s("The microphone does not clip with the router running", "mic.level", C.MIC_NOT_CLIPPING),
            *extra)


def _cut_setup(tool: str, plate: str) -> tuple[SetupStep, ...]:
    return (*_POWER, *_HOME,
            _s(f"{plate} clamped flat; clamps clear of the area the test cuts", "stock.clamp", C.STOCK_CLAMPED),
            _s("Measure the plate thickness in three places; enter the thinnest", "stock.calipers",
               C.PLATE_THICKNESS),
            _s(f"Tool {tool} in the collet", "collet.tool", C.TOOL_IN_COLLET),
            _s("Work zero at the plate's lower-left corner, Z on its top face", "stock.work_zero", C.WORK_ZERO),
            _s(PATH_CLEAR, "machine.path", C.PATH_CLEAR),
            _s(KEEP_OUT_TEXT, "machine.keep_out", C.KEEP_OUT),
            _s("Ear protection on", "operator.ears", C.EAR_PROTECTION),
            _s("You will air cut the job in Control first, Z raised, and watch it end to end", "job.air_cut", C.AIR_CUT_FIRST))


def _mark_setup() -> tuple[SetupStep, ...]:
    return (*_POWER, *_HOME,
            _s("Scrap sheet clamped flat over the marked area", "stock.scrap", C.SCRAP_SHEET),
            _s("V-bit (or pen) in the collet", "collet.tool", C.TOOL_IN_COLLET),
            _s("Work zero at the first mark, Z on the sheet's top face", "stock.work_zero", C.WORK_ZERO),
            _s(PATH_CLEAR, "machine.path", C.PATH_CLEAR),
            _s(KEEP_OUT_TEXT, "machine.keep_out", C.KEEP_OUT),
            _s("You will air cut the job in Control first, Z raised, and watch it end to end", "job.air_cut", C.AIR_CUT_FIRST))


def _probe_setup(extra: tuple[SetupStep, ...] = ()) -> tuple[SetupStep, ...]:
    return (*_POWER, *_HOME,
            _s("Probe set up for this machine", "probe.configured", C.PROBE_CONFIGURED),
            *extra,
            _s(PATH_CLEAR, "machine.path", C.PATH_CLEAR),
            _s(KEEP_OUT_TEXT, "machine.keep_out", C.KEEP_OUT))


ALL_AXES = tuple(k for k in KEYS if k.startswith(("max_rate", "accel")))

TESTS: tuple[LearnTest, ...] = (
    LearnTest(
        "controller-settings", "Read the controller's settings",
        tuple(k for k in KEYS if k.startswith(("steps_per_mm", "max_rate", "accel", "travel", "runner_feed_cap"))),
        "Plans start from what the controller does: steps per mm, top speeds and accelerations.",
        ("computer",), (*_POWER,), 1, "none", False, True, (), "policy.QUERIES ($$)", "controller_settings",
        kinds=("router", "mill", "lathe", "printer"), stale_days=365,
        estimates=tuple(k for k in KEYS if k.startswith(("steps_per_mm", "travel"))), controllers=("grbl", "fluidnc")),
    LearnTest(
        "travel-check", "Check the travel of each axis",
        ("travel_x_mm", "travel_y_mm", "travel_z_mm"),
        "Plans use the configured travel; this checks each axis gets to within 10 mm of its end without touching anything.",
        ("computer",), (*_POWER, *_HOME, _s("Watch each axis drive slowly to 10 mm short of its configured end",
                                 "machine.travel_ends")),
        6, "low", False, True, ("controller-settings",), "service.home + driven to the configured travel less 10 mm",
        "travel", kinds=("router", "mill", "lathe", "printer"), stale_days=730,
        # a control that knows its own travel (LinuxCNC soft limits, a Haas) is read, not driven: only
        # the Grbl family, whose $130-$132 nothing enforces against the frame, gets this test
        controllers=("grbl", "fluidnc")),
    LearnTest(
        "motion-timing", "Do the axes follow the planned acceleration?",
        ALL_AXES,
        "If moves take longer than planned the machine is skipping or stalling; cycle-time predictions need it.",
        ("microphone",),
        (*_POWER, *_HOME,
         _s("Spindle off. Jog the bit away from the home corner: X and Y at least 25 mm from every end, "
            "Z at least 15 mm below its top and 10 mm above anything, 25 mm clear all round", "machine.clear_25", C.ROUTER_OFF),
         *_sound_setup()),
        3, "low", False, True, ("controller-settings",), "suites.motion_sound (S3) + serial_stats.analyse",
        "motion_timing", kinds=("router", "mill", "printer")),
    LearnTest(
        "spindle-speed", "Spindle speed at every dial setting",
        ("spindle_dial_rpm", "spindle_power_w"),
        "Feeds depend on the real spindle speed, and a speed dial's printed numbers are only approximate.",
        ("microphone", "ear_protection"),
        _sound_setup((_s("Bit in the collet, clear of the plate, machine still", "collet.tool_clear"),
                      _s("Ear protection on", "operator.ears", C.EAR_PROTECTION))),
        4, "low", False, True, (), "suites.sound_tests (S1-spindle-dials)", "spindle", kinds=("router",)),
    LearnTest(
        "tap-test", "Tap test: the ringing frequencies of the bit and spindle",
        ("chatter_lines_hz",),
        "Chatter happens near these frequencies; the planner picks spindle speeds that stay clear of them.",
        ("microphone", "screwdriver"),
        _sound_setup((_s("Spindle off and stopped", "router.off", C.ROUTER_OFF),)),
        2, "none", False, True, ("spindle-speed",), "suites.sound_tests (S2-tap)", "tap"),
    LearnTest(
        "lost-motion-y", "Lost motion (backlash) on Y",
        ("lost_motion_y_um",),
        "How much the axis loses when it reverses; slot widths and hole positions depend on it.",
        ("dial_indicator", "pin_quarter", "camera"), _dial_setup("Y"),
        15, "low", False, True, ("controller-settings",),
        "suites.suites('Y-')['machine'][:2] (M1-repeat, M2-reversal; G1-gain-shim first with a shim)",
        "lost_motion_y", stale_days=90),
    LearnTest(
        "lost-motion-x", "Lost motion (backlash) on X",
        ("lost_motion_x_um",),
        "How much the axis loses when it reverses; slot widths and hole positions depend on it.",
        ("dial_indicator", "pin_quarter", "camera"), _dial_setup("X"),
        15, "low", False, True, ("controller-settings",),
        "suites.suites('X+')['machine'][:2] (M1-repeat-X+, M2-reversal-X+ at 0.25 mm)", "lost_motion_x",
        stale_days=90),
    LearnTest(
        "scale-y", "Is a commanded mm a real mm? (Y, 1-2-3 block)",
        ("steps_per_mm_y",),
        "Every size on a part scales with this: 0.1 % off is 0.05 mm over 50 mm.",
        ("dial_indicator", "pin_quarter", "camera", "block_123"),
        _dial_setup("Y", block=True),
        20, "low", False, True, ("lost-motion-y",), "suites.scale_block (S1-block-scale)", "scale_y",
        stale_days=365),
    LearnTest(
        "scale-x", "Is a commanded mm a real mm? (X, 1-2-3 block)",
        ("steps_per_mm_x",),
        "Every size on a part scales with this: 0.1 % off is 0.05 mm over 50 mm.",
        ("dial_indicator", "pin_quarter", "camera", "block_123"),
        _dial_setup("X", block=True),
        20, "low", False, True, ("lost-motion-x",), "suites.scale_block on X+ (S1-block-scale-X+)", "scale_x",
        stale_days=365),
    LearnTest(
        "stiffness-y", "Stiffness at the tool on Y (force gauge)",
        ("stiffness_y_n_per_mm",),
        "How far the tool moves under cutting force; it sets every finishing feed.",
        ("force_gauge", "pin_quarter", "camera"), _gauge_setup("Y"),
        12, "medium", False, True, ("controller-settings",), "gaugetest.GaugeTest (G2; G3 with a dial on the nut)",
        "stiffness_y"),
    LearnTest(
        "stiffness-x", "Stiffness at the tool on X (force gauge)",
        ("stiffness_x_n_per_mm",),
        "How far the tool moves under cutting force; it sets every finishing feed.",
        ("force_gauge", "pin_quarter", "camera"), _gauge_setup("X"),
        12, "medium", False, True, ("controller-settings",), "gaugetest.GaugeTest on X (G2)", "stiffness_x"),
    LearnTest(
        "deflection-tool", "Deflection at the bit per newton",
        ("deflection_tool_mm_per_n",),
        "How far the bit moves when pushed where the cut pushes: machine, spindle, collet and bit together.",
        ("dial_indicator", "force_gauge", "camera", "tool_102"),
        (*_POWER, *_HOME, _s("Tool in the collet, stick-out as in production", "collet.tool", C.TOOL_IN_COLLET),
         _s("Dial on the table, stylus on the bit shank 5 mm above the flutes, along X", "dial.on_bit"),
         _s("Plunger along X only: nothing loads it sideways or in Z", "dial.plunger_axis", C.PLUNGER_AXIS),
         _s("Camera on the dial face, reading the needle", "camera.dial", C.DIAL_LOCK),
         _s("Force gauge in hand; you will push the bit near its tip along X", "gauge.hand")),
        10, "low", False, False, ("stiffness-x",), "suites._hand_force (F1, pushed at the bit)", "deflection_tool"),
    LearnTest(
        "blind-matrix", "Lost motion from cut slots (no indicator)",
        ("lost_motion_x_um",),
        "Finds X lost motion from 16 cut slots measured with pin gauges.",
        ("plate_6061", "tool_102", "pin_gauges", "calipers", "clamps", "ear_protection"),
        _cut_setup("1/8 in 2-flute", "6061 plate"),
        60, "medium", True, False, ("controller-settings",), "cam.jobs.matrix_plan + matrix_job", "blind_matrix",
        stale_days=180),
    LearnTest(
        "chatter-map", "Chatter map: ramped slots at every dial",
        ("chatter_lines_hz", "cut_force_k_n_per_mm2", "chatter_onset_ap_mm", "mic_clipped_dials"),
        "Where each spindle speed starts to chatter, and the cutting force in aluminium.",
        ("plate_6061", "tool_201", "microphone", "calipers", "clamps", "ear_protection"),
        (*_cut_setup("1/4 in 3-flute", "6061 plate"), *_sound_setup()),
        35, "medium", True, False, ("spindle-speed", "tap-test", "stiffness-x"), "cam.ladders.write_chatter_map",
        "chatter_map", kinds=("router", "mill")),
    LearnTest(
        "steel-ladder", "Steel cutting test: depth and chip load in 1018",
        ("cut_force_k_n_per_mm2",),
        "The cutting force in steel on this machine; stops at the first cut that fails.",
        ("plate_steel", "tool_201", "microphone", "calipers", "clamps", "ear_protection"),
        (*_cut_setup("1/4 in 3-flute (new, AlTiN)", "1018 flat"), *_sound_setup()),
        40, "high", True, False, ("chatter-map",), "cam.ladders.write_steel_job", "steel_ladder"),
    # ---- from the prior-art passes (docs/prior-art/sender-failures.md "Learn", proposed-patches-linuxcnc.md P-L1)
    LearnTest(
        "xy-squareness", "Is the gantry square? (three marks of an L)",
        ("squareness_xy_deg",),
        "An out-of-square gantry makes the diagonals differ: 0.1 degree moves the corner of a 300 mm side by 0.5 mm.",
        ("v_bit", "scrap_sheet", "steel_rule_600", "clamps"), _mark_setup(),
        15, "low", False, False, ("travel-check",), "prior_art.calib.squareness (marks at 0, +X 300, +Y 300)",
        "xy_squareness", kinds=("router", "mill"), stale_days=365),
    LearnTest(
        "scale-long", "Is a commanded mm a real mm over 500 mm?",
        ("steps_per_mm_x", "steps_per_mm_y"),
        "The 1-2-3 block checks 25 mm; a long move shows errors that build up across the bed.",
        ("v_bit", "scrap_sheet", "steel_rule_600", "clamps"), _mark_setup(),
        10, "low", False, False, ("scale-x",), "prior_art.calib.scale_steps (mark, move 500 mm, mark)",
        "scale_long", kinds=("router", "mill"), stale_days=365),
    LearnTest(
        "surface-map", "Plate / spoilboard flatness (height map)",
        ("surface_tilt_mm_per_m", "surface_residual_mm"),
        "How far the surface is from flat: a re-zero or shim fixes tilt, a height map fixes the rest.",
        ("touch_plate",), _probe_setup((_s("Probe clip on the bit, plate surface clean", "probe.clip"),)),
        15, "low", False, True, ("travel-check",), "probetest.ProbeRun: prior_art.heightmap.plan_grid + probe_plan + plane",
        "surface_map", kinds=("router", "mill")),
    LearnTest(
        "probe-repeatability", "Touch-probe repeatability and the plate as the machine sees it",
        ("probe_repeat_um", "probe_plate_mm"),
        "How much probed zeros scatter, and the plate thickness the Z zero uses.",
        ("touch_plate", "micrometer"), _probe_setup((_s("Plate on the stock top, clip on the bit", "probe.plate"),)),
        8, "low", False, True, (), "probetest.ProbeRun: prior_art.probing.probe_plan (10 two-stage touches)", "probe_repeatability",
        kinds=("router", "mill")),
    LearnTest(
        "tool-length-sensor", "Tool-length sensor: repeatability and sign of the offset",
        ("tool_sensor_repeat_um",),
        "After a tool change, Z zero moves by the length difference; a wrong sign doubles the error.",
        ("tool_sensor", "calipers", "tool_102", "tool_201"), _probe_setup(),
        12, "low", False, True, ("probe-repeatability",), "probetest.ProbeRun: prior_art.probing.ToolSetter (A, B, 5 repeats each)",
        "tool_length_sensor", kinds=("router", "mill")),
    LearnTest(
        "spindle-tram", "Is the spindle square to the table? (tram)",
        ("spindle_tram_x_mm_per_m", "spindle_tram_y_mm_per_m"),
        "A tilted spindle leaves ridges between facing passes and a stepped floor.",
        ("dial_indicator", "tram_arm"),
        (*_POWER, *_HOME, _s("Spindle off; dial on the tram arm at a measured radius", "tram.arm", C.ROUTER_OFF),
         _s("Plunger vertical, on the table only: no side load on the stylus while the arm is turned by hand",
            "dial.plunger_axis", C.PLUNGER_AXIS),
         _s(PATH_CLEAR, "machine.path", C.PATH_CLEAR),
            _s(KEEP_OUT_TEXT, "machine.keep_out", C.KEEP_OUT)),
        15, "low", False, False, ("travel-check",), "operator sweep: dial read at 0 / 90 / 180 / 270 deg", "spindle_tram",
        kinds=("router", "mill"), stale_days=180),
    LearnTest(
        "surfacing-pass", "Spoilboard flatness after a facing pass",
        ("spoilboard_flatness_mm",),
        "After facing, the board should be flat; what is left comes from tram or a sagging gantry.",
        ("surfacing_bit", "calipers", "clamps", "ear_protection"),
        (*_POWER, *_HOME, _s("Surfacing bit in the collet", "collet.tool", C.TOOL_IN_COLLET),
         _s("Work zero at the board's corner, Z on its highest point", "stock.work_zero", C.WORK_ZERO),
         _s(PATH_CLEAR, "machine.path", C.PATH_CLEAR),
            _s(KEEP_OUT_TEXT, "machine.keep_out", C.KEEP_OUT),
         _s("Ear protection on", "operator.ears", C.EAR_PROTECTION),
         _s("You will air cut the job in Control first, Z raised, and watch it end to end", "job.air_cut", C.AIR_CUT_FIRST)),
        30, "medium", False, False, ("spindle-tram",), "facing job checked by prior_art.joblint.lint",
        "surfacing_pass", kinds=("router", "mill")),
    LearnTest(
        "axis_error_map_x", "X position error along the travel",
        ("pitch_error_x_um_per_m", "lost_motion_x_um", "periodic_error_x_um"),
        "Positions can drift across the bed even when sizes are right; the drift repeats, so it can be "
        "mapped and compensated.",
        ("computer", "usb_microscope", "steel_rule_300"),
        (*_POWER, *_HOME, _s("300 mm rule taped along X", "rule.along_x", C.RULE_ALIGNED),
         _s("Microscope on the spindle mount, graduations in focus", "microscope.focus", C.MICROSCOPE_FOCUS),
         _s("Clear travel along X for the whole run", "machine.clear_travel", C.CLEAR_TRAVEL),
         _s(PATH_CLEAR, "machine.path", C.PATH_CLEAR),
            _s(KEEP_OUT_TEXT, "machine.keep_out", C.KEEP_OUT)),
        25, "low", False, False, ("lost-motion-x",), "axiscomp.mapping.plan_targets + plan_moves (ISO 230-2 style)",
        "axis_error_map_x", kinds=("router", "mill"), stale_days=180),
)

# LinuxCNC through studio-bridge: Studio only watches; the operator moves the machine at
# LinuxCNC's own UI (learn/lcnc_analyses.py). Builders are "linuxcnc.*": run via controllers.lcnc_api.
_LCNC_ON = (_s("Studio bridge paired and LinuxCNC running", "linuxcnc.bridge"),
            _s("At the machine: E-stop released, machine on, all joints homed", "linuxcnc.on_homed"))
_LCNC_KINDS = ("router", "mill", "lathe")
TESTS = TESTS + (
    LearnTest(
        "linuxcnc-config", "Read the LinuxCNC configuration",
        tuple(k for k in KEYS if k.startswith(("max_rate", "accel", "travel", "steps_per_mm")))
        + ("ferror_limit_mm", "axis_map"),
        "Speeds, accelerations, soft limits, scales and following-error limits, as LinuxCNC has them.",
        ("computer",), _LCNC_ON[:1], 1, "none", False, True, (), "linuxcnc.describe", "linuxcnc_config",
        kinds=_LCNC_KINDS, stale_days=365, controllers=("linuxcnc",),
        estimates=tuple(k for k in KEYS if k.startswith(("steps_per_mm", "travel"))) + ("axis_map",)),
    LearnTest(
        "linuxcnc-servo-lag", "Servo lag and friction from following error",
        ("servo_lag_s", "servo_accel_lag_s2", "servo_friction_mm"),
        "Each servo joint reports its following error, so lag and friction are measured with no sensor to mount.",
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
        "Force per mm of following error; with it, every job's following error gives its cutting force.",
        ("computer", "force_gauge"),
        (*_LCNC_ON, _s("Machine holding position; push the spindle nose along one axis with the gauge, "
                       "at three or more forces; Studio reads the following error at each", "linuxcnc.push"),
         _s("Gauge along that axis only: no side or Z load on the gauge's tip", "gauge.axis",
            C.GAUGE_AXIS)),
        8, "low", False, False, ("linuxcnc-servo-lag",), "linuxcnc.pushes (f-error per entered force)",
        "loop_stiffness", kinds=_LCNC_KINDS, controllers=("linuxcnc",)),
)

# Haas VMCs (controllers/haas.py, learn/haas_learn.py, learn/haas_passive.py). Studio only reads a
# Haas, so its tests are reads: what the control reports, and spindle load during the
# machinist's own programs. Nothing here moves the machine.
_HAAS_ON = (_s("Haas on the network: MTConnect on, or Setting 143 (MDC) at the port you gave OtterCNC",
               "haas.network", C.HAAS_ANSWERING),)
TESTS = TESTS + (
    LearnTest(
        "haas-control", "Read the Haas control",
        ("travel_x_mm", "travel_y_mm", "travel_z_mm", "spindle_max_rpm"),
        "Model, software, travels, max rpm, tool table and work offsets: read when OtterCNC connects.",
        ("network",), _HAAS_ON, 1, "none", False, True, (), "controllers.haas.HaasReader", "haas_control",
        kinds=("mill",), stale_days=30, controllers=("haas",),
        estimates=("travel_x_mm", "travel_y_mm", "travel_z_mm")),
    LearnTest(
        "haas-passive-load", "Cutting force from spindle load, during your own programs",
        ("cut_force_k_n_per_mm2",),
        "Spindle load against the cut OtterCNC knows from the program: no extra machine time.",
        ("network",),
        (*_HAAS_ON, _s("Run a program OtterCNC wrote (Save for the machine) as you normally would; "
                       "OtterCNC reads the spindle load while it cuts", "haas.own_program", C.HAAS_CUTTING)),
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
    """A keep-out step names the machine's zones, or says it has none."""
    if s.check is C.KEEP_OUT:
        return f"The tool outside the keep-out zones ({', '.join(zone_names)})" if zone_names else \
            "The tool outside the keep-out zones (this machine has none set)"
    return s.text


# ---- how each test runs, for the wizard's approval and run screens ------------------------------------
# read     Studio reads the controller's settings itself ($$): nothing moves, nothing is written
# suite    the executor runs a program (moves only when `moves`), with operator prompts on screen
# gauge    the machine pushes the pin into the force gauge (gaugetest.GaugeTest)
# form     the person does the steps at the machine and types (or captures) the readings
# job      a test job cut from the job page (air first), then the readings typed
# observe  LinuxCNC: Studio records while the operator moves the machine at LinuxCNC's own UI
# probe    needs a probe executor; refused with the reason
def run_kind(t: LearnTest) -> str:
    if t.id == "controller-settings":
        return "read"
    if t.builder.startswith("linuxcnc."):
        return "observe"
    if "haas" in t.controllers:
        return "read"
    if t.id in ("stiffness-y", "stiffness-x"):
        return "gauge"
    if t.id in ("blind-matrix", "chatter-map", "steel-ladder"):
        return "job"
    if t.id in ("surface-map", "probe-repeatability", "tool-length-sensor"):
        return "probe"
    if t.id in FORMS:
        return "form"
    return "suite"


_MOVES: dict[str, bool] = {}


def moves(t: LearnTest) -> bool:
    """Does running this test move the machine's axes? (a sound test that only spins the router: no)"""
    if t.id not in _MOVES:
        k = run_kind(t)
        if k == "suite":
            from program import MOVING
            try:
                b = build(t.id, {})
                _MOVES[t.id] = any(isinstance(s, MOVING) for x in b.get("tests", []) for s in x.steps)
            except (KeyError, ValueError):
                _MOVES[t.id] = True
        else:  # the travel check is a form the wizard fills by driving each axis toward its end
            _MOVES[t.id] = k in ("gauge", "job") or t.id == "travel-check"
    return _MOVES[t.id]


# The readings a person enters for a form test, and how they become the analysis's result.
# field: {key, label, unit, kind: number | mpos (number with "use the current position") | choice | list | rows}
def _ends(v: dict) -> dict:
    return {"ends": {a: [v[f"{a}_min"], v[f"{a}_max"]] for a in "xyz" if v.get(f"{a}_min") is not None
                     and v.get(f"{a}_max") is not None}}


def _num_field(key: str, label: str, unit: str = "mm", **kw) -> dict:
    return {"key": key, "label": label, "unit": unit, "kind": "number", **kw}


# The travel test verifies rather than measures (Jamie, 2026-12-23): the wizard drives each axis to
# short_mm short of its configured end (machine coordinates: home is 0, the end is -travel) at a slow
# feed, and the person says whether it got there clear. At feed_xy 1000 mm/min an axis covers 8.3 mm
# in an assumed 0.5 s reaction, inside short_mm, so a person who sees it about to touch can stop it
# first (the deceleration adds 0.3 mm at the Shapeoko's 500 mm/s^2; Z at 300 mm/min covers 2.5 mm).
# margin_mm: a travel set after a touch is this far short of where it got. Stepping past short_mm
# happens only after "It has more room than this", one press at a time.
TRAVEL_VERIFY = {"short_mm": 10.0, "margin_mm": 5.0, "feed_xy": 1000.0, "feed_z": 300.0}
TRAVEL_CHECKS = ("clear", "touched", "more")


def _travel_result(v: dict) -> dict:
    """{x_check, x_min, x_travel, ...} -> {"axes": {x: {check, reached_mpos, set_mm}}}; the old
    {x_min, x_max} jogged ends -> {"ends": ...}."""
    if not any(v.get(f"{a}_check") for a in "xyz"):
        return _ends(v)
    out = {}
    for a in "xyz":
        c = v.get(f"{a}_check")
        if not c:
            continue
        if v.get(f"{a}_min") is None:
            raise ValueError(f"{a.upper()}: where it got to is missing")
        out[a] = {"check": c, "reached_mpos": v[f"{a}_min"], "set_mm": v.get(f"{a}_travel")}
    return {"axes": out}


FORMS: dict[str, dict] = {
    "travel-check": {
        "intro": "OtterCNC drives each axis to 10 mm short of its configured end; say whether it got there "
                 "without touching anything.",
        "fields": [f for a in "xyz" for f in (
            {"key": f"{a}_check", "label": f"{a.upper()}: did it get there clear?", "kind": "choice",
             "options": list(TRAVEL_CHECKS)},
            {"key": f"{a}_min", "label": f"{a.upper()} where it got to", "unit": "mm", "kind": "mpos", "axis": a.upper()},
            {"key": f"{a}_max", "label": f"{a.upper()} at the home end", "unit": "mm", "kind": "mpos", "axis": a.upper()},
            {"key": f"{a}_travel", "label": f"{a.upper()} travel you confirmed", "unit": "mm", "kind": "number"})],
        "verify": TRAVEL_VERIFY,
        "result": _travel_result},
    "xy-squareness": {
        "intro": "Measure between the three marks with the 600 mm rule.",
        "fields": [_num_field("x_leg_mm", "X leg (first to second mark)"), _num_field("y_leg_mm", "Y leg (first to third mark)"),
                   _num_field("diag_mm", "Diagonal (second to third mark)")],
        "result": lambda v: dict(v)},
    "scale-long": {
        "intro": "Measure between the two marks with the 600 mm rule.",
        "fields": [{"key": "axis", "label": "Axis", "kind": "choice", "options": ["x", "y"], "default": "x"},
                   _num_field("commanded_mm", "Commanded distance", default=500.0),
                   _num_field("measured_mm", "Measured between the marks")],
        "result": lambda v: dict(v)},
    "spindle-tram": {
        "intro": "Turn the tram arm by hand and read the dial at each position (router off).",
        "fields": [_num_field("radius_mm", "Arm radius"), _num_field("x0", "Dial at 0 deg (-X side)"),
                   _num_field("x180", "Dial at 180 deg (+X side)"), _num_field("y90", "Dial at 90 deg (-Y side)"),
                   _num_field("y270", "Dial at 270 deg (+Y side)")],
        "result": lambda v: dict(v)},
    "surfacing-pass": {
        "intro": "After the facing pass, read the board height at several points (dial or calipers).",
        "fields": [{"key": "heights_mm", "label": "Heights", "unit": "mm", "kind": "list", "min": 3}],
        "result": lambda v: dict(v)},
    "axis_error_map_x": {
        "intro": "At each target, read the graduation under the crosshair to 5 um. One row per reading.",
        "fields": [{"key": "readings", "label": "Readings", "kind": "rows", "min": 8,
                    "columns": ["target mm", "direction (+1 or -1)", "actual mm", "run"]}],
        "result": lambda v: dict(v)},
    # the cutting tests: Studio writes the job, the person cuts it from the job page, then enters
    # what the cut shows. job: the written job's own figures (feed, depth, slots), kept on the session
    "blind-matrix": {
        "intro": "After every run of the matrix is cut, measure each slot pair blind (pins or calipers) "
                 "and enter one row per cell: the run's X compensation and both widths.",
        "fields": [{"key": "cells", "label": "Slot widths", "kind": "rows", "min": 4,
                    "columns": ["X compensation µm", "X slot width mm", "Y slot width mm"]}],
        "result": lambda v, job=None: {"cells": [{"comp_um": r[0], "x_mm": r[1], "y_mm": r[2]} for r in v["cells"]]}},
    "chatter-map": {
        "intro": "After the cut, measure how far each slot wandered sideways (mm, + toward +X) and how late "
                 "it started cutting along the ramp. Add the chatter pitch for any slot that sang, from "
                 "the job's sound panel.",
        "fields": [{"key": "wander", "label": "Slot wander", "kind": "rows", "min": 3,
                    "columns": ["slot", "sideways offset mm", "late start mm"]},
                   {"key": "onsets", "label": "Slots that chattered", "kind": "rows", "min": 0,
                    "columns": ["slot", "chatter Hz"]}],
        "result": lambda v, job=None: _ladder_result(v, job, flutes=3)},
    "steel-ladder": {
        "intro": "After the cut (or the row it stopped at), add the chatter pitch for each slot that sang, "
                 "from the job's sound panel; a chatter line needs at least three. Slots are numbered front row "
                 "first, left to right.",
        "fields": [{"key": "onsets", "label": "Slots that chattered", "kind": "rows", "min": 3,
                    "columns": ["slot", "chatter Hz"]}],
        "result": lambda v, job=None: _ladder_result(v, job, flutes=3)},
}


def _ladder_result(v: dict, job: dict | None, flutes: int) -> dict:
    """analyses.cutting_ladder's result from the person's readings and the written job's figures."""
    job = job or {}
    on = {int(r[0]): float(r[1]) for r in v.get("onsets") or []}
    slots = job.get("slots") or [{"order": i + 1, "dial": job.get("dial", 1)} for i, _ in enumerate(job.get("cells") or [])]
    rpm = job.get("rpm_by_dial") or {}
    sound = [{"slot": int(x.get("order", i + 1)), "dial": x.get("dial"),
              "rpm_air": rpm.get(str(x.get("dial"))) or rpm.get(x.get("dial")),
              "onset_hz": on.get(int(x.get("order", i + 1)))} for i, x in enumerate(slots)]
    out = {"sound": sound, "feed": job.get("feed"), "flutes": flutes, "depth": job.get("depth"),
           "ramp_len": job.get("length")}
    if v.get("wander"):
        out["wander"] = [{"slot": int(r[0]), "offset_mm": r[1], "late_start_mm": r[2]} for r in v["wander"]]
        known = {x["slot"] for x in sound}
        bad = [w["slot"] for w in out["wander"] if w["slot"] not in known]
        if bad:
            raise ValueError(f"Slot wander: the job has no slot {bad[0]}")
    if not any(x["onset_hz"] for x in sound) and not out.get("wander"):
        raise ValueError("enter at least one slot")
    return out


def form(test_id: str) -> dict | None:
    f = FORMS.get(test_id)
    return None if f is None else {"intro": f["intro"], "fields": f["fields"], **({"verify": f["verify"]} if "verify" in f else {})}


def form_result(test_id: str, values: dict, job: dict | None = None) -> dict:
    """The analysis's result from a form's values; refuses a missing or non-numeric reading.
    job: the written job's figures, for the cutting tests."""
    f = FORMS.get(test_id)
    if f is None:
        raise ValueError(f"{test_id} has no readings to enter")
    out: dict = {}
    for fld in f["fields"]:
        k, v = fld["key"], values.get(fld["key"], fld.get("default"))
        kind = fld["kind"]
        if kind == "choice":
            if v in (None, "") and test_id == "travel-check":
                continue  # an axis left out is not checked
            if v not in fld["options"]:
                raise ValueError(f"{fld['label']}: one of {', '.join(fld['options'])}")
            out[k] = v
        elif kind in ("number", "mpos"):
            if v is None or v == "":
                if test_id == "travel-check":
                    continue  # an axis left out is not measured
                raise ValueError(f"{fld['label']}: enter a number")
            try:
                out[k] = float(v)
            except (TypeError, ValueError):
                raise ValueError(f"{fld['label']}: {v!r} is not a number") from None
        elif kind == "list":
            try:
                xs = [float(x) for x in (v if isinstance(v, list) else str(v or "").replace(",", " ").split())]
            except ValueError:
                raise ValueError(f"{fld['label']}: numbers only") from None
            if len(xs) < fld.get("min", 1):
                raise ValueError(f"{fld['label']}: at least {fld.get('min', 1)} numbers")
            out[k] = xs
        elif kind == "rows":
            rows = v if isinstance(v, list) else [r.replace(",", " ").split() for r in str(v or "").splitlines() if r.strip()]
            try:
                rows = [[float(x) for x in r] for r in rows]
            except (TypeError, ValueError):
                raise ValueError(f"{fld['label']}: numbers only") from None
            if any(len(r) != len(fld["columns"]) for r in rows):
                raise ValueError(f"{fld['label']}: {len(fld['columns'])} numbers on each row ({', '.join(fld['columns'])})")
            if len(rows) < fld.get("min", 1):
                raise ValueError(f"{fld['label']}: at least {fld.get('min', 1)} rows")
            out[k] = rows
    res = f["result"](out, job=job) if test_id in ("blind-matrix", "chatter-map", "steel-ladder") else f["result"](out)
    if test_id == "travel-check" and "axes" in res:
        if not res["axes"]:
            raise ValueError("check at least one axis")
        for ax, r in res["axes"].items():
            if r["check"] == "touched" and r["set_mm"] is not None and not 0 < r["set_mm"] <= abs(r["reached_mpos"]):
                raise ValueError(f"{ax.upper()}: the travel you set ({r['set_mm']:g} mm) must be above 0 and no more "
                                 f"than where it got ({abs(r['reached_mpos']):g} mm)")
    elif test_id == "travel-check":
        if not res["ends"]:
            raise ValueError("record both ends of at least one axis")
        for ax, (lo, hi) in res["ends"].items():
            if hi - lo < 10.0:
                raise ValueError(f"{ax.upper()}: the low end must be at least 10 mm below the high end "
                                 f"({lo:g} to {hi:g} mm)")
    return res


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
            "stale_days": t.stale_days, "estimates": list(t.estimates), "controllers": list(t.controllers),
            "run": run_kind(t), "moves": moves(t), "form": form(t.id)}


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
    if "haas" in t.controllers:  # read only: nothing to write or move, so nothing for a plan check to walk
        return {"kind": "read", "via": "haas", "what": t.builder, "moves": 0,
                "steps": [s.text for s in t.setup]}
    if test_id == "travel-check":
        return {"kind": "operator", "steps": ["home", "drive each axis to its configured travel less 10 mm, slowly",
                                              "the person says whether it got there clear"]}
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
        return {"kind": "probe", "module": "probetest.ProbeRun", "test": test_id}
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
    No hardware, no server. A cutting test's job is written to a scratch folder to check it (the
    real run writes it to the jobs folder)."""
    ctx = dict(ctx or {})
    if test_id in ("chatter-map", "steel-ladder", "blind-matrix") and not ctx.get("out"):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            ctx["out"] = d
            try:
                b = build(test_id, ctx)
            except ValueError as exc:
                return {"ok": False, "kind": "job", "error": str(exc).split(": ", 1)[-1]}
            if b["kind"] == "jobs":
                return {"ok": True, "kind": "jobs", "runs": len(b["runs"])}
            return {"ok": True, "kind": "job", "lines": b["meta"].get("lines")}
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
    if b["kind"] == "probe":  # every probe and back-off line passes the routine's own policy
        import probetest as PT
        from policy import Policy, Refused
        from prior_art import probing
        pol = Policy(PT.LIMITS, allow_probe=True)
        try:
            for ln in probing.probe_plan("Z", -1, PT.SEEK_MM, fast=PT.FAST, slow=PT.SLOW, backoff_mm=PT.BACKOFF_MM):
                pol.check(ln)
        except Refused as exc:
            return {"ok": False, "kind": "probe", "error": str(exc)}
        return {"ok": True, "kind": "probe"}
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
