# LinuxCNC: licences, and how we use it

Checked 2026-12-20 against a blobless clone of `github.com/LinuxCNC/linuxcnc` at
`19dafec5045673de957ddcf9ce6ed9e17cf5a885` (master, 2026-12-14, VERSION `2.10.0~pre2`,
37,105 commits, 486 authors since 2003-10-11). Clone:
`~/Desktop/Projects/_third-party/cnc/linuxcnc`. Sources: `COPYING`, `COPYING.more`,
`debian/copyright` (DEP-5 machine-readable, per-path), per-file headers.

## What the licences are

| Path (from `debian/copyright`) | Licence | Matters to us because |
|---|---|---|
| `*` (default) | **GPL-2.0-or-later** | most of the tree |
| `src/emc/tp/*`, `src/emc/motion/*`, `src/emc/rs274ngc/*`, `src/emc/kinematics/*`, `src/emc/task/*`, `src/emc/usr_intf/*` (includes the `linuxcnc` Python module, `emcmodule.cc`), `src/emc/nml_intf/*`, `src/emc/ini/*`, `src/hal/utils/*`, `include/hal.h`, some HAL drivers | **GPL-2.0-only** | the planner, backlash/screw comp, interpreter (G10/G38/G43) and the Python API are all GPL-2.0-only |
| `src/emc/tp/cruckig/*` | **MIT (Expat)**, © 2025 Yang Yang, © 2021-2024 Lars Berscheid (pure-C port of Ruckig) | the one permissive piece of the planner; upstream Ruckig is MIT too |
| `src/emc/tp/ruckig_wrapper.*` | GPL-2.0-only | the glue around cruckig |
| `src/hal/hal_lib.c`, `src/hal/hal_priv.h`, `include/linuxcnc.h` | LGPL-2 | HAL core interface |
| `src/libnml/*` (most), `src/libposemath/*` | LGPL-2 (derived from NIST RCS) | NML messaging, pose maths |
| `src/libnml/inifile/*` and a few buffer files | GPL-2.0-only | |
| `src/rtapi/*` | LGPL-2.1-or-later | realtime API |
| `src/hal/classicladder/*` | LGPL-2.1-or-later | |
| `src/emc/rs274ngc/array1.hh` | Boost-1.0 | |
| `lib/python/rs274/OpenGLTk.py`, two qtvcp widgets | BSD-3-Clause | |
| `docs/*` | **GFDL-1.1-or-later** (no invariant sections) | the documentation we read for behaviour |
| some SVGs, `ax_python_devel.m4`, a gcmc library, an Octave script | GPL-3.0-or-later | |
| a few icon sets / docs images | CC-BY-3.0, Expat | |

Notice in `COPYING.more` and `debian/copyright`: much of LinuxCNC derives from NIST's EMC1, which
was public domain, but **LinuxCNC itself is not public domain**; anyone wanting the public-domain
code must go to the original EMC1, not LinuxCNC.

## Our position (owner decision, 2026-12-20)

Studio's licence is undecided (leaning MIT/Apache). The owner's rule for this work: **do not take
code wholesale from LinuxCNC (or anything else), whatever its licence. Reimplement behaviour in our
own code and cite the commit, issue, doc or paper it came from.** That applies to the MIT cruckig
code too.

How this branch follows it:

- No LinuxCNC source text, comments, identifiers-as-structure or test fixtures were copied into
  `tools/`. GPL source was read to understand behaviour; the implementations were written from the
  documented behaviour (GFDL docs), commit messages, issue reports, and our own derivations
  (written out in the module docstrings, e.g. `motion/corners.py`), and checked numerically in
  our own tests.
- Every borrowed behaviour cites its source (commit hash, issue number or doc file) in the
  docstring or test that implements or checks it.
- The adapter (`tools/controllers/linuxcnc.py`) talks to a running LinuxCNC through its Python
  module in our process **only if the user has it installed**; it is imported lazily and never
  vendored. Note: the `linuxcnc` Python module is GPL-2.0-only (`src/emc/usr_intf/axis/extensions/
  emcmodule.cc`). Importing it into a process links it in that process; if Studio is ever
  distributed closed or under a non-GPL-compatible licence, run the adapter as a separate process
  that speaks our node protocol over a socket (the arrangement PLATFORM.md already describes for
  Moonraker), so Studio and LinuxCNC stay separate programs. GPL-2.0-only is also incompatible with
  Apache-2.0 for combined works, which is one more reason to keep the boundary a process boundary.
- Docs quoted in `docs/prior-art/*` are short attributed quotations for commentary, not copies of
  sections.

## What to re-check if this changes

- If Studio ships the adapter in-process with a non-GPL licence: move it behind a process boundary
  first.
- If anyone wants cruckig itself: it is MIT, so it could be used with attribution, but the owner's
  rule says reimplement (Ruckig's method is published: Berscheid & Kröger, "Jerk-limited Real-time
  Trajectory Generation with Arbitrary Target States", RSS 2021).
- Re-run `grep -n "^Files:\|^License:" debian/copyright` after pulling: the per-path table above is
  only as current as that file.
