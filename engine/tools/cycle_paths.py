"""The paths the artifact cycle, the gate wrappers, and the interactive entry points write to or delete, the two green-finish switches, the review-reload switch, the snapshot-install switch, and the switch of the engine suite's RAM disk, in a module that imports nothing from the repo.

The paths are the green records each keyed stage skips on, the lock the type check holds while it decides and runs, the cycle summary, the run_build and conform summaries the driver unlinks before it spawns those steps, the build-log root each pass creates a run directory under, and the cycle's own directory, `CYCLE_VAR`, which holds the pass lock, each pass's scratch directory, and the pass's fold claim (`FOLD_CLAIM_NAME` in `engine/build-blood/windows_route.blood`), which says which output held as a base and segments folds this pass. The autouse fixture `_redirect_cycle_writes` in `engine/conftest.py` points them under `tmp_path` for every engine test, except `DEEP_SWEEP_GREEN`, `TARGETED_SWEEP_GREEN` and `DEEP_REPLAY_GREEN`, which the tests that use them redirect. Writers read them as `cycle_paths.BUILD_GREEN` at call time, never through a copy bound at import or in a default argument, so the redirect reaches every write. `ENGINE_GATE_EXEMPT_PREFIXES` is here because the same conftest derives its forbidden trees from it. `GATE_LOCK` is the one path outside the checkout: the machine's gate lock, one file per user that every clone and worktree shares (`artifact_cycle.gate_lock`), whose holder names itself to its children in `GATE_LOCK_HOLDER_ENV`; the redirect points it under `tmp_path` too and clears the variable.

The module imports nothing from the repo because `closure_of` in `engine.tools.contracts_closure` adds both conftests' static import closures to every test's closure. A conftest that imported the cycle driver to patch these paths would put engine/pipeline/ and engine/review/ into every closure, and no pipeline edit could let a test be skipped. `engine/test_contracts_closure.py` checks the conftests' imports.

`RETENTION_ENABLED` and `READINESS_ENABLED` switch off the two green-finish stages whose targets come from the live tree, not from a path here. The retention pass prunes the build-log runs, and the readiness checklist reads the served corpus and the root autosave; the same switch keeps a pass from reading the working tree's git status for the gates it owes outside the cycle (`artifact_cycle._run_pass`, `owed_gates`). The engine suite sets both to False so a test that reaches a green finish leaves the live repo alone. `_finish` in `artifact_cycle` reads both at call time, so a test that checks either stage sets its switch back to True and patches the callable.

`REVIEW_RELOAD_ENABLED` switches off the reload the cycle sends to a listening review server after an assets refresh or a pass that moved the served corpus (`artifact_cycle._broadcast_review_reload`). The port is the live one, so the engine suite sets it to False, and a test mocking those steps cannot reload the reviewer's open tabs. A test that checks the reload sets it back to True and patches `artifact_cycle.force_reload`.

`SNAPSHOT_INSTALL_ENABLED` switches off the install of the accepted snapshot a pass runs on a machine that lacks it (`artifact_cycle.install_accepted_snapshot`), which reads the live tree's pointer, git history and engine/out/build, and can run a whole table build. The engine suite sets it to False, and a test that checks the install calls that function with its parts patched.

`ENGINE_RAM_DISK_ENABLED` switches the macOS RAM disk that `make test-engine` and gate:engine-contracts run the engine suite on (`engine_gate._suite_disk`, `artifact_cycle._contracts_disk`). The engine suite sets it to False, because a test that drives either gate on a Mac would otherwise attach a real disk with `hdiutil`, and a test that checks the disk sets it back to True with stand-ins for `hdiutil` and `diskutil`.
"""

from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BUILD_OUT = ROOT / "engine" / "out" / "build"
CYCLE_SUMMARY = ROOT / "engine" / "out" / "cycle_summary.json"
MAKE_TEST_GREEN = ROOT / "engine" / "out" / "make-test-green.json"
PYRIGHT_GREEN = ROOT / "engine" / "out" / "pyright-green.json"
# The lock a type check holds from before it reads its green record until it skips or its process exits (`pyright_gate.begin`).
PYRIGHT_LOCK = ROOT / "engine" / "out" / "pyright.lock"
BUILD_GREEN = ROOT / "engine" / "out" / "build-green.json"
CONFORM_GREEN = ROOT / "engine" / "out" / "conform-green.json"
DEEP_SWEEP_GREEN = ROOT / "engine" / "out" / "deep-sweep-green.json"
TARGETED_SWEEP_GREEN = ROOT / "engine" / "out" / "targeted-sweep-green.json"
# The deep replay's one green record, of the table every-set under every combination of the stylistic sets.
DEEP_REPLAY_GREEN = ROOT / "engine" / "out" / "deep-replay-every-set-green.json"
ENGINE_CONTRACTS_GREEN = ROOT / "engine" / "out" / "engine-contracts-green.json"
# Each pass writes its step logs under BUILD_LOGS_ROOT, and the green-finish retention pass keeps the newest BUILD_LOGS_KEEP run directories. Ten is about a working week of passes, and every run's logs can be regenerated by running the pass again.
BUILD_LOGS_ROOT = ROOT / "var" / "build-logs"
BUILD_LOGS_KEEP = 10
CYCLE_VAR = ROOT / "var" / "cycle"
# The machine's gate lock, per user and outside every checkout, so every clone and worktree on the machine waits on the same file. It is under /tmp rather than $TMPDIR, because a harness may point $TMPDIR at a directory of its own.
GATE_LOCK = Path("/tmp") / f"abbots-morton-spaceport-gate-{os.getuid()}.lock"
GATE_LOCK_HOLDER_ENV = "AMS_GATE_LOCK_HOLDER"

BUILD_SUMMARY_FILES = {
    "pipeline": BUILD_OUT / "pipeline_summary.json",
    "manual_pins": BUILD_OUT / "manual_pins_summary.json",
}
# The fonts run_build's green record holds the digests of (`green_record.artifacts_replaced`).
BUILD_FONTS = (BUILD_OUT / "Senior-Regular.otf", BUILD_OUT / "Senior-Bold.otf")
CONFORM_SUMMARY = BUILD_OUT / "conform_summary.json"

ENGINE_GATE_EXEMPT_PREFIXES = (
    "engine/review/jstests/",
    "engine/contact-allow.yaml",
)

RETENTION_ENABLED = True
READINESS_ENABLED = True
REVIEW_RELOAD_ENABLED = True
SNAPSHOT_INSTALL_ENABLED = True
ENGINE_RAM_DISK_ENABLED = True
