"""Behaviour learned from open-source CNC senders (gSender, bCNC, CNCjs, AxioCNC),
reimplemented here from their issue reports, commit messages and documentation.

No source code from those projects is copied (docs/prior-art/licences-senders.md). Each module
names the reports it answers; docs/prior-art/sender-failures.md has the full list.

heightmap  probe-grid surface map, bilinear Z correction of a job's segments
probing    touch-plate, corner and tool-length (BitSetter-style) arithmetic and probe plans
macros     operator macros with variables, compiled to the job runner's G-code subset
estimate   job time from a Grbl-style planner (junction deviation, trapezoids, overrides)
(recovery   merged into tools/resume.py: one resume-at-line implementation, with locate())
modal      Grbl parser-state ($G) and offset ($#) reports, and the hazards they reveal
joblint    static safety checks on a job's segments (plunges, first move, depth)
calib      gSender-style calibration arithmetic (XY squareness, axis scale)
"""
