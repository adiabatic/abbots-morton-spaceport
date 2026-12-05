# Engine tools

Scripts for the engine. Each script's module docstring says what it does and how to run it.

Start here:

- `artifact_cycle.py` (`make artifact-cycle`; `make review-cycle`)
- `verdict_ready.py` (`make verdict-ready`)
- `probe.py`
- `cycle_timings.py` (`make cycle-timings`)
- `calibrate_budgets.py` (`make job-costs`)
- `deep_sweep.py` (`make conform-deep`)
- `memory_series.py` (`make memory-series`)
- `build_fonts.py` (`make all`)
- `release_fonts.py` (`make draft-release`)
- `fault_kit.py`
- `nested_lookup_kit.py`

`console.py` is a library that defines the line protocol every in-house child of the cycle prints. Read it before adding output to anything the cycle spawns.
