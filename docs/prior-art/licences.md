# Firmware sources: licences and how we use them

Clones (full history) live outside this repo, in `~/Desktop/Projects/_third-party/cnc/`.

| Repo | Clone | HEAD at mining | Commits | Licence file | SPDX |
|---|---|---|---|---|---|
| gnea/grbl (Grbl 1.1, what our Shapeoko runs) | `grbl/` | bfb67f0 (2021-01-22) | 699 | `COPYING` | GPL-3.0-or-later |
| grblHAL/core | `grblHAL-core/` | bf39ad2 (2026-12-15) | 669 | `COPYING` | GPL-3.0-or-later |
| bdring/FluidNC | `FluidNC/` | 5ab6bc50 (2026-12-19) | 3578 | `LICENSE` | GPL-3.0-or-later (see the exceptions below) |

Notes per repo:

- **gnea/grbl.** `COPYING` is a notice naming Skogsrud, Jeon and Geisler, followed by the
  GPLv3 text. Every source header says "either version 3 of the License, or (at your option)
  any later version". The same file also carries an Atmel 2008 BSD-style notice for the
  serial/eeprom routines it derives from.
- **grblHAL/core.** `COPYING` is a "COPYRIGHT NOTICE FOR grblHAL core" followed by GPLv3.
  Headers say "Copyright (c) 2017-2026 Terje Io" and include Jeon/Gnea for the parts that come
  from Grbl. The licence is v3 or later. Plugins (`grblHAL/Plugins_*`) are separate repos with
  their own licences. They were not needed, because `$I`/`$pins`/`$ES` output formats come from
  the core's report.c behaviour and the wiki.
- **bdring/FluidNC.** `LICENSE` says GPLv3-or-later governs "any files in this repository that do
  not explicitly specify different terms". The exceptions carry their own SPDX headers:
  - 22 files are Apache-2.0, mostly the ESP-IDF-derived code in `FluidNC/esp32/` and the linker
    scripts in `FluidNC/ld/`;
  - 1 file is MIT;
  - 1 file is BSD-3-Clause (`capture/freertos`, `esp32/fatfs_tiny`, `rp2040`).

  We use none of these files. Headers such as `Main.cpp` say "governed by a GPLv3 license".

## What would force GPL on us

Our licence is undecided (leaning MIT or Apache-2.0). The following would bind this repo to
GPL-3.0 if copied in:

- **Any source text from the three repos.** That covers code, and also comments and tables
  copied verbatim from source files. Examples: `report.c` error/alarm string arrays, the
  `settings.c` default tables, the `planner.c` junction-deviation code, protocol.c's realtime
  switch, and FluidNC's `Error.cpp` / YAML schema classes.
- **Translations of those files into Python.** A line-by-line port is a derivative work, so
  "rewritten in another language" does not avoid the licence.
- **The FluidNC config schema handlers.** These are GPL code, unlike the YAML files users write.

The owner's rule (2026-12-20) is stricter than the licences require: **no code is taken
wholesale from any project, whatever its licence.** Behaviour is reimplemented in our own code
and each piece cites the commit, issue or doc it came from.

## What we did take, and why that is fine

- **Protocol facts.** We took error and alarm numbers, setting numbers ($0-$32, $100-$132,
  grblHAL $160-$165 backlash), realtime byte values, status-report field names, and buffer
  sizes (Grbl RX 128, LINE_BUFFER_SIZE 80; grblHAL 1024 / 257; FluidNC 256 / 256). They come
  from the interface docs (gnea/grbl wiki "Grbl v1.1 Interface", the grblHAL wiki, and
  wiki.fluidnc.com) and from observing the source's behaviour. Each is cited in the module that
  uses it. The message texts in `tools/controllers/codes.py` are our own wording.
- **Behaviours,** for example "cycle start is ignored during Hold:1" or "0x85 does not flush the
  RX buffer on Grbl 1.1". These are reimplemented in `tools/controllers/firmsim.py` and
  `link.py`, with the issue or commit cited.
- **Algorithms that are textbook or published,** implemented from the math rather than from
  their code:
  - the junction-deviation corner speed (Jeon's 2011 write-up: centripetal acceleration on a
    circle tangent to both segments);
  - trapezoid forward/backward passes;
  - chord-tolerance arc segmentation;
  - backlash take-up on reversal.

  These are in `tools/controllers/planner.py`.
- **Issue and commit references,** such as `gnea/grbl#837` or FluidNC 5ab6bc50. They cite, they
  don't copy.

We checked for copying on 2026-12-20. Every string literal in `tools/controllers/*.py` was
compared against the clones' C/C++ sources, the wiki CSVs and the changelogs, looking for any
run of 6 or more words in common. Three generic error phrases matched the gnea/grbl wiki CSV
(errors 19, 28, 35) and were reworded. No source identifiers appear (for example
`plan_compute_profile_nominal_speed`, `protocol_exec_rt_system`, or the `STATUS_*`/`EXEC_*`
constants).
