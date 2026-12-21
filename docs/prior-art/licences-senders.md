# Sender prior art: licences and what we took

Checked 2026-12-20 against full-history clones in `~/Desktop/Projects/_third-party/cnc/`.

| Project | Clone at | Licence file | SPDX | Notes |
|---|---|---|---|---|
| gSender (Sienci-Labs/gsender) | `cba05a910` | `LICENSE` | **GPL-3.0-only** | Forked from CNCjs (MIT). Relicensed in `275e5d3ef` (2021-04-12, "Updated License": MIT text replaced by GPLv3, "under version 3 of the License", no "or later"). `package.json` still says `"license": "MIT"` (left over from the fork); the LICENSE file governs. GitHub's API reports NOASSERTION. Code from before 2021-04-12 that came from CNCjs is still MIT in CNCjs itself, but we treat all of gSender as GPL-3.0. |
| bCNC (vlachoudis/bCNC) | `67fbcb4` | `LICENSE.md` (GPLv2 text), `setup.py` `license="GPL-2.0-only"` | **GPL-2.0-only** | `LICENSE.MIT` covers one sublicensed component (MeshCut, `lib/meshcut.py`, MIT, Julien Rebetez), not bCNC. |
| CNCjs (cncjs/cncjs) | `b2a1b800` | `LICENSE` | **MIT** | Copyright (c) 2015-2017 Cheton Wu. |
| AxioCNC (rsteckler/AxioCNC) | `0cd63d4f` | `LICENSE` | **MIT** | Fork of CNCjs: "Copyright (c) 2015-2017 Cheton Wu (cncjs), Copyright (c) 2024-2026 AxioCNC Contributors" (`d8900d58`). |

Also present in that folder from other work (not mined here): grbl, grblHAL-core, FluidNC, linuxcnc.
The Grbl facts cited in tests (`LINE_BUFFER_SIZE 80`, `RX_BUFFER_SIZE 128`, G53 ignoring G91/offsets
in `gcode.c`, inverse-time rate scaling in `planner.c`) are facts about the firmware's behaviour,
not code we use.

## Rule we followed

Owner's decision (2026-12-20): **no code taken from any of these projects, including the MIT ones.**
Behaviour is reimplemented in our own code, and each module or test cites the issue, PR or commit it
came from. Small unavoidable fragments that are facts (a protocol constant, a report format such as
`[PRB:x,y,z:1]`, `[GC:...]`, a buffer size) are fine with a citation.

## What we reused

**No source code from any of these projects.** Nothing copied, translated or paraphrased line by line.

What we did take, all of it facts or behaviour, each with its citation in the code:

| Ours | What it is | From (cited) |
|---|---|---|
| `tools/prior_art/heightmap.py` | the *behaviour* of autolevel (probe grid, bilinear correction, clamp to edge, correct pure plunges, absolute-only, mm-only, node-XY storage, fail on a missed touch) | bCNC #603 #954 #953 #551 #1475 #1076 #599 #1233 #1813 #1206 #956, commits 6cf1728 637f8a2 d745aec 7894fb7; CNCjs #1070 23a19a3b 78b68238 #990 |
| `tools/prior_art/probing.py` | plate/corner/tool-length arithmetic (geometry), two-stage probe sequence (common practice) | gSender #466 #64 #477 #594 #723 #411 #673 #870; bCNC #1278 #1035 #1029 #1364 #1216 ef697b5 |
| `tools/prior_art/macros.py` | macro variable *names* `posx posy posz xmin xmax ymin ymax zmin zmax` (so users' existing macros read the same) | CNCjs macro widget docs; CNCjs #944 291878e7; gSender 93a0e53fc #911 |
| `tools/prior_art/estimate.py` | the published junction-deviation model and a two-pass planner, written from the formula | gSender #715 #611 #648; bCNC e958f07 |
| `tools/prior_art/recovery.py` | "locate the executing line, not the sent one"; resume entry at the start of the move | gSender #781 97151383b #155 #240 2526b5a65 747d7ba58 2786c8146; bCNC #1524 adab60e |
| `tools/prior_art/modal.py` | the `$G` / `$#` / `$$` report formats (Grbl's, documented) | CNCjs #469 #206 #140 #204; bCNC #1208; gSender #118 #504 03cb60821 |
| `tools/prior_art/calib.py` | law of cosines for squareness; steps x commanded/measured for scale (textbook) | gSender Squaring and Movement Tuning wizards (protocol only) |
| `tools/prior_art/joblint.py` | the three surfacing failures as checks | gSender 9422b6e24; CNCjs #184; bCNC #1524 #1487 |

If Studio's licence ends up MIT or Apache-2.0, none of the above creates an obligation: nothing
copyrightable from these projects is in our tree. If anyone later wants to copy CNCjs/AxioCNC code
(MIT), it needs the owner's approval first (it is against the rule above), and then the MIT notice
must travel with it and be listed here.
