"""Controller adapters: one Controller interface, one adapter per firmware family.

    from controllers import detect, open_sim, CAPS
    fam = detect("Grbl 3.9 [FluidNC v3.9.9 ...]")      # -> "fluidnc"
    link, sim = open_sim("grblhal")                    # FamilyLink over a FirmwareSim

Families: grbl11 (gnea/grbl 1.1; wraps tools/grbl.py's GrblLink via Grbl11Adapter),
grblhal, fluidnc. Licences and the clean-room rule: docs/prior-art/licences.md.
"""
from __future__ import annotations

from controllers import fluidnc, grbl11, grblhal
from controllers.base import Capabilities, Controller, LineRefused, StatusReport, parse_status

CAPS: dict[str, Capabilities] = {"grbl11": grbl11.CAPS, "grblhal": grblhal.CAPS, "fluidnc": fluidnc.CAPS}


def detect(banner: str) -> str:
    """Which family a welcome banner belongs to. FluidNC says "Grbl 3.x [FluidNC ...]", so
    it must be checked before plain Grbl; grblHAL says "GrblHAL" (newer) or "Grbl 1.1f
    ['$' or '$HELP' for help]" (older), the $HELP hint being the tell."""
    b = banner.strip()
    if "FluidNC" in b:
        return "fluidnc"
    if b.startswith("GrblHAL") or "$HELP" in b:
        return "grblhal"
    if b.startswith("Grbl "):
        return "grbl11"
    raise ValueError(f"not a Grbl-family banner: {b[:60]!r}")


def open_sim(family: str, clock=None, **cfg):
    """(FamilyLink, FirmwareSim) for a family, for tests and the simulator: same interface
    as the real thing, no hardware."""
    import time

    from controllers.firmsim import FirmwareSim, config_for
    from controllers.link import FamilyLink
    sim = FirmwareSim(config_for(family, **cfg), clock=clock or time.monotonic)
    caps = CAPS[family].with_(planner_blocks=sim.cfg.planner_blocks, rx_buffer_bytes=sim.cfg.rx_bytes)
    return FamilyLink(sim, caps), sim


__all__ = ["CAPS", "Capabilities", "Controller", "LineRefused", "StatusReport", "detect",
           "open_sim", "parse_status"]
