"""The controller registry: a profile's controller family -> the simulated controller (a transport).

  grbl11     simgrbl.SimGrbl: Grbl 1.1 with the machine model under it (the simulator the Shapeoko
             runs on; its planner, probe cycle and Carbide build's Bf:14 are Grbl 1.1's).
  grblhal    controllers.firmsim, dialect grblhal, with the mechanics (firmmech.MechFirmware)
  fluidnc    controllers.firmsim, dialect fluidnc, the same
  haas_ngc   the motion layer is SimGrbl with the machine's axes (the Learn tests drive a transport
             of this shape); the Haas control itself, MTConnect and MDC on the network, is
             controllers/haas_sim.py (the Haas agent's), started beside it by gserve
  <family>   controllers/sim_<family>.py, written by a machine agent, with
             `make(spec, params, seed) -> transport` (write / readline / close / pulse_reset plus,
             for the bench's instruments, carriage(axis), params, drives, blocks and a `probe`
             attribute). Until one exists the family runs on SimGrbl and `stand_in` says so.
             A dialect of a builtin family with its own simulator names it in
             sim.controller.sim_class ("controllers.sim_grbl_xcp.XcpSim"): that module's make() is used.
             A family whose control is not a serial stream (a network control, a control that takes
             jobs as files) has no make(): its module says why in STAND_IN, the bench's serial path
             runs on SimGrbl (stand_in), and a module with serve(spec, argv) is started beside it on
             the network, as the Haas control is (start_network below).

  family     simulator                                serial path          network
  grbl11     simgrbl.SimGrbl                          builtin              -
  grblhal    firmsim grblhal + firmmech               builtin              -
  fluidnc    firmsim fluidnc + firmmech               builtin              -
  haas_ngc   SimGrbl (motion)                         builtin              controllers/haas_sim.py
  linuxcnc   controllers/sim_linuxcnc.py              stand-in (SimGrbl)   controllers/sim_linuxcnc.py
  rtsx       controllers/sim_rtsx.py                  stand-in (SimGrbl)   - (files, not a stream)
  grbl11 + sim_class controllers.sim_grbl_xcp.XcpSim  controllers/sim_grbl_xcp.py

Every transport built here also has the tool changer and rotary layer (tooling.Tooling) when the
profile has them, and its dialect settings from sim.controller: planner_blocks, rx_buffer,
settings ($n values, merged over the axes' own), opt (the $I option letters, e.g. VNPR).
"""
from __future__ import annotations

import importlib
import re
from pathlib import Path

from controllers import firmsim
from controllers.planner import AxisLimits
from simgrbl import SimGrbl
from simmachine.firmmech import MechFirmware
from simmachine.tooling import Tooling

CONTROLLERS_DIR = Path(__file__).resolve().parent.parent / "controllers"
BUILTIN = ("grbl11", "grblhal", "fluidnc", "haas_ngc")


class SimGrblMachine(Tooling, SimGrbl):
    """SimGrbl with the tool changer / rotary layer and the dialect's $I build info (version, option letters)."""

    opt: str | None = None
    version: str | None = None
    stand_in_why: str | None = None

    def write(self, data: bytes) -> None:
        if (self.opt or self.version) and data.strip().upper() == b"$I":
            with self.lock:
                self.received.append("$I")
                self.out.put(f"[VER:{self.version or '1.1f.20170131'}:]\r\n".encode())
                if self.opt:
                    self.out.put(f"[OPT:{self.opt},{self.planner_blocks},{self.rx_bytes}]\r\n".encode())
                self.out.put(b"ok\r\n")
            return
        super().write(data)


class FirmMachine(Tooling, MechFirmware):
    opt: str | None = None

    def _info(self) -> None:
        if not self.opt:
            return super()._info()
        ver = {"grblhal": "[VER:1.1f.20261215:]", "fluidnc": "[VER:3.9 FluidNC v3.9.9 (sim):]"}.get(self.cfg.dialect,
                                                                                                  "[VER:1.1f.20170131:]")
        self._say(ver)
        self._say(f"[OPT:{self.opt},{self.cfg.planner_blocks},{self.cfg.rx_bytes}]")
        self._say("ok")


def plugin(family: str):
    """controllers/sim_<family>.py's module, or None."""
    if not re.fullmatch(r"[a-z0-9_]+", family or ""):
        return None
    if family not in _plugin_families():
        return None
    return importlib.import_module(f"controllers.sim_{family}")


def _plugin_families() -> set[str]:
    """The families with a controllers/sim_<family> module. Found by import, not by the .py file:
    the packaged app (PyInstaller) carries the modules compiled, with no sim_*.py on disk, and a
    file check there made every plugin machine a stand-in (build 29: the X-Carve homed back-right
    like a Shapeoko)."""
    import pkgutil
    import controllers as _pkg
    names = {m.name for m in pkgutil.iter_modules(list(_pkg.__path__))}
    names |= {p.stem for p in CONTROLLERS_DIR.glob("sim_*.py")}
    return {n[4:] for n in names if n.startswith("sim_")}


def _sim_class_module(ctl: dict):
    """sim.controller.sim_class ("controllers.sim_<name>.<Class>") -> that module, or None."""
    sc = str(ctl.get("sim_class") or "")
    m = re.fullmatch(r"controllers\.(sim_[a-z0-9_]+)\.[A-Za-z_][A-Za-z0-9_]*", sc)
    if not m:
        return None
    return plugin(m.group(1)[4:])


def describe(spec) -> dict:
    """How a spec's controller is simulated, the same answer make() acts on:
    {"family", "controller_sim": "builtin" | "controllers/sim_<x>.py" | "stand-in", "stand_in",
     "stand_in_why", "simulator": the controller simulator file when there is one, "network": the
     module started beside the bench on the network, or None}."""
    ctl = spec.controller or {}
    fam = spec.family
    mod = _sim_class_module(ctl) or (None if fam in BUILTIN else plugin(fam))
    path = f"controllers/{mod.__name__.rsplit('.', 1)[-1]}.py" if mod is not None else None
    out = {"family": fam, "controller_sim": "builtin", "stand_in": False, "stand_in_why": None,
           "simulator": path, "network": None}
    if mod is not None and hasattr(mod, "make"):
        out["controller_sim"] = path
    elif fam not in BUILTIN:
        out["controller_sim"], out["stand_in"] = "stand-in", True
        out["stand_in_why"] = (getattr(mod, "STAND_IN", None) if mod is not None else None) or (
            f"no simulator for the {fam!r} controller family yet: the motion runs on SimGrbl (Grbl 1.1)")
    if fam == "haas_ngc":
        out["simulator"], out["network"] = "controllers/haas_sim.py", "controllers/haas_sim.py"
    elif mod is not None and hasattr(mod, "serve"):
        out["network"] = path
    return out


def start_network(spec, argv: list[str] | None = None):
    """The machine's own control on the network beside the bench, when its family has one:
    (server, info) or (None, None). server.close() stops it; info says where it is."""
    argv = list(argv or [])
    d = describe(spec)
    if spec.family == "haas_ngc":
        from controllers import haas_sim
        if spec.rotary and not any(a == "--haas-rotary" for a in argv):
            argv += ["--haas-rotary", str(spec.rotary.get("option") or "HRT160")]
        hs = haas_sim.from_argv(argv, prefix="--haas-", base=haas_sim.spec_from_sim(spec))
        return hs, {"module": d["network"], "host": "127.0.0.1", "mtconnect_port": hs.mtc_port,
                    "mdc_port": hs.mdc_port, "connect": "Studio > Machines > Add a machine > Haas"}
    if d["network"]:
        mod = _sim_class_module(spec.controller or {}) or plugin(spec.family)
        return mod.serve(spec, argv)
    return None, None


def families() -> dict[str, str]:
    """Every family the registry can build, and how: builtin or the plugin file."""
    out = {f: "builtin" for f in BUILTIN}
    for f in sorted(_plugin_families()):
        out[f] = f"controllers/sim_{f}.py"
    return out


def _settings(ctl: dict) -> dict[int, float]:
    out = {}
    for k, v in (ctl.get("settings") or {}).items():
        m = re.fullmatch(r"\$?(\d+)", str(k))
        if m:
            try:
                out[int(m.group(1))] = float(v)
            except (TypeError, ValueError):
                continue
    return out


def axis_settings(params) -> dict[int, float]:
    """$100-$132 from the machine model (steps, max rates, accelerations, travel): what $$ reports for
    a configure option (a size), whose axes are not the base machine's controller settings."""
    out = {}
    for i, a in enumerate(params.axes):
        out[100 + i], out[110 + i] = float(a.steps_per_mm), float(a.max_rate_mm_min)
        out[120 + i], out[130 + i] = float(a.accel_mm_s2), float(a.travel_mm)
    return out


def make(spec, params, seed: int = 0):
    """(transport, how) for a SimSpec and its MachineParams; how: "builtin" | plugin path | "stand-in"."""
    ctl = spec.controller or {}
    fam = spec.family
    d = describe(spec)
    mod = _sim_class_module(ctl) or (None if fam in BUILTIN else plugin(fam))
    if mod is not None and hasattr(mod, "make"):
        t = mod.make(spec, params, seed)
        how = d["controller_sim"]
    elif fam in ("grblhal", "fluidnc"):
        kw = {}
        if ctl.get("planner_blocks"):
            kw["planner_blocks"] = int(ctl["planner_blocks"])
        if ctl.get("rx_buffer"):
            kw["rx_bytes"] = int(ctl["rx_buffer"])
        axes = tuple(AxisLimits(a.steps_per_mm, a.max_rate_mm_min, a.accel_mm_s2) for a in params.axes)
        cfg = firmsim.config_for(fam, axes=axes, travel=tuple(a.travel_mm for a in params.axes),
                                 junction_deviation_mm=params.junction_deviation_mm, **kw)
        t = FirmMachine(cfg, params, seed=seed)
        t.settings.update(_settings(ctl))
        if spec.option_of:  # a size option: its axes, not the base machine's $100-$132
            t.settings.update(axis_settings(params))
        how = "builtin"
    else:
        t = SimGrblMachine(params=params, seed=seed, banner=False)
        blocks = ctl.get("planner_blocks_reported") or ctl.get("planner_blocks")  # what Bf / $I show a host
        if blocks:
            t.planner_blocks = int(blocks)
        if ctl.get("rx_buffer"):
            t.rx_bytes = int(ctl["rx_buffer"])
        t.settings.update(_settings(ctl))
        if spec.option_of:  # a size option: its axes, not the base machine's $100-$132
            t.settings.update(axis_settings(params))
        if fam == "grbl11" and ctl.get("version"):
            t.version = str(ctl["version"])
        how = d["controller_sim"]
        t.stand_in_why = d["stand_in_why"]
    if ctl.get("opt") and hasattr(t, "opt"):
        t.opt = str(ctl["opt"])
    if isinstance(t, Tooling):
        t.setup_tooling(spec.tool_changer, spec.rotary)
    return t, how
