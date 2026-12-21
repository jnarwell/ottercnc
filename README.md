# OtterCNC

Say what the part must do. OtterCNC plans the cutting against a measured model of your machine.

OtterCNC is free, open-source software for CNC machines. It learns your machine with guided tests,
turns what a part must achieve (tolerance, finish, material) into a cutting plan, runs the job on
Grbl, grblHAL, FluidNC or LinuxCNC, and watches the cut.

**Download:** [ottercnc.org](https://www.ottercnc.org) (Mac, Windows, Linux). Every green build of
`main` is published as the latest [release](https://github.com/jnarwell/ottercnc/releases), and the app
tells you when a newer one is out.

**Status:** early. Builds are unsigned: on a Mac, right-click → Open the first time; on Windows,
More info → Run anyway.

## Run from source

```
cd tools && uv run python gserve.py --sim      # the app in a browser, with a simulated machine
cd desktop && uv run python studio_main.py      # the desktop shell
```

## Layout

- `tools/`: the app (server, planner, Learn, controllers, UI)
- `desktop/`: the Mac, Windows and Linux app shell and builds
- `studio-bridge/`: the LinuxCNC bridge
- `website/`: ottercnc.org
- `brand/`: the OtterCNC mark

## Licences

See [LICENSING.md](LICENSING.md): GPL-3.0-or-later for the app, Apache-2.0 for formats, adapters
and the agent API, CC-BY 4.0 for machine profiles and shared data. Contributions: [CONTRIBUTING.md](CONTRIBUTING.md).
