"""Learn your machine: a guided, resumable programme from "new machine" to a measured profile.

  catalog    every test as data (what it measures, equipment, setup, risk, builder, analysis)
  checks     setup checks, the lessons from 2026-12-13 .. 12-19 written as data
  analyses   recording -> profile values, on top of the existing analyses
  profile    machines/<id>/profile.json + history.jsonl, registry
  programme  per-machine state, recommendation, the wizard session (learn_state.json)
  ingest     what this repo already measured on the Shapeoko -> machines/shapeoko-4xl
  api        pure functions for the HTTP layer
"""
