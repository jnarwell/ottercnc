# Studio: product spec

Draft 2026-12-20. The shared brief for every build and audit agent. PLATFORM.md is the
architecture underneath; this file says what the user-facing product is.

## The idea, in one line

**You say what must be achieved; the software decides what the machine does.**
Today's CAM asks for actions (feed, rpm, stepover, depth) and leaves the person to guess
what part comes out. Studio asks for outcomes (this wall within ±0.02 mm, this finish, this
much tool life, as fast as possible) and solves for the actions from a *measured* model of
the specific machine, the way FDM slicers already hold volumetric-flow and layer-time limits.

Evidence it works (all on Jamie's Shapeoko 4 XL, 2026-12-13 → 12-19):
- lost motion measured at 129 µm, then recovered blind from cut metal at 132 µm;
- feed scheduling cut cycle time 19% at unchanged part sizes, predicted in writing first;
- the chatter map: same path and feed at six spindle speeds; the thick-chip (low-rpm)
  slots wandered off line, the thin-chip ones stayed straight. Deflection is set by chip.

## Who uses it

A person who knows what part they want but should never have to pick a feed again, on
their own machine (router, mill, later lathe and printer). Also: their agent, through the
same API the UI uses.

## The five workspaces (one app, tabs like Fusion's workspace switcher)

1. **Design**: bring in geometry (SVG, DXF, STEP/STL faces as 2.5D regions, text, simple
   shapes and sketches with dimensions). Light CAD, not a full modeller: enough to make
   nameplates, brackets, pockets, holes, test coupons.
2. **Manufacture** (the core): Setup (stock, work zero, fixtures/clamps, keep-outs) →
   features (pocket, profile, hole, slot, face, engrave/V-carve, chamfer, thread mill later)
   → **intent** per feature (tolerance, finish, priority) → the solver picks tools, rpm,
   feeds, engagement, step-downs, ramp strategy, per segment, and **explains why**
   (which limit is binding: deflection, chatter, spindle power, machine max rate, tool life).
   Simulation with stock removal and a timeline; predicted sizes, time, sound and risk.
3. **Learn** (learn-your-machine): a guided wizard. Pick machine type → see the equipment
   each test needs (dial indicator, pins, calipers, force gauge, mic, camera, scrap plate)
   → setup instructions with pictures/3D → run (sim first, then real with approval) →
   results feed the machine profile (stiffness, lost motion, chatter lines, spindle map,
   force-per-chip, accuracy) with confidence and what's still unmeasured.
4. **Optimize**: the sweep. "I tried N combinations in the fitted model, here is the
   frontier (time vs. predicted error vs. tool wear), here is the chosen one and why, here
   is the one physical test that would most reduce uncertainty."
5. **Control**: the live machine. Twin in the centre (follows the real machine), jog
   (step/continuous/go-to/saved positions), work zero, probing/BitSetter, run with
   air-cut → real-cut gating, feed override, hold/stop, camera + sound + log panes,
   recording always on.

Several machines: a machine switcher (fleet), each with its own profile and history.

## Non-negotiables

- **Professional desktop-tool feel, not a web page.** Familiar to Fusion 360 Manufacture /
  SolidWorks CAM users: ribbon/toolbar by workspace, browser tree (Setup → Stock, WCS,
  Fixtures → Operations), properties inspector, central viewport with view cube and
  standard views, bottom timeline/simulation bar, status bar, keyboard shortcuts, context
  menus, undo/redo. No plain `<select>` dropdowns: segmented controls, chips, icon buttons,
  steppers, searchable pickers.
- **Safety below the UI and below any agent**: the existing safety kernel (homed box,
  front keep-out, watchdog, pre-run checks, real cut needs a human confirm and the router
  tick) is never bypassed. Agents can plan and simulate freely; real motion needs a human.
- **Honest about knowledge**: every prediction carries its confidence and which measurement
  it rests on; unmeasured → say so and offer the Learn test that would measure it.
- **Recording is the measurement**: every session kept, analysis re-runnable.
- **Agent access**: one documented API (HTTP + an MCP server + a CLI) covering everything
  the UI can do, with the same safety gates.

## What already exists (reuse, don't rewrite)

`tools/`: sender + safety (grbl, portd, service, safety, policy, holdjog, speeds branch),
job runner (jobrun), CAM (cam/: geom, ops, gcode, dfm, feedsched, ladders, soundmap,
stocksim, preview), machine model + fitting (machine_model, fit_model, lostmotion,
edge_model), tests and suites (suites, program, executor, touch, gaugetest, soundsuite),
sensing (camera, audio, acoustic, chatter, vision_*, dialmeter, gaugeread), the twin UI
(twin/ + twin.py, moveplan, fixtures, camcal, clampvision), simulator (sim, simgrbl,
simjob, simaudio). Data and evidence: 2026-12-1x/, jobs/, calibration/, edge/EDGE.md.
