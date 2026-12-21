"""Studio intent engine: outcome-specified CAM.

You say what must be achieved (tolerance, finish, priority per feature); this package
decides what the machine does (tool, router dial, step-down, engagement, feed, ramp and
lift strategy, compensation), from the measured machine profile, and explains every
choice: which limit binds, by how much, and which measurement it rests on.

    profile.py     machines/<id>/profile.json reader/writer (+ the seeded Shapeoko 4 XL)
    spec.py        the outcome spec: features, intents, material, tools
    model.py       the fitted physics, vectorised (forces, chatter, limits, time, wear)
    optimize.py    the sweep: candidates -> Pareto frontier -> choice + the next test
    solve.py       chosen candidate -> toolpaths (cam.ops) -> per-segment feeds + explain
    compensate.py  deflection pre-offset and lost-motion compensation
    emit.py        job.nc + job.json + dfm.txt + explain.json for tools/jobrun.py
    api.py         plain functions for the HTTP layer

Imports follow the rest of tools/: run with tools/ on sys.path (`from intent import api`).
"""
