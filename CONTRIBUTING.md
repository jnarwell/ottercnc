# Contributing to OtterCNC

Thanks for helping. A few things keep the project safe to run on real machines.

## Before you start

- Open an issue first for anything larger than a small fix, so we can agree the approach.
- Never test against a real machine from an automated test. Tests use the simulator
  (`gserve.py --sim`) and `controllers.simserver`, on their own ports.

## Running it

    cd tools
    uv sync
    uv run pytest -n auto -q                     # the test suite
    uv run python gserve.py --sim --port 8870 --no-record --no-mic
    # then open http://localhost:8870/studio/

The desktop app lives in `desktop/` (`uv sync` there, `bash build.sh` to package).
The LinuxCNC bridge lives in `studio-bridge/`.

## Pull requests

- Add or update tests with every behaviour change; the suite must pass.
- Keep motion-related changes small and explain the safety reasoning in the PR.
- Do not commit recordings, camera frames, session logs, personal paths, hostnames or tokens.
  Every published file passes a release scan for these.
- Machine profiles you share are published under CC BY 4.0 (`DATA_LICENSE.md`).

## Licence of your contribution

By opening a pull request you agree to the Contributor Licence Agreement in `CLA.md`:
your contribution is licensed under the same licence as the files it changes
("inbound = outbound"), and you grant the maintainer the right to relicense contributions to
the Apache-2.0 parts (adapters, formats, agent API).
