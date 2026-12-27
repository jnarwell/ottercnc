# Licensing

OtterCNC is copyright Jamie Marwell and contributors.

| What | Where | Licence |
|---|---|---|
| The application (server, Studio front end, twin, desktop app, CAM, motion, Learn) | everything not listed below | GPL-3.0-or-later, see `LICENSE` (the desktop app's About box already says "or later"; owner to confirm) |
| Controller adapters | `tools/controllers/` | Apache-2.0, see `tools/controllers/LICENSE` |
| LinuxCNC bridge (adapter) | `studio-bridge/` | Apache-2.0, see `studio-bridge/LICENSE` |
| Agent API (HTTP routes, MCP server, CLI, schemas) | `tools/agentapi/` | Apache-2.0, see `tools/agentapi/LICENSE` |
| Formats: outcome spec and machine profile | `tools/intent/spec.py`, `tools/intent/profile.py`, `tools/studioapi/profiles.py` | Apache-2.0, see `tools/intent/LICENSE-FORMATS` |
| Machine profiles and shared measurement data | profile files, data bundles | CC BY 4.0, see `DATA_LICENSE.md` |
| 3D models adapted from published machine designs: LongMill MK2 and AltMill (Sienci Labs), original X-Carve (Inventables) | `tools/twin/js/models/longmill-mk2-30x30.js` and its folder, `altmill-4x4.js`, `x-carve-1000mm.js` | CC BY-SA 4.0; credit and changes are in each file (LongMill: `longmill-mk2-30x30/LICENSE.txt`). Sienci's pages say "Creative Commons BY-SA" without a version; 4.0 is what Sienci's own Resources repository (`Sienci-Labs/Resources`) declares. Not endorsed by the makers |
| three.js (vendored) | `tools/twin/vendor/` | MIT, see `tools/twin/vendor/three.LICENSE` |
| xterm.js 6.0.0 and @xterm/addon-fit 0.11.0 (vendored) | `tools/studio/vendor/` | MIT, see `tools/studio/vendor/xterm.LICENSE` |
| Brand (name, logo, colours) | `brand/`, `site/img/` | all rights reserved; the code licences do not grant use of the OtterCNC name or logo |

The Apache-2.0 parts are permissive so that other senders, firmware and agent tools can
implement the same formats and talk to the same API without taking on the GPL.

The `tools/prior_art/` modules reimplement behaviour described in other projects' public issue
reports and documentation; no source code from those projects is copied
(`docs/prior-art/licences*.md`).
