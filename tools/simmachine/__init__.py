"""The one machine simulator, built from a machine profile (docs/machines/PROCESS.md).

A preset (studioapi/library/<id>.json, or one of its configure options) is the input. Its `sim`
block (or, where it has none, its params and the drive type's typical values) gives:

  spec.py         the SimSpec: travel, axes, drive and motor types, controller family and dialect
                  settings, spindle, bed, tool changer, rotary, error terms with their sources
  drives.py       error models by drive type (belt, lead_screw, ball_screw, rack_pinion) and motor
                  type (stepper_open, stepper_closed, servo): the AxisParams machine_model runs
  controllers.py  the controller registry: grbl11 -> simgrbl.SimGrbl, grblhal / fluidnc ->
                  controllers.firmsim with the machine's mechanics (firmmech.py), haas_ngc -> the
                  same motion plus controllers/haas_sim.py on the network, <family> ->
                  controllers/sim_<family>.py when a machine agent writes one
  layout.py       where the simulated dials, force gauges, plate and tool-length sensor sit, from
                  the bed and travel
  tooling.py      tool changer (M6 Tn: takes its time, changes the tool length the probe sees) and
                  rotary (A axis: moves, reports in the status line), for mills that have them
  build.py        bench_for(machine id) -> sim.SimBench, and the process-wide pieces (travel box)
  api.py          the server side of picking a simulated machine (list, current, switch)

`gserve.py --sim` alone and `--sim haas` are unchanged: the Shapeoko 4 XL bench with its fitted
model (models/shapeoko4xl.json), which is the belt model's instance for that machine.
"""
