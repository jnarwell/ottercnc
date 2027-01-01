"""Typed input schemas for the MCP tools (audit 1, C10: no untyped passthroughs).

Pydantic models mirror what the server validates (intent/spec.py, intent/camdocs.py,
agentapi/actions.py), so an MCP client sees every field, enum and bound in the tool's JSON schema.
The server stays the authority: these only describe and pre-check; it re-validates everything.
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Kind = Literal["pocket", "bore", "slot", "profile", "face", "engrave", "vcarve", "chamfer"]
Priority = Literal["balanced", "time", "accuracy", "tool_life"]
FinishClass = Literal["rough", "standard", "fine"]
Strategy = Literal["single", "rough+finish"]
Material = Literal["6061", "1018"]

XY = tuple[float, float]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Stock(_Strict):
    x: float = Field(gt=0, description="mm along X")
    y: float = Field(gt=0, description="mm along Y")
    z: float = Field(gt=0, description="thickness, mm")
    material: Material = "6061"


class Finish(_Strict):
    ra_um: float = Field(gt=0, description="surface roughness target, um Ra")


class Intent(_Strict):
    tolerance_mm: float | None = Field(None, gt=0, lt=5, description="wall position tolerance, mm")
    finish: FinishClass | Finish | None = None
    priority: Priority | None = Field(None, description="balanced (default): fastest plan with >= 25% of the "
                                                         "tolerance spare; time: fastest in tolerance; accuracy: "
                                                         "most margin; tool_life: least wear")
    keep_out: list[tuple[float, float, float, float]] | None = Field(None, description="[x0, y0, x1, y1] mm")
    max_tool_wear: float | None = Field(None, gt=0, le=1)


class Geometry(_Strict):
    """Which fields apply depends on the kind: pocket/face/vcarve/profile: rect | polygon (| text for
    vcarve); bore: cx, cy, dia; slot: a, b; engrave/chamfer: paths | rect | polygon | text."""
    rect: tuple[float, float, float, float] | None = Field(None, description="[x0, y0, x1, y1] mm, work frame")
    polygon: list[XY] | None = None
    islands: list[tuple[float, float, float, float]] | None = None
    cx: float | None = None
    cy: float | None = None
    dia: float | None = Field(None, gt=0)
    a: XY | None = None
    b: XY | None = None
    paths: list[list[XY]] | None = Field(None, description="open or closed polylines for engrave/chamfer")
    text: str | None = Field(None, min_length=1, max_length=200)
    cap_height: float | None = Field(None, ge=0.5, le=500)
    font: Literal["sans", "serif", "typewriter", "condensed", "handwritten"] | None = None
    x: float | None = Field(None, description="text origin X")
    y: float | None = Field(None, description="text origin Y")


class Tabs(_Strict):
    count: int = Field(ge=0, le=32)
    width: float = Field(gt=0)
    height: float = Field(gt=0)


class Lead(_Strict):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)
    in_: Literal["ramp"] = Field("ramp", alias="in")
    out: Literal["retrace"] = "retrace"


class Options(_Strict):
    side: Literal["outside", "inside"] | None = Field(None, description="profile only")
    tabs: Tabs | None = Field(None, description="profile only")
    lead: Lead | None = Field(None, description="profile only")
    climb: bool | None = Field(None, description="profile only")
    width: float | None = Field(None, ge=0.05, le=10, description="chamfer only: chamfer width, mm")


class Pin(_Strict):
    """Fix any of these; the solver honours them, reports the cost against the unpinned choice, and
    refuses (naming the reason) if a pin breaks tolerance or a safety limit. Optimize returns pins
    for its chosen plan and every frontier point: send one back to apply it."""
    tool: str | None = Field(None, description="tool key, e.g. '201'")
    dial: int | None = Field(None, ge=1, le=6)
    ap: float | None = Field(None, gt=0, description="axial depth per pass, mm")
    ae: float | None = Field(None, gt=0, description="radial stepover, mm")
    strategy: str | None = Field(None, description="'single', 'rough+finish' or 'rough+finish 0.1 mm'")
    feed: float | None = Field(None, gt=0, description="mm/min (capped by the model; over it is refused)")


class Feature(_Strict):
    id: str = Field(min_length=1, max_length=64)
    kind: Kind
    geometry: Geometry | None = Field(None, description="optional only for face (defaults to the whole stock)")
    depth: float | None = Field(None, gt=0, description="mm; chamfer may omit it (set by width and V angle)")
    intent: Intent | None = None
    pin: Pin | None = None
    options: Options | None = None


class JobSpec(_Strict):
    name: str = Field("studio-job", max_length=64)
    machine: str | None = Field(None, description="machine profile id; omit for the machine Studio's Control drives")
    stock: Stock
    tools: list[str] = Field(default_factory=lambda: ["102", "201", "112"],
                             description="tool keys from studio_tools (e.g. 102, 201, 112, 301, 302)")
    defaults: Intent | None = None
    features: list[Feature] = Field(min_length=1, max_length=200)
    single_tool: bool = True
    lost_motion_comp: bool = True
    deflection_comp: bool = True
    stack: dict | None = Field(None, description="what is under and around the stock (tools/intent/stack.py: "
                               "version 1, under auto|spoilboard|sheet|plate|parallels|open, hold, through, ...); "
                               "omit it and the job plans as before the stack existed")


def spec_json(spec: JobSpec) -> dict:
    """The JSON the server takes (aliases, no Nones)."""
    return spec.model_dump(by_alias=True, exclude_none=True)


# ---- motion approvals -----------------------------------------------------------------------------
SetupVerb = Literal["choose", "toggle", "field", "next", "back", "later", "retry", "cancel", "close", "help", "goTo"]
MotionAction = Literal["home", "unlock", "jog", "move", "demo", "job.run", "job.resume", "job.continue", "motion.resume",
                       "motion.feed"]


class Target(_Strict):
    x: float | None = None
    y: float | None = None
    z: float | None = None


class MotionParams(_Strict):
    """Fields per action: jog {axis, dist, feed?}; move {target, frame?, feed?, safe_z?};
    demo {id, params?}; job.run {mode, comp?, gov?}; job.resume {from_line?, mode?, after_stop?, comp?};
    home / unlock / job.continue / motion.resume: none."""
    axis: Literal["X", "Y", "Z"] | None = Field(None, description="jog")
    dist: float | None = Field(None, description="jog distance, mm (sign = direction)")
    feed: float | None = Field(None, gt=0, description="jog / move feed, mm/min")
    target: Target | None = Field(None, description="move target")
    frame: Literal["machine", "work"] | None = Field(None, description="move frame")
    safe_z: float | None = Field(None, description="move travel height")
    id: str | None = Field(None, description="demo id from studio_demos")
    params: dict[str, float | int | str | bool] | None = Field(None, description="demo parameters")
    mode: Literal["air", "real"] | None = Field(None, description="job.run; job.resume (default: the stopped run's)")
    comp: bool | None = Field(None, description="job.run: lost-motion compensation")
    gov: bool | None = Field(None, description="job.run: acoustic feed governor")
    gov_db: float | None = Field(None, description="job.run: governor threshold, dB")
    job_id: str | None = Field(None, description="job.run: refuse unless this job is the loaded one")
    pct: float | None = Field(None, ge=10, le=200, description="motion.feed: the feed override, percent")
    from_line: int | None = Field(None, ge=1, description="job.resume: the job.nc line (default: where it stopped)")
    after_stop: bool | None = Field(None, description="job.resume: false = a fresh run from from_line, not the stopped one")


NEEDS = {"jog": ("axis", "dist"), "move": ("target",), "demo": ("id",), "job.run": ("mode",), "motion.feed": ("pct",)}


def motion_body(action: str, p: MotionParams | None) -> dict:
    """Check the params match the action, then the JSON the approvals route takes."""
    d = p.model_dump(exclude_none=True) if p is not None else {}
    miss = [k for k in NEEDS.get(action, ()) if k not in d]
    if miss:
        raise ValueError(f"{action} needs {', '.join(miss)}")
    allowed = {"home": (), "unlock": (), "job.continue": (), "motion.resume": (),
               "jog": ("axis", "dist", "feed"), "move": ("target", "frame", "feed", "safe_z"),
               "demo": ("id", "params"), "job.run": ("mode", "comp", "gov", "gov_db", "job_id"),
               "job.resume": ("from_line", "mode", "after_stop", "comp"),
               "motion.feed": ("pct",)}[action]
    extra = sorted(set(d) - set(allowed))
    if extra:
        raise ValueError(f"{action} does not take {', '.join(extra)}")
    return d


# ---- learn ----------------------------------------------------------------------------------------
LearnAction = Literal["start", "step", "run_sim", "abort"]


# ---- CAM documents (the Design/Manufacture document, tools/studio/js/ws/doc.js) --------------------
class CamFeature(BaseModel):
    model_config = ConfigDict(extra="allow")  # sketch geometry, intent, ops: the UI's own fields
    id: str = Field(min_length=1)
    kind: str = Field(min_length=1)


class CamSetup(BaseModel):
    model_config = ConfigDict(extra="allow")
    stock: dict
    features: list[CamFeature]


class CamDocument(BaseModel):
    """The whole document as Studio saves it (version 1). Unknown fields are kept as they are."""
    model_config = ConfigDict(extra="allow")
    version: Literal[1] = 1
    name: str | None = Field(None, max_length=200)
    setups: list[CamSetup] = Field(min_length=1, max_length=50)


DOC_NAME = r"^[a-z0-9][a-z0-9_-]{0,63}$"


# ---------------------------------------------------------------- agent-drafted parts (studioapi/draft.py)
Matters = Literal["fit", "tolerance", "cosmetic", "dontcare"]
DraftMaterial = Literal["6061", "brass 360", "1018 steel", "304 stainless", "hard maple", "red oak", "walnut", "pine",
                        "mdf", "birch plywood", "acrylic", "hdpe", "delrin", "fr4"]


class DraftOutline(_Strict):
    rect: tuple[float, float] | None = Field(None, description="[width, height] mm, corner at 0,0")
    polygon: list[XY] | None = Field(None, min_length=3, max_length=2000, description="closed outline, mm")


class DraftHole(_Strict):
    x: float
    y: float
    dia: float = Field(gt=0, le=500)
    depth: float | None = Field(None, gt=0, le=300, description="omit for through")
    matters: Matters | None = Field(None, description="omit unless the person said how much this hole matters: "
                                    "OtterCNC then picks the tightest class this machine holds")


class DraftPocket(_Strict):
    rect: tuple[float, float, float, float] | None = Field(None, description="[x0, y0, x1, y1] mm")
    polygon: list[XY] | None = Field(None, min_length=3, max_length=2000)
    depth: float = Field(gt=0, le=300)
    islands: list[list[XY]] | None = Field(None, max_length=2000, description="outlines left standing inside")


class DraftSlot(_Strict):
    a: XY
    b: XY
    depth: float = Field(gt=0, le=300)


class DraftText(_Strict):
    text: str = Field(min_length=1, max_length=200)
    x: float = Field(description="left end of the letters' baseline, or the middle of the text with center")
    y: float
    center: bool = Field(False, description="x, y is where the middle of the text goes")
    height: float = Field(ge=0.5, le=500, description="cap height, mm")
    depth: float = Field(0.3, gt=0, le=50)


class DraftCarve(_Strict):
    kind: Literal["vcarve", "engrave", "face", "chamfer"] = Field(
        description="vcarve: a closed shape carved with a V-bit, sharp corners (logos, lettering drawn as shapes). engrave: lines "
                    "followed at one depth. face: skims the top flat (no shape: all of it). chamfer: bevels edges with a V-bit")
    rect: tuple[float, float, float, float] | None = Field(None, description="[x0, y0, x1, y1] mm")
    polygon: list[XY] | None = Field(None, min_length=3, max_length=2000)
    islands: list[list[XY]] | None = Field(None, max_length=2000, description="vcarve: openings left standing inside the shape")
    paths: list[list[XY]] | None = Field(None, max_length=2000, description="engrave, chamfer: lines, each [[x, y], ...]")
    depth: float | None = Field(None, gt=0, le=300, description="vcarve: the deepest it may go (wide parts get a flat floor)")
    width: float | None = Field(None, ge=0.05, le=10, description="chamfer: the size of the bevel, mm")
    name: str | None = Field(None, max_length=80)


FeatureOp = Literal["add", "update", "mark", "remove", "job", "outline", "hold", "machine"]
ToolAction = Literal["list", "add", "edit", "measure", "remove", "check", "shelf"]


class DraftPart(_Strict):
    """2.5D part: outline cut from stock of this thickness, plus holes, pockets, slots and text (mm, Z down
    from the top face, front-left corner at 0,0)."""
    thickness: float = Field(gt=0, le=300)
    material: DraftMaterial | None = Field(None, description="what the stock is: what the person said. Leave it out when they have not "
                                           "said: the job keeps its own, or starts on the one they usually cut; with neither, ask them")
    outline: DraftOutline | None = None
    holes: list[DraftHole] = Field(default_factory=list, max_length=200)
    pockets: list[DraftPocket] = Field(default_factory=list, max_length=200)
    slots: list[DraftSlot] = Field(default_factory=list, max_length=200)
    text: list[DraftText] = Field(default_factory=list, max_length=200)
    carves: list[DraftCarve] = Field(default_factory=list, max_length=200)
    replace: bool = Field(True, description="replace the job's part (default) or add to it")
    up: Literal["+Z", "-Z", "+X", "-X", "+Y", "-Y"] | None = Field(
        None, description="the model face that is up in setup 1 (studio_step_import gives it; pass it through)")
    frame: dict | None = Field(None, description="the import's model-to-setup frame {up, R, t}: pass it through")
    setups: list[dict] = Field(default_factory=list, max_length=5,
                               description="later setups from studio_step_import (each {up, held, ...}): pass them through")
