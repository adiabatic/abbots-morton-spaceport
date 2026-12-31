"""Run the commit-time artifact cycle in one command.

The cycle recompiles Senior-Regular.otf and checks it, builds the table-diff review corpus beside the served one (`engine.review.build`: the accepted snapshot of the build, which the tracked engine/review-snapshot.json names and var/keep/review-snapshot/ holds, against engine/out/build), and lands it, carrying the verdict store onto it by unit id (the sweep binary's `ams-sweep land`, `engine/sweep-blood/land.blood`). It then runs the gates. It always ends with a summary table, even on failure, and a green pass ends with the readiness checklist, above which a `review diff` line counts the corpus's unaccepted changes since the snapshot (`readiness_block`, `verdict_ready.diff_summary_line`). The diff is a row and a line, never a red gate: a pass whose corpus holds unaccepted changes ends green and READY, and `make review-accept ARGS=--apply` accepts them.

The terminal shows one banner per step with that step's description, the phases and counters its child prints, every warning, and a closing line. All child output is written under var/build-logs/<stamp>-<short sha>/: one log per step with stdout and stderr merged in arrival order, plan.txt, and a copy of the terminal output. var/build-logs/latest points at the newest run, and a failed step's log is replayed under its banner. engine.tools.console defines the line protocol children print and the renderer that reads it.

A pass refuses before it parses its command line while the alphabet switch (`spec_load.RUNES_ENV`) is set outside the fault kit (`spec_load.small_alphabet_refusal`), so a shell that leaks it cannot build a small alphabet into the live tree.

A pass started on the command line in the foreground of an agent harness's shell refuses before its first stage of minutes, the accepted snapshot's install, which can end in its remake, or a step of its resolved plan (`foreground_refusal`), and gives the `--detach` command, which starts the pass apart from the shell (`engine.tools.cycle_control`).

A pass, a dry run included, refuses as it takes the pass lock while var/kern/unfinished.json records a kern answer the review server was killed while writing (`unfinished_kern_refusal`), since some of the rune files may hold it and others not.

run_build's exit status is its own gate's result, but this driver evaluates the two summary JSONs it writes, so a build that died before its evaluator is reported by what it left behind. The gates are defect_errors and the Manual-pin gate (including its scope, so a gate that replayed nothing cannot pass).

The pass reads the write meter (`engine.tools.write_meter`) as it starts, once `_preflight` has settled the review server, at each child's spawn and reap, and after every step has joined, with the review server's pid named when the server is this checkout's (`review_server_pid`). `cycle_timings.CycleTimings` puts each child's window on its step line and the pass's total, its basis and its write class on the run line; the summary table shows each window and the summary one line for the pass, with a warning when the pass wrote more than its class's ceiling (`cycle_timings.PASS_WRITE_CEILING_BYTES`). A reading never fails the pass. The driver also names a counts file for the pass in the environment (`cycle_timings.OUTPUT_COUNTS_ENV`), which every child inherits, so each write through `output_sink`'s helper counts what it wrote or left in place, and the run line's `written` block carries the sum as `outputs`; the file is removed as the pass ends, or by the next pass when the driver was killed outright (`sweep_run_dirs`).

This process, not its children, records each check's result in the timings journal. Every evaluated check (run_build, conform, engine-contracts, make-test, js) appends one kind:"check" line tagged with this run, carrying the evaluator's outcome, not the process's exit code; `make cycle-timings ARGS='--by-outcome'` reads them. run_build's CLI and make_test_gate record their own line when run by hand, so this driver sets its run id in the environment as AMS_CYCLE_RUN (cycle_timings.CYCLE_RUN_ENV), and those children record nothing when they inherit it. run_build's CLI prints the result on a `[check]` line instead (`console.CHECK`), which this driver files when the summaries a run_build or gate:conform child left do not say why it stopped (`_reported_red`). Each check invocation gets one line.

gate:js depends on no build artifact, so it starts at t=0 in a small thread pool while the build steps run in sequence in the main thread. gate:make-test checks the fonts its session publishes into site/, the Senior among them copied from the build run_build leaves (engine/tools/build_fonts.py), so it is submitted to that pool once the build gate passes, and not run when the gate fails. gate:conform (the exhaustive font-versus-settlement sweep at the per-edit maximum length, `run_build --conform-only`) starts after the build gate passes too, beside make-test under the default overlap policy, and behind it under the queue policy and on a pass with no build lane (`gates_queue`). Its deeper form, `make conform-deep`, never runs in the cycle; the summary has one line saying whether the emitted lookup has a shape the last deep run did not shape. gate:engine-contracts runs every test under engine/, and none of them reads a live build artifact (engine/conftest.py's audit hook enforces this). A hand run uses every core. Under a cycle the suite is submitted with the conform lane, right after the build gate passes, and runs at `contracts_pool_width`, set on that one child as PYTEST_XDIST_AUTO_NUM_WORKERS: the cores less the corpus build's one process, and, under the overlap policy on a pass that runs gate:make-test beside the build lane, less that gate's pool. It starts beside the corpus build. The conformance sweep's core cap (`_conform_core_cap`) makes the same subtraction, floored at the acceptance-configuration count, and neither width subtracts the other, so under the overlap policy the sweep and the suite share the cores those processes leave while both run. The suite reads nothing the build lane writes, so it waits for no build output. A suite that is not queued starts at t=0 on a pass where every upstream stage skips. On macOS the suite runs with `TMPDIR` on a 4 GiB RAM disk that the pass attaches for it, so that its scratch does not reach the SSD (`_gate_contracts_task`, engine/tools/blood_scratch.py).

While a gated pass's build lane runs (run_build, then the corpus build, then the land), the cycle splits the usable cores between that lane and the gate lane (`cores.split_cores`, which gives the build lane the odd core), and gate:make-test's pool takes the gate lane's share (`make_test_pool_width`). gate:make-test starts once the build gate has passed, so the build lane beside it holds the corpus build, one Python process and the one sweep binary process it runs, which diffs the tables, scans the candidates and writes the corpus, and then the land, and gate:conform's sweep and gate:engine-contracts' pool take the cores the build's one booked core and gate:make-test's pool leave (`_contracts_pool_terms`), beside which the build scans at one thread (`corpus_scan_threads`). A pass that runs neither run_build nor the corpus build gives gate:make-test's pool every core, and when it runs that gate it runs the heavy gates one at a time under either policy (`gates_queue`).

`--pool-policy` sets how the heavy gate pools share the machine. Under the default overlap policy, gate:conform and gate:engine-contracts start as soon as the build gate passes and run beside gate:make-test's pool, each other, and the build lane. Under the queue policy the gates run make-test, then conform, then engine-contracts, so only one heavy gate pool runs at a time, and the build steps run beside whichever one it is. A pass that runs gate:make-test and neither run_build nor the corpus build queues them so under either policy (`gates_queue`). Each pool's width comes from its own function: the conformance sweep (`conform_job_budget`) runs its units (each settlement configuration once per final symbol, and the ss10 overlay, each cosmetic configuration and each combination of stylistic sets whole) one process each, as many at once as the cores the corpus build leaves and never fewer than the acceptance configurations; and the corpus build is one Python process and the sweep binary's process it runs, which the sweep's and the suite's core counts book at one core, the binary's scan running at one thread beside them (`corpus_scan_threads`). Under the overlap policy, on a pass that runs gate:make-test beside the build lane, the conformance sweep's width and the engine suite's also subtract that gate's pool, which holds the gate lane, so the suite and the sweep share the build lane's share less the corpus build's process, the sweep floored at one process per acceptance configuration. When the gates queue, neither subtracts gate:make-test's pool, which has finished by the time they start. Neither of those two widths subtracts the other's pool. `--dry-run` prints every width with its reason.

The overlap policy is the default because of whole-pass timings of `--fresh` passes under both policies on the 18-core 48 GiB machine, which bare `make cycle-timings` on that machine lists step by step. Those passes ran gate:make-test from t=0, beside run_build, and it finished before run_build did, so under either policy the conformance sweep and the engine suite started beside the corpus build and finished before the build lane, and the build lane ended the pass. gate:make-test starts after the build gate, beside the corpus build and the other two heavy gates, so those timings predate the schedule they argue for, and the comparison is due again. The overlap policy's pass is no slower than the queue policy's, so the timings give no reason to switch. Timed by hand there with no corpus build or gate:make-test running, a narrowed conformance sweep and the full-width engine suite also finished sooner side by side than one after the other (issue #468 records the runs). Under the overlap policy the sweep and the suite subtract gate:make-test's pool even so, because the plan cannot tell whether it will be running when they start, which leaves the suite one worker; that time is off the critical path on those passes. The signal to time both policies again is an overlap-policy pass with gate:make-test's pool at the gate lane's share (its run line's `plan.make_test_workers`) that a `gate:` step ends. `make cycle-timings ARGS='--critical-path'` counts the passes each step ends, but its row for a pass shape also counts passes run at other gate:make-test widths, so such a pass shows there as growth in a `gate:` step's count.

The comparison behind the default covers `--fresh` passes on the 18-core machine only; `make cycle-timings` shows which machines and which kinds of pass each policy has run on. On the twelve-core machine the same pools share fewer cores. On a pass that runs the corpus build and skips gate:make-test (which skips when its input closure is unchanged since its last green run, as after only review-side or gate-side code edits, which leave the fonts' inputs and the rest of its closure as they were), the two policies give every pool the same width, and under the overlap policy the sweep and the suite share the gate lane's cores while both run.

gate:conform checks settlement empirically: it shapes the compiled font through HarfBuzz and compares the result, window by window, with a re-settlement of every swept text by the kernel's code inside the sweep binary, with the memo keyed on the raw window so the sweep does not depend on the kernel's enumeration and fold. `make blood-check` is the Blood packages' own gate, to run around a change to one of them. A green pass names it and the other gates the cycle never runs when the working tree changes a path that calls for them (`engine.tools.owed_gates`), as the plan records them before the pass (`Plan.owed`). The spec-ingest parity check is a contracts test (engine/test_kernel_io.py) and runs in gate:engine-contracts on every cycle.

gate:make-test is skipped when its input closure is unchanged since its last green run. The closure is every tracked or untracked-unignored file that `make_test_key.make_test_exempt` does not exempt; that function's docstring argues each exemption from what the gate runs (pyright over tools/ test/ conftest.py, and pytest test/ site/, whose session publishes the fonts it checks into site/). The Makefile itself is represented by what `make -n test` prints, and the published fonts by what they are published from (`make_test_key.make_test_font_lines`), so a pass whose run_build writes the Senior decides the skip only after run_build (`Plan.make_test_undecided`). Re-running the gate over an unchanged closure would repeat the whole font suite (`make cycle-timings ARGS='--by-step'` reports what a run costs) and check nothing. The last green fingerprint is in engine/out/make-test-green.json, written by engine.tools.make_test_gate (the `make test` entry point) on every green run, so interactive and cycle greens share one record and `make test` skips on the same test. cycle_summary.json also records the fingerprint the cycle ran or skipped against, for display only. The skip reads only the shared green record, so a green that make_test_gate deleted after a red run cannot come back from an older summary. The fingerprint covers file content only, so a system toolchain change does not move it (pyright and pytest are pinned in uv.lock, which is in the closure). --force-make-test and --fresh spawn `make test FORCE=1` (`make_test_gate_argv`), because the wrapper decides its own skip with the predicate the plan uses (`make_test_key.make_test_skippable`), and a plain `make test` would skip on the closure the flag forced. The plan reserves the gate's cores and memory beside the corpus build only when that predicate says the gate runs.

Every other heavy stage skips on the same principle: a content fingerprint over the stage's input closure, and a green record written only after that content passed. The keys and the reads of their records are outside this driver, so run_build, its gates and the gate wrappers compute them without importing it: run_build's, gate:conform's and the deep sweep's in `engine.tools.skip_keys`, gate:make-test's in `engine.tools.make_test_key`, and the engine suite's in `engine.tools.contracts_closure`.

- run_build skips on engine/out/build-green.json (the Stage A fingerprint components plus each rune's kern line, the contact allow-list and uv.lock's dependency pins) while the Stage A record beside its artifacts matches the sources on disk (`skip_keys.stage_a_current`), and re-evaluates its gate from the summary JSONs on disk.
- gate:conform skips on conform-green.json, keyed on what the conformance sweep tests for, not on run_build's closure: the emitted lookup's behavior classes, the font-compilation Python, the glyph-name map, the sweep's own Python, the uharfbuzz version, the Blood code that makes the font and sweeps it (what `skip_keys.SWEEP_BLOOD_ENTRIES` reach, with the kernel's packages), and the sweep's maximum length (`skip_keys.conform_skip_fingerprint`). A rune edit that creates no new rule shape leaves that key unchanged, because the kernel's string replay inside run_build has already checked the new tables against the engine over every string.
- The engine suite skips on engine-contracts-green.json, keyed by `contracts_closure.contracts_closure` over its closure: the repo files under engine/ and glyph_data/, the harness files in ENGINE_GATE_HARNESS_PATHS, conftest.py, pyproject.toml and uv.lock by its dependency pins. The closure contains no build artifact, so the suite can skip whether or not run_build rebuilt: a rebuild writes only under engine/out, which the closure does not include. The record also stores each test's input closure, so a pass whose inputs changed runs only the tests the diff reaches and those it cannot rule out, and a skip also requires the extra paths the recorded closures name to keep their bytes (`contracts_closure.prepare_run`); engine.tools.contracts_closure owns that selection and the run lifecycle. engine.tools.engine_gate (`make test-engine`) writes the same record, so interactive and cycle greens share it.
- corpus-build skips when the served corpus is a table-diff corpus whose recorded inputs fingerprint equals the one a build would stamp now and whose after font is engine/out/build/Senior-Regular.otf byte for byte (`corpus_build_skippable`). A rebuild would then reproduce its content byte for byte, but `generated_at` begins with the latest input mtime, floored, so a rebuild after an mtime-only change (a checkout, a touch) could restamp it; skipping keeps the stamp, so the store stays aligned.

The corpus skip applies only on passes where run_build skipped. A kern-only rebuild writes a new Senior-Regular.otf and kern.tsv, which the corpus's after font and kerning units show, so it always rebuilds the corpus.

Conform's skip is decided after run_build finishes, from the key the artifacts it left carry. A mode that leaves the emitted lookup's shapes, the compile code and the shaper at the last green key skips the sweep, whether run_build skipped or rebuilt, and the skip is recorded as proved because a matching green covers this exact content. Computing the key only after run_build has finished also means a rebuild cannot invalidate it during the cycle. The preflight can decide it before the pass only in the mode where run_build skipped, so nothing will change; that is the mode --dry-run can predict. On a rebuild the printed plan shows the conform lane as undecided (`run?`), because only a finished run_build knows what the artifacts are, so a plan that shows the sweep may end in a pass that skips it.

Green records are written only when the key still matches after the work ran, and a red result whose key matches its record deletes the record, run_build's only while the inputs still give that key (`green_record.settle_build_red`). --fresh runs everything regardless.

Between the run_build skip and a full build there is one mode more, the kern-only rebuild. When the diff against the run_build green is confined to runes' kern lines and the font's non-Quikscript data (`skip_keys.font_only_label`: a rune's `kern` block is in the run_build skip key through `fingerprint.kern_lines` and in no other key, and the Latin, Shavian and symbol glyphs, the metadata, the Latin kern rules, the glyph-name map and which glyphs of glyph_data/punctuation.yaml share a bitmap through `fingerprint.font_data_lines`), engine/out/build holds the build that pass stands on (`build_fonts.kern_only_base_present`), and its Stage A record matches the sources on disk (`skip_keys.stage_a_current`), the cycle spawns `run_build --kern-only`. It runs the glyph chain alone over the tables on disk (`run_build.kern_only_run`): the kern stage, the defect gates at the kerned offsets, the GSUB and GPOS emission, the compile and read-back, and the kern inventory, kept unless an edit to the glyph-name map or a Manual page calls for another, with its position check. The string replay, the witness stage, the shipped-order walk and the Manual-pin gate read nothing a kern block or a Latin glyph feeds, so their summaries stand, and the pass records a green over the new inputs, so the next cycle skips run_build (`skip_keys.kern_only_rebuild`). The matching Stage A record is what shows those summaries are a passing run's over these inputs, so without it the cycle rebuilds. The child carries that record forward and publishes its files only once read-back and the inventory's position check pass, so a child that fails before then leaves the prior build, its summaries and the record in place, and the next pass plans a kern-only rebuild again. A kern edit the defect gates reject is published with its red, so whoever is kerning can look at the font, as a full build leaves the font its gates reject.

A full build whose per-file diff against the run_build green is confined to gate-side inputs (the contact allow-list, the ligature-omission ledger and the gate-side code `fingerprint.gate_side_paths` gives, all outside the tables' stamp; `skip_keys.gate_side_label` lists them and argues each) runs no kernel table build: nothing the table-reuse record is keyed on has moved (`run_build.table_reuse_lines`), so the build re-stamps the tables on disk and runs its checks and gates over them and over the font it compiles again. When one of its gates goes red, the record stands for the fix (`run_build.full_run`).

A green vouches for the files on disk as well as for the inputs. No two runs that write there overlap (engine/pipeline/build_lock.py). A full build and a kern-only pass each mark the green record before they replace a file under engine/out/build (`green_record.mark_artifacts_replaced`), in a cycle's child as in a hand run, and only the next green lifts the mark, but for a full build that goes red over the green's own build-side inputs, whose files are the green build's again (`run_build.full_run`). The record also holds the digests of the two fonts, and fonts with other bytes, whatever wrote them, count as replaced (`green_record.artifacts_replaced`). No pass skips run_build over a record whose files were replaced. After a rejected kern edit is reverted, nothing has moved since the last green build and the font is still the rejected one, so the pass is a kern-only rebuild, which puts the green build's font back.

The review server keeps running through every pass. Two things a cycle writes belong to the running app: the corpus it serves (a rebuild rewrites the shards a tab loads and restamps the manifest the tab's saves are keyed on) and the verdict store it saves into. So no pass writes the corpus in place. A corpus-changing pass builds the table-diff corpus at engine/out/review.next, which it empties first, and the land (`ams-sweep land`, whose command line `landing.land_argv` writes) then swaps the corpus in and, when the stamp moves, carries the store onto it by unit id in one short section under the store's lock: a verdict whose unit the new corpus still has, its content unchanged and so its id, stays, a skip is dropped, and the rest go to var/verdict-orphans/, which no pass refuses over. The store is small and the review server writes it whole on every save, so the land reads every save made before it takes the lock, and a save made while it holds the lock gets a retryable 503. The land runs as a child in its own session that a stop signal does not reach and the driver waits for (`_ChildRegistry`), spawned under the sweep binary's relink lock, the binary rebuilt first when what it is built from moved (`_do_land`). A land killed between its swap and its store write leaves a store on the old stamp, which the next save stamped for the served corpus, or the next pass's land, carries onto the new one. After the land the pass sends `ams:corpus/<generated_at>` through livereload's /forcereload, and the open tabs save, wait while the reader types, and reload onto the new corpus. Only the first run builds in place, since no server can serve a corpus that does not exist yet.

The cycle asks a listening server's /capabilities what it is (`probe_server`). A server from this checkout on the working tree's land-protocol and freshness code (`landing.code_digest`) keeps running; one from this checkout on other code is restarted on the tree's code first (`restart_review_server`) when the pass writes the corpus or the store under it, and keeps running through a pass that writes neither; and one serving another checkout is left alone and sent no reload. A listener that gives no usable /capabilities answer, such as a server stalled on a long request or a process that is not a review server, is never stopped: a pass that writes neither the corpus nor the store runs beside it, and any other pass refuses. --recipe-serves, which `make review-cycle` passes, says the recipe serves the corpus after the pass, so the readiness checklist leaves the server row to it.

An edit confined to engine/review/static/ also has its own mode. The copied app assets are the one corpus input no unit depends on, so the pass copies them over the served copy and restamps that one fingerprint component (`assets-refresh`), each file renamed into place. Every shard and `generated_at` stay as they were, so nothing the tab is keyed on changes. Once the files are in place the pass sends `ams:assets/<static hash>`, and the open tab reloads onto the new assets when the reader is not typing. The server itself reloads no tab on a file change (`engine.review.serve.register_dormant_watch`).

Every pass but a dry run holds the machine's gate lock (`gate_lock`), which `make test` and `make test-engine` take too, so it waits for a gate any checkout on the machine is running, and its own gate:make-test runs under it. Every pass holds the pass lock (`pass_lock`, var/cycle/pass.lock) from before it recovers a superseded corpus and resolves its plan until it ends, so a second pass waits for the first instead of planning against a tree the first is still writing. The land inherits the lock, so a driver killed while its land runs still holds the next pass back until the land has finished. A dry run takes it without waiting, and when another pass holds it the dry run skips the recovery, which could rename a tree that pass is landing. Each pass gets a scratch directory under var/cycle/ named like its build-log run directory and deletes it when it ends; the next pass deletes any that a killed pass left (`sweep_run_dirs`). A dry run gets no scratch directory.

A green finish ends with a retention pass, which deletes the build-log run directories beyond the newest `cycle_paths.BUILD_LOGS_KEEP` (`run_retention`). Failed, interrupted and first-run passes never prune, --keep-history turns retention off, and a retention error prints a warning and never turns a green cycle red.

Run as: uv run python engine/tools/artifact_cycle.py.
"""

from __future__ import annotations

import argparse
import contextlib
import functools
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from engine.pipeline import run_build, run_build_gates  # noqa: E402
from engine.review import accept, landing, review_corpus, shards, snapshot, status, store_lock  # noqa: E402
from engine.tools import (  # noqa: E402
    blood_build,
    blood_scratch,
    build_fonts,
    console,
    cycle_paths,
    make_test_key,
    skip_keys,
    verdict_ready,
    write_meter,
)
from engine.tools import contracts_closure as contracts  # noqa: E402
from engine.tools.cycle_stop import CycleStopped, stop_signals  # noqa: E402
from engine.tools.green_record import (  # noqa: E402
    artifacts_replaced,
    mark_artifacts_replaced,
    read_green_record,
    settle_build_red,
    settle_green,
)
from engine.tools.cycle_timings import (  # noqa: E402
    CYCLE_RUN_ENV,
    OUTPUT_COUNTS_ENV,
    OVERTAKEN_STATUS,
    UNCLASSIFIED,
    CheckResult,
)
from engine.tools.peak_rss import maxrss_to_bytes, reap_usage  # noqa: E402
from engine.tools.review_server import (  # noqa: E402
    REVIEW_PORT,
    capabilities,
    force_reload,
    server_listening,
)

if TYPE_CHECKING:
    from engine.tools.cycle_timings import CycleTimings, PassWrites
REVIEW_OUT = ROOT / "engine" / "out" / "review"
AUTOSAVE = ROOT / "verdicts-autosave.json"
CYCLE_TIMINGS = ROOT / "engine" / "out" / "cycle-timings.ndjson"
JSTEST_DIR = ROOT / "engine" / "review" / "jstests"

POOL_POLICIES = ("queue", "overlap")
POOL_POLICY_DEFAULT = "overlap"
CONFORM_SKIP_NOTE = "no new rule shape, compile code or shaper since its last green sweep; --fresh overrides"
CONFORM_MAYBE_NOTE = "runs unless run_build leaves the emitted lookup's behavior classes, the compile code and the shaper under the key of its last green sweep, in which case it is re-skipped after run_build"
MAKE_TEST_MAYBE_NOTE = "runs after run_build unless the built Senior it checks the pins against comes out, with the rest of its closure, under the key of its last green run, in which case its wrapper skips itself"
UNDECIDED_UNTIL_BUILD = {
    "gate:conform": CONFORM_MAYBE_NOTE,
    "gate:make-test": MAKE_TEST_MAYBE_NOTE,
}
ASSETS_REFRESH_NOTE = "only the review UI assets moved since the corpus was stamped; they are copied over the served copy and the manifest's static component restamped in place — no shard or generated_at moves; --fresh overrides"
SERVER_KEEPS_RUNNING_NOTE = (
    "rewrites no unit shard, moves no manifest stamp, and leaves the verdict store alone"
)
SERVER_STOP_PATTERN = r"engine\.review\.serve"
SERVER_STOP_TIMEOUT = 15.0
SERVER_START_TIMEOUT = 30.0
CAPABILITIES_ATTEMPTS = 3
CAPABILITIES_RETRY_S = 1.0
# The gate thread pool's worker count, sized to the tasks the chain submits, not to the cores. When the heavy gates queue (`gates_queue`: under the queue policy, and on a pass that runs gate:make-test with no build lane) a waiting task holds its worker for the whole wait (conform waits on make-test, and contracts on both), so every gate task needs a worker at the same time, with spare workers on top. With fewer workers a waiting task could sit behind an unrelated task's completion, and a width taken from the cores would cause that on a small machine. `test_the_gate_pool_runs_every_gate_task_at_once` in engine/test_artifact_cycle.py checks that this equals the gate task count plus two.
_GATE_POOL_WORKERS = 6
# How the plan lines name the corpus build where a width subtracts its one core.
CORPUS_BUILD_PROCESS = "the corpus build's process"


# What a run that records a green sets over its suite's environment. pytest adds PYTEST_ADDOPTS to its command line, so a `-k` or `-x` left there from a hand run would leave tests out, and their green would vouch for the whole suite.
WHOLE_SUITE_ENV = {"PYTEST_ADDOPTS": ""}


def contracts_argv() -> list[str]:
    """Return the contracts suite's argv with its selection and sidecar paths beside the green record. `-n auto` uses the cores available to this process or the cycle's explicit worker override; the suite reports its slowest tests in its own log. `--tb=short` keeps each failure's test name, worker and exception in the step log, and `--show-capture=no` keeps out what the test printed, because the step's output goes through line readers (`console.CycleConsole` and `classify_engine_suite_output`) that judge a line by how it starts, so a captured line would pass for their own. `--code-highlight=no` keeps pygments out of the traceback, because under `FORCE_COLOR` its deprecation warnings on Python 3.15 flood the log."""
    argv = [
        "uv",
        "run",
        "pytest",
        "engine/",
        "-n",
        "auto",
        "--dist",
        "worksteal",
        "-q",
        "--tb=short",
        "--show-capture=no",
        "--code-highlight=no",
        "-rfE",
        "--durations=25",
    ]
    record = contracts.contracts_green()
    argv += [
        "--closure-skip",
        str(contracts.selection_path(record)),
        "--closure-record",
        str(contracts.sidecar_path(record)),
    ]
    return argv


def make_test_gate_argv(*, force: bool) -> list[str]:
    """Return gate:make-test's argv: `make test`, with FORCE=1 on a forced pass (--fresh or --force-make-test). The wrapper reads the green record itself and would otherwise skip on the closure the flag forced. FORCE=1 reaches it as --force and also forces the type check inside it, as `make test FORCE=1` does by hand."""
    return ["make", "test", "FORCE=1"] if force else ["make", "test"]


BUILD_ARTIFACT_NAMES = (
    "Senior-Regular.otf",
    "Senior-Bold.otf",
    "Senior.glyph-facts.json",
    "kern-classes.json",
    "kern-inventory.json",
    "behavior_classes.json",
    "inputs_fingerprint.json",
)


def table_head_names() -> list[str]:
    """The windows head and head file of the table a build makes (`table.windows_head_path`, `table.windows_head_file`), which `build_artifacts_present` requires beside `BUILD_ARTIFACT_NAMES`, so a table whose head is missing reads as a missing build."""
    from engine.pipeline import table as table_module

    return [table_module.windows_head_path(Path()).name, table_module.windows_head_file(Path()).name]


def build_artifacts_present(root: Path = ROOT) -> bool:
    """Return whether engine/out/build still holds everything a skipped run_build must leave: the two gate summaries the skip re-evaluates the gate from, the artifacts the corpus build reads, the kern assignment gate:conform checks the font against (`kern-classes.json`), the review app's kern inventory (`kern-inventory.json`, without which a build directory is rebuilt rather than skipped), the behavior classes the sweeps' keys are computed from (`behavior_classes.json`, which a build and a `--kern-only` pass write, and without which gate:conform would run on every pass and record no green), and the table's windows head and head file (`table_head_names`). It is the plain skip's predicate only; a kern-only rebuild is planned on what it reads (`build_fonts.kern_only_base_present`). A build deletes the Stage A record immediately before its first write here and writes it back only once its gates pass, so after one that wrote here and then stopped or failed this is False, the plain skip is refused, and the pass builds."""
    build_out = root / "engine" / "out" / "build"
    names = [
        *(path.name for path in cycle_paths.BUILD_SUMMARY_FILES.values()),
        *BUILD_ARTIFACT_NAMES,
        *table_head_names(),
    ]
    return all((build_out / name).exists() for name in names)


def tables_stamped() -> bool:
    """Return whether the serialized window enumerations under engine/out/build were built from the sources on disk: `run_build.serialized_tables` against `run_build.tables_inputs`, the stamp the sweep and a kern-only pass check. It checks the artifacts themselves, not a record of a past run. The stamp shows which sources those tables came from, not which build wrote the Senior-Regular.otf beside them, so a match is a necessary condition for a kern-only green and not a sufficient one; that green also needs a prior green over the same inputs but kern lines and font data (`skip_keys.kern_only_rebuild`). `_do_run_build` checks it before and after a kern-only child to decide whether that child's green may be recorded, and the plan checks the stamp through `build_fonts.kern_only_base_present`. It takes no root parameter, like `deep_sweep.tables_stamped`, because the stamp is computed over the live repo, and a caller naming another tree would compare that tree's tables against this one's sources."""
    return run_build.serialized_tables(run_build.OUT_DIR, run_build.tables_inputs()) is not None


def corpus_build_skippable(
    root: Path = ROOT, corpus: Path | None = None, ignore: tuple[str, ...] = ()
) -> bool:
    """Return whether rebuilding the review corpus would reproduce its content byte for byte, so the build can be skipped and the verdict store keeps its stamp. The cycle builds the table-diff corpus (`engine.review.build`), so True only for a corpus whose manifest's recorded inputs fingerprint equals the one a build would stamp now (`status.table_diff_inputs` over the current snapshot under `root` and the tables' stamp of engine/out/build, which a build copies, `snapshot.tables_stamp`), engine/out/build/Senior-Regular.otf byte for byte the after font the manifest records, as the readiness check's freshness row compares it, and the corpus complete (`corpus_complete`: every shard the manifest names present). A corpus of another mode never is, so the first pass of a tree that serves one builds the table-diff corpus. `generated_at` is the latest of the inputs' mtimes and a digest of what they hold, so a rebuild after mtime-only changes (git checkout, touch) could restamp it with identical content; skipping keeps the stamp, and with it the store's alignment with the corpus.

    The after font is compared whole, `kern` lookup included, because the corpus's kerning units show that lookup and its kern bucket reads engine/out/build/kern.tsv, which a kern edit rewrites with the font; the `font_inputs` component hashes the runes' kern blocks too. So a kern-only rebuild rebuilds the corpus.

    `ignore` names fingerprint components left out of the comparison, for a caller asking a narrower question than byte identity, with the same hard/warn split the readiness check's freshness row uses. The cycle asks two questions in turn. The strict one comes first, since a corpus that reproduces byte for byte needs nothing done. When only an ASSET_COMPONENTS member differs, the cycle copies those assets over the served corpus and restamps that one component (`assets-refresh`) instead of rebuilding units that cannot have changed. A component missing from either side still fails the comparison: only a component present in both the recorded and the expected set can be ignored.
    """
    from engine.pipeline import fingerprint

    if corpus is None:
        corpus = REVIEW_OUT
    try:
        manifest = json.loads((corpus / "manifest.json").read_text())
    except OSError, ValueError:
        return False
    if not isinstance(manifest, dict):
        return False
    recorded = manifest.get("inputs_fingerprint")
    if not isinstance(recorded, dict):
        return False
    build_out = root / "engine" / "out" / "build"
    try:
        expected = status.table_diff_inputs(root, build_out=build_out)
    except snapshot.SnapshotError:
        return False
    ignored = set(ignore) & set(recorded) & set(expected)
    if {key: value for key, value in recorded.items() if key not in ignored} != {
        key: value for key, value in expected.items() if key not in ignored
    }:
        return False
    try:
        after_sha = manifest["fonts"]["after"]["sha256"]
    except KeyError, TypeError:
        return False
    if not isinstance(after_sha, str):
        return False
    try:
        if fingerprint.file_sha256(build_out / "Senior-Regular.otf") != after_sha:
            return False
    except OSError:
        return False
    return corpus_complete(corpus)


def next_corpus_dir(live: Path | None = None) -> Path:
    """Return where a pass builds its corpus beside the served one: `review.next` beside engine/out/review. The land swaps it in, so it is on the served corpus's filesystem."""
    live_dir = live if live is not None else REVIEW_OUT
    return live_dir.with_name(f"{live_dir.name}.next")


def corpus_complete(corpus: Path) -> bool:
    """Return whether the corpus at `corpus` is one a build finished: its manifest parses and lists its classes, and every shard it names is on disk. The build writes the manifest last (`shards.missing_shards`, the one check of a finished corpus, which the readiness check's freshness row makes too, in the sweep binary; with the comparison with today's inputs, these are the checks `corpus_build_skippable` makes)."""
    try:
        manifest = json.loads((corpus / "manifest.json").read_text())
    except OSError, ValueError:
        return False
    if not isinstance(manifest, dict) or not isinstance(manifest.get("classes"), list):
        return False
    try:
        return not shards.missing_shards(corpus, manifest)
    except TypeError, AttributeError:
        return False


def clear_next_corpus(live: Path | None = None, *, delete: bool = True) -> str | None:
    """Delete a `review.next` that an earlier pass built and did not land, whole or partial, and the `.discard` trees a land's delete did not finish (`landing.discard_paths`). `delete=False` is the dry run's form, which deletes nothing. Returns the line to print, or None when there is no `review.next`."""
    if delete:
        for discard in landing.discard_paths(live if live is not None else REVIEW_OUT):
            shutil.rmtree(discard, ignore_errors=True)
    target = next_corpus_dir(live)
    if not target.exists():
        return None
    if not delete:
        return f"Left {target}, a corpus an earlier pass did not land, for the next real pass to delete."
    shutil.rmtree(target, ignore_errors=True)
    return f"Deleted {target}, a corpus an earlier pass did not land."


def recover_superseded_corpus(live: Path | None = None, *, delete: bool = True) -> str | None:
    """Handle whatever a land's three-rename fallback left under the `.superseded` name (`exchange_by_renames` in `engine/sweep-blood/land.blood`), before a pass checks whether it has a corpus. Beside a live tree it is an old corpus whose move did not finish, and it is deleted. Alone, it is the live corpus that a land which died between the renames had moved aside, and one rename puts it back, so the next pass reads the corpus it had instead of starting as a first run. It runs at the start of every pass, after the land recovery, because the green-finish retention never runs on the failed or first-run passes that leave the tree behind. `delete=False` is the dry run's form: the delete cannot be undone and no plan question reads the tree it removes, so the tree stays for the next real pass, while the put-back still runs, because every plan question reads the live corpus and a dry run's plan must be the one a real pass follows. Returns the line to print, or None when there was nothing to do."""
    live_dir = live if live is not None else REVIEW_OUT
    superseded = live_dir.with_name(f"{live_dir.name}.superseded")
    if not superseded.exists():
        return None
    if live_dir.exists():
        if not delete:
            return f"Left {superseded}, the corpus a land replaced, for the next real pass to delete."
        shutil.rmtree(superseded, ignore_errors=True)
        return f"Deleted {superseded}, the corpus a land replaced."
    os.replace(superseded, live_dir)
    return f"Put {superseded} back as the live corpus; the land it stepped aside for did not finish."


def conform_gate_argv(jobs: int, max_length: int = skip_keys.CONFORM_MAX_LENGTH_DEFAULT) -> list[str]:
    argv = ["uv", "run", "python", "-m", "engine.pipeline.run_build", "--conform-only", "--jobs", str(jobs)]
    if max_length != skip_keys.CONFORM_MAX_LENGTH_DEFAULT:
        argv += ["--conform-max-length", str(max_length)]
    return argv


STEP_DESCRIPTIONS = {
    "build": "Builds the tables for every settlement configuration in the kernel (the ss10 overlay settles nothing and gets none), mints the glyphs, emits GSUB and GPOS, compiles the font, and reads it back. Then runs the defect gates and the Manual-pin gate over what it built.",
    "build:kern-only": "Recompiles the font over the tables already on disk after a kern edit or an edit to the font's non-Quikscript data: the kern stage, the defect gates, the GSUB and GPOS emission, the compile, read-back, and the kern inventory where the glyph-name map moved. Taken when only runes' kern blocks or the font data moved since the last green build, which no table or settlement reads.",
    "corpus-build": "Builds the table-diff corpus: the accepted snapshot of the build (engine/review-snapshot.json names it, var/keep/review-snapshot/ holds it) against engine/out/build, each unit one visible change, into engine/out/review.next beside the served corpus (in place only on a first run).",
    "assets-refresh": "Overwrites each served copy of the review app's JS, CSS, and HTML whose bytes changed, leaving the others in place, and restamps only the manifest's static component. No shard moves, so the open tab's store stays aligned.",
    "land": "Moves the new corpus into place and carries the verdict store onto it by unit id, under the verdict store's lock, in one child that a stop signal does not interrupt: a verdict whose unit the new corpus still has stays, a skip is dropped, the rest go to var/verdict-orphans/, and the corpus is swapped in with one rename. The open tabs then move onto it.",
    "gates": "The four post-build gates, skipped together under --skip-gates.",
    "gate:js": "Runs the review app's node test suite over its JavaScript. Fast, and independent of every build artifact.",
    "gate:conform": "Shapes the compiled font with HarfBuzz over the swept texts, up to the pass's maximum length (`skip_keys.CONFORM_MAX_LENGTH_DEFAULT` unless `--conform-max-length` sets it), and checks it against a fresh re-settlement window by window, the split-buffer check included; the ss10 overlay runs its own short-text case (`conform.OVERLAY_MAX_LENGTH`) against the bare rendering. The check that HarfBuzz does what the tables say over every rule shape the lookup emits; that the tables are complete over the same texts is run_build's string replay, on every build.",
    "gate:engine-contracts": "Runs the engine suite: every test whose subject is the code, over checked-in fixtures and the hermetic mini bundle, with pyright beside it when gate:make-test skips or may skip. Reads no live build artifact.",
    "gate:make-test": "Runs `make lint`, the main font suite and pyright over the whole tree, the same make test you run by hand, once the build gate has passed: its session publishes the six fonts into site/, the Senior that build leaves among them, and checks them. Skips when its input closure, the fonts' inputs among it, is unchanged since its last green run.",
    "retention": f"Prunes the build logs a green cycle leaves behind beyond the last {cycle_paths.BUILD_LOGS_KEEP}.",
}


def step_description(name: str) -> str:
    """Return a step's banner description from `STEP_DESCRIPTIONS`, printed on every run. The descriptions are kept beside the step definitions, not in a document, because a reader wants to know what a step checks while watching it run. Two keys are variants, not steps: `build:kern-only` is the kern-only rebuild, which spawns under that name and reports under the build's row, and `gates` is the placeholder --skip-gates leaves in place of the four gates. `_run_step` calls this instead of reading the plan because it receives a name, not a plan."""
    return STEP_DESCRIPTIONS.get(name, "")


@dataclass
class Step:
    """One row of the plan. `skipped` is set explicitly instead of derived from `argv`, because `argv is None` also describes the retention step, which does real work in this process, and the `gates` placeholder, which stands for four steps. The run/skip column and the counts line use `skipped`, so a step that runs without spawning anything still shows as running."""

    name: str
    argv: list[str] | None
    note: str = ""
    lane: str = ""
    describe: str = ""
    skipped: bool = False


@dataclass
class Plan:
    """The resolved pass. `next_corpus` is the tree the corpus build writes and the land swaps in for the served one, `review.next`, or None when the corpus does not move or, on a first run, is built in place. `land` says whether the pass lands a corpus, carrying the verdict store onto it (`landing.land_argv`), with its scratch files under `scratch_dir`, and `broadcast` whether it tells the listening review server's tabs what moved, which it does not for a server serving another checkout. `snapshot_install` is the accepted snapshot's install that waits for run_build (`install_accepted_snapshot`), None on a pass without one."""

    short_id: str
    first_run: bool
    skip_gates: bool
    skip_conform: bool = False
    skip_make_test: bool = False
    make_test_note: str = ""
    make_test_fingerprint: str | None = None
    skip_run_build: bool = False
    rerun_kern_only: bool = False
    run_build_note: str = ""
    run_build_fingerprint: str | None = None
    fresh: bool = False
    skip_corpus: bool = False
    refresh_assets: bool = False
    corpus_note: str = ""
    skip_contracts: bool = False
    contracts_note: str = ""
    contracts_run: contracts.ContractsRun | None = None
    conform_note: str = ""
    conform_proven: bool = False
    record_greens: bool = False
    pool_policy: str = POOL_POLICY_DEFAULT
    kernel_threads: int = 1
    kernel_reason: str = ""
    replay_threads: int = 1
    replay_reason: str = ""
    make_test_workers: int = 1
    make_test_reason: str = ""
    contracts_workers: int = 1
    contracts_reason: str = ""
    conform_jobs: int = 1
    conform_reason: str = ""
    corpus_scan_threads: int = 0
    corpus_scan_reason: str = ""
    conform_max_length: int = skip_keys.CONFORM_MAX_LENGTH_DEFAULT
    next_corpus: Path | None = None
    land: bool = False
    broadcast: bool = True
    retention: bool = False
    recipe_serves: bool = False
    stamp: str = ""
    log_dir: Path | None = None
    scratch_dir: Path | None = None
    steps: list[Step] = field(default_factory=list)
    owed: list[str] = field(default_factory=list)
    snapshot_install: DeferredInstall | None = None

    @property
    def gates_queue(self) -> bool:
        """Return whether this pass runs its heavy gate pools one at a time (`gates_queue`), which a pass running gate:make-test and neither run_build nor the corpus build does under either policy."""
        return gates_queue(
            self.pool_policy,
            make_test_runs=not (self.skip_gates or self.skip_make_test),
            build_lane_runs=not (self.skip_run_build and self.skip_corpus),
        )

    def step(self, name: str) -> Step | None:
        for step in self.steps:
            if step.name == name:
                return step
        return None

    def describe(self, name: str) -> str:
        """Return the named step's banner text, for the steps that run in this process and never reach `_run_step` (retention)."""
        step = self.step(name)
        return "" if step is None else step.describe

    def note_for(self, name: str) -> str:
        step = self.step(name)
        return "" if step is None else step.note

    def runs(self, name: str) -> bool:
        """Return whether the named step has a command line; a step the plan skipped has only a note."""
        return any(step.name == name and step.argv is not None for step in self.steps)

    def conform_undecided(self) -> bool:
        """Return whether gate:conform is decided only after run_build, the pass `plan_rows` shows as `run?`."""
        return not (self.skip_gates or self.skip_conform or self.skip_run_build or self.fresh)

    def make_test_undecided(self) -> bool:
        """Return whether gate:make-test is decided only after run_build, by its wrapper: a pass whose run_build rewrites the built Senior (a full or kern-only build), which `plan_rows` shows as `run?`. A forced pass runs the gate whatever run_build leaves."""
        step = self.step("gate:make-test")
        forced = step is not None and step.argv == make_test_gate_argv(force=True)
        return not (self.skip_gates or self.skip_make_test or self.skip_run_build or forced)

    def contracts_type_check(self) -> bool:
        """Return whether gate:engine-contracts asks for the type check beside its suite (`engine.tools.pyright_gate`): on a pass that skips gate:make-test, which runs it otherwise, or that leaves the skip to that gate's wrapper. An edit under engine/ alone moves the engine suite's key and pyright's but not gate:make-test's. The check still skips on its own green record, and a run that begins it while the other gate's check runs waits for that check and skips on its green (`pyright_gate.begin`), so the second gate type-checks the tree only when the first gate's check did not record a green over the same closure, or when the lock file could not be opened or locked."""
        return self.skip_make_test or self.make_test_undecided()

    def argv(self, name: str) -> list[str]:
        """Return the named step's command line, raising ValueError for a step the plan skipped. `build_plan` is the only writer of step argvs, so the executor runs the command line the plan printed."""
        for step in self.steps:
            if step.name == name:
                if step.argv is None:
                    raise ValueError(f"plan step {name!r} runs nothing: {step.note}")
                return step.argv
        raise KeyError(name)


def jstest_argv() -> list[str]:
    """Return the JS suite's argv. Some node releases, 22 among them, reject the bare-directory form with 'Cannot find module', so the files are listed by the `*.test.js` glob, which is expanded here in Python because no shell runs the command."""
    files = sorted(str(path.relative_to(ROOT)) for path in JSTEST_DIR.glob("*.test.js"))
    return ["node", "--test", *files]


def make_test_pool_width(*, build_lane_runs: bool = True, ncores: int | None = None) -> int:
    """Return the width of gate:make-test's pytest pool under a cycle. The cycle passes this number to the child. Without it the pool would be `-n auto`, which the root conftest.py resolves to every core, while the builds beside it are sized to leave room for it. On a pass whose build lane runs (run_build or the corpus build), the width is the gate lane's share of `cores.usable_cores()`, the count the root hook uses, as `cores.split_cores` divides it, and the build lane's share is left to the corpus build's one process and, beside it, to gate:conform's sweep and gate:engine-contracts' pool (`_contracts_pool_terms`). On a pass that runs neither, the pool takes every core, and the heavy gates run one at a time under either policy (`gates_queue`), so the engine suite and the conformance sweep start after it and subtract nothing for it. PYTEST_XDIST_AUTO_NUM_WORKERS overrides both, because the child inherits this environment and will run at that width. It is parsed as the root hook parses it, so an unparseable value raises here, while the plan resolves, instead of inside the gate after the rest of the cycle has run."""
    from engine.tools.cores import split_cores, usable_cores

    stated = os.environ.get("PYTEST_XDIST_AUTO_NUM_WORKERS")
    if stated:
        return max(1, int(stated))
    cores = ncores or usable_cores()
    return split_cores(cores)[1] if build_lane_runs else cores


def make_test_pool_derivation(*, build_lane_runs: bool = True, ncores: int | None = None) -> str:
    """Return `make_test_pool_width`'s width as a clause for the plan's t0 lane line, which names which share of the cores the pool holds. A width set through PYTEST_XDIST_AUTO_NUM_WORKERS is reported as set."""
    from engine.tools.cores import split_cores, usable_cores

    stated = os.environ.get("PYTEST_XDIST_AUTO_NUM_WORKERS")
    if stated:
        return f"PYTEST_XDIST_AUTO_NUM_WORKERS states {stated.strip()}"
    cores = ncores or usable_cores()
    if build_lane_runs:
        return f"the gate lane's {split_cores(cores)[1]} of {cores} cores (cores.split_cores), beside the build lane"
    return f"all {cores} cores, since neither run_build nor the corpus build runs this pass"


def gates_queue(pool_policy: str, *, make_test_runs: bool = True, build_lane_runs: bool = True) -> bool:
    """Return whether the heavy gate pools run one at a time on this pass, gate:make-test, then gate:conform, then gate:engine-contracts, so that no gate's width subtracts another gate's pool. The queue policy always runs them so. The overlap policy does too on a pass that runs gate:make-test and neither run_build nor the corpus build, such as a version bump's. There gate:make-test's pool holds every core (`make_test_pool_width`) and the gates end the pass, so the suite or the sweep beside that pool would either book its cores twice or fall to its floor on the pass's critical path. That reason does not hold on a pass with no build lane that skips gate:make-test, so there the overlap policy runs the sweep and the suite side by side, as it does elsewhere: neither width subtracts the other, and the module docstring gives the measurements behind that default."""
    return pool_policy == "queue" or (make_test_runs and not build_lane_runs)


def kernel_threads_budget(*, ncores: int | None = None) -> int:
    """Return the table build's width for this cycle, the `--kernel-threads` the plan passes run_build: `kernel_exec.kernel_threads_default`, which `AMS_KERNEL_THREADS` states, capped at the usable cores, the bound the build's request applies (`table_build_exec.table_build_threads`), so the plan line, the argv and `cycle_summary.json`'s `plan.kernel_threads` show the width the build takes. `ncores` is a keyword so a test can compute the width for an invented machine."""
    from engine.pipeline.kernel_exec import kernel_threads_default
    from engine.tools.cores import usable_cores

    return max(1, min(kernel_threads_default(), ncores or usable_cores()))


def replay_threads_budget(*, ncores: int | None = None) -> int:
    """Return the string replay's width for this cycle, the `--replay-threads` the plan passes run_build: `kernel_exec.replay_threads_default`, which `AMS_REPLAY_THREADS` states, capped at the usable cores, as the build's request is (`run_build_exec.replay_threads`)."""
    from engine.pipeline.kernel_exec import replay_threads_default
    from engine.tools.cores import usable_cores

    return max(1, min(replay_threads_default(), ncores or usable_cores()))


def _contracts_pool_terms(
    *,
    skip_gates: bool,
    skip_make_test: bool,
    skip_corpus: bool,
    pool_policy: str,
    build_lane_runs: bool = True,
    ncores: int | None,
) -> tuple[int, int, int]:
    """Return the three terms `contracts_pool_width` and `contracts_pool_derivation` share, which `_conform_core_cap` also subtracts: the usable cores; the corpus build's core count (one, the core its processes hold and its scan runs on beside these pools, `corpus_scan_threads`, or zero when the build does not run); and gate:make-test's pool width on a pass that runs that gate when the heavy gates overlap, which they do under the overlap policy on a pass whose build lane runs. When they queue (`gates_queue`), the suite and the conformance sweep wait for gate:make-test to finish, so nothing is subtracted for that pool."""
    from engine.tools.cores import usable_cores

    cores = ncores or usable_cores()
    corpus = 0 if skip_corpus else 1
    make_test = (
        0
        if skip_gates or skip_make_test or gates_queue(pool_policy, build_lane_runs=build_lane_runs)
        else make_test_pool_width(ncores=ncores)
    )
    return cores, corpus, make_test


def contracts_pool_width(
    *,
    skip_gates: bool,
    skip_make_test: bool = False,
    skip_corpus: bool = False,
    pool_policy: str = POOL_POLICY_DEFAULT,
    build_lane_runs: bool = True,
    ncores: int | None = None,
) -> int:
    """Return the width of gate:engine-contracts' pytest pool under a cycle, which the cycle sets on that child as PYTEST_XDIST_AUTO_NUM_WORKERS. The suite runs beside the corpus build, so the width is the usable cores, less the build's one process, less gate:make-test's pool on a pass that runs that gate while the heavy gates overlap, as they do under the overlap policy while the build lane runs (`_contracts_pool_terms`, `gates_queue`), floored at one. A pass whose corpus build does not run (skipped, promoted, or assets-refreshed) subtracts nothing for the build, so the suite gets every core unless gate:make-test's pool is subtracted.

    Each subtraction leaves its cores to the pool that holds them, and the conformance sweep's cap (`_conform_core_cap`) makes the same two subtractions for the same reasons. Under the overlap policy, while the build lane runs, gate:make-test's pool is subtracted: the plan cannot tell whether that pool will still be running when the suite and the sweep start, and while it runs it holds the gate lane's share (`cores.split_cores`), so the subtraction keeps a core from being booked twice. Neither width subtracts the other pool, so under that policy the sweep and the suite share the cores the two subtractions leave while both run. The suite's controller is not subtracted: it idles while its workers run, and subtracting it would cost the suite a worker on every pass, so the suite runs one process more than its width.

    Beside the corpus build under the overlap policy, on a pass that runs gate:make-test, the arithmetic leaves the suite the build lane's share less the build's process. Under the queue policy, and on a pass that skips gate:make-test, the suite takes every core less the build's process.

    A pass that runs gate:make-test and neither run_build nor the corpus build, such as a version bump's, queues the heavy gates under either policy (`gates_queue`, which is why this function takes `build_lane_runs`), so the suite starts once gate:make-test has finished and takes every core. Under the overlap policy the suite would start beside that gate's pool at t=0, and that pool holds every core there (`make_test_pool_width`), so the subtraction would floor the suite at one worker. A version bump edits pyproject.toml and uv.lock, which are global labels (`contracts_closure.GLOBAL_LABELS`), so it reruns the suite's whole lane. On the 18-core machine a version-bump pass with the suite beside gate:make-test at one worker ran the suite well past that gate's end, and the same edit with the gates queued ran it green at every core once that gate had finished; `make cycle-timings` on that machine records both passes.

    PYTEST_XDIST_AUTO_NUM_WORKERS overrides all of this, because the child inherits this environment and will run at that width, as in `make_test_pool_width`. `ncores` is a keyword so a test can compute the width for an invented machine.
    """
    stated = os.environ.get("PYTEST_XDIST_AUTO_NUM_WORKERS")
    if stated:
        return max(1, int(stated))
    cores, corpus, make_test = _contracts_pool_terms(
        skip_gates=skip_gates,
        skip_make_test=skip_make_test,
        skip_corpus=skip_corpus,
        pool_policy=pool_policy,
        build_lane_runs=build_lane_runs,
        ncores=ncores,
    )
    return max(1, cores - corpus - make_test)


def contracts_pool_derivation(
    *,
    skip_gates: bool,
    skip_make_test: bool = False,
    skip_corpus: bool = False,
    pool_policy: str = POOL_POLICY_DEFAULT,
    build_lane_runs: bool = True,
    ncores: int | None = None,
) -> str:
    """Return `contracts_pool_width`'s width as a clause for the plan's lane line. The clause says which cores are left out. A width set through PYTEST_XDIST_AUTO_NUM_WORKERS is reported as set."""
    stated = os.environ.get("PYTEST_XDIST_AUTO_NUM_WORKERS")
    if stated:
        return f"PYTEST_XDIST_AUTO_NUM_WORKERS states {stated.strip()}"
    cores, corpus, make_test = _contracts_pool_terms(
        skip_gates=skip_gates,
        skip_make_test=skip_make_test,
        skip_corpus=skip_corpus,
        pool_policy=pool_policy,
        build_lane_runs=build_lane_runs,
        ncores=ncores,
    )
    width = contracts_pool_width(
        skip_gates=skip_gates,
        skip_make_test=skip_make_test,
        skip_corpus=skip_corpus,
        pool_policy=pool_policy,
        build_lane_runs=build_lane_runs,
        ncores=ncores,
    )
    if corpus == 0:
        machine = "the machine" if make_test else "the whole machine"
        clause = f"{width} of {cores} cores, {machine} (no corpus build to share it with)"
    else:
        clause = f"{width} of {cores} cores, less {CORPUS_BUILD_PROCESS}"
    if make_test:
        clause += f", less gate:make-test's {make_test} (overlap policy)"
    return clause if cores - corpus - make_test >= 1 else clause + ", floored at one"


def contracts_submission_note(*, skip_corpus: bool) -> str:
    """Return where in the build lane the engine suite is submitted, for the plan's step note and lane line: beside the corpus build when one runs, and otherwise at the same point, once the build gate has passed. The second wording keeps a pass whose corpus-build row reads SKIPPED from claiming the suite runs beside it."""
    if skip_corpus:
        return "submitted once the build gate passes (no corpus build this pass)"
    return "submitted beside the corpus build"


def _conform_core_cap(
    *,
    skip_gates: bool,
    skip_make_test: bool,
    skip_corpus: bool,
    pool_policy: str,
    build_lane_runs: bool = True,
    ncores: int | None,
) -> tuple[int, str]:
    """Return the conformance sweep's width and a clause saying what set it. The width is the usable cores less the corpus build's one process when the pass runs the build, and less gate:make-test's pool on a pass that runs that gate while the heavy gates overlap (`_contracts_pool_terms`, `gates_queue`). These are the two subtractions the engine suite's width makes, and each leaves its cores to the pool that holds them: the corpus build keeps its core, and gate:make-test's pool, which may still hold the gate lane when the sweep starts, keeps its own width. The engine suite's pool is not subtracted, and the suite's width does not subtract the sweep, because each is off the critical path on the `--fresh` passes behind the default (the module docstring); under that policy the two share the cores left while both run. `contracts_pool_width` gives these reasons in full for both widths. The width is floored at the acceptance-configuration count, or at the cores where there are fewer, which is the width one process per configuration gives, so a cycle never runs the sweep narrower than that; where the floor binds beside gate:make-test's pool, the sweep and that pool oversubscribe the cores while they overlap. A hand run (`skip_gates=True, skip_corpus=True`) subtracts nothing and gets every core."""
    from engine.pipeline.conform import ACCEPTANCE_CONFIGS

    cores, corpus, make_test = _contracts_pool_terms(
        skip_gates=skip_gates,
        skip_make_test=skip_make_test,
        skip_corpus=skip_corpus,
        pool_policy=pool_policy,
        build_lane_runs=build_lane_runs,
        ncores=ncores,
    )
    if not corpus and not make_test:
        return cores, f"the {cores} usable cores"
    left = cores - corpus - make_test
    parts = []
    if corpus:
        parts.append(f"less {CORPUS_BUILD_PROCESS}")
    if make_test:
        parts.append(f"less gate:make-test's {make_test} (overlap policy)")
    lane = f"{cores} cores " + ", ".join(parts)
    floor = min(cores, len(ACCEPTANCE_CONFIGS))
    if left >= floor:
        return left, lane
    bound = "acceptance configurations" if floor == len(ACCEPTANCE_CONFIGS) else "usable cores"
    return (
        floor,
        f"the {floor} {bound}, its floor, since {lane} leave {left if left > 0 else 'none'}",
    )


def conform_job_budget(
    *,
    skip_gates: bool = False,
    skip_make_test: bool = False,
    skip_corpus: bool = False,
    pool_policy: str = POOL_POLICY_DEFAULT,
    build_lane_runs: bool = True,
    ncores: int | None = None,
) -> int:
    """Return the `--jobs` the cycle passes gate:conform: how many conformance-sweep units run at once, one `ams-sweep` process each (`run_build_gates.run_font_conformance`, whose driver cuts them: `sweep_units` in engine/sweep-blood/sweep_request.blood). `_conform_core_cap` gives the count, and `run_build_gates.run_font_conformance` caps it at the unit count at run time. The idle case (`skip_gates=True, skip_corpus=True`) gives every usable core, which a hand `run_build --conform-only` takes (`run_build_gates.main`). `ncores` is a keyword so a test can compute the width for an invented machine."""
    return _conform_core_cap(
        skip_gates=skip_gates,
        skip_make_test=skip_make_test,
        skip_corpus=skip_corpus,
        pool_policy=pool_policy,
        build_lane_runs=build_lane_runs,
        ncores=ncores,
    )[0]


def conform_job_derivation(
    *,
    skip_gates: bool = False,
    skip_make_test: bool = False,
    skip_corpus: bool = False,
    pool_policy: str = POOL_POLICY_DEFAULT,
    build_lane_runs: bool = True,
    ncores: int | None = None,
) -> str:
    """Return what set `conform_job_budget`'s width as a clause for the plan's Lane conform line."""
    return _conform_core_cap(
        skip_gates=skip_gates,
        skip_make_test=skip_make_test,
        skip_corpus=skip_corpus,
        pool_policy=pool_policy,
        build_lane_runs=build_lane_runs,
        ncores=ncores,
    )[1]


def _corpus_scan_terms(
    *,
    skip_gates: bool,
    skip_make_test: bool,
    skip_conform: bool,
    skip_contracts: bool,
    skip_corpus: bool,
    build_lane_runs: bool = True,
    ncores: int | None,
) -> tuple[int, int, bool, int]:
    """Return the terms `corpus_scan_threads` and `corpus_scan_derivation` share: the usable cores, gate:make-test's pool width on a pass that runs that gate (it runs beside the corpus build under either policy, since both start when the build gate passes), whether gate:conform's sweep or gate:engine-contracts' pool runs on the pass, and the cores the scan may take, which is one while either of those runs, since each takes the cores the corpus build's one process and gate:make-test's pool leave (`_contracts_pool_terms`), and otherwise the cores gate:make-test's pool leaves, at least one."""
    from engine.tools.cores import usable_cores

    cores = ncores or usable_cores()
    make_test = (
        0
        if skip_gates or skip_make_test
        else make_test_pool_width(build_lane_runs=build_lane_runs, ncores=ncores)
    )
    pools = not skip_gates and not (skip_conform and skip_contracts)
    return cores, make_test, pools, 1 if pools else max(1, cores - make_test)


def corpus_scan_threads(
    *,
    skip_gates: bool,
    skip_make_test: bool = False,
    skip_conform: bool = False,
    skip_contracts: bool = False,
    skip_corpus: bool = False,
    build_lane_runs: bool = True,
    ncores: int | None = None,
) -> int:
    """Return the width of the corpus build's candidate scan, the `--scan-threads` the plan passes `engine.review.build`, or 0 on a pass that does not run the build. The plan books the corpus build in the build lane as one process: while gate:conform's sweep or gate:engine-contracts' pool runs on the pass, each takes every core that process and gate:make-test's pool leave (`_contracts_pool_terms`, `_conform_core_cap`), so the scan runs on that one core. On a pass that runs neither, nothing else is booked in the build lane, and the scan takes the cores gate:make-test's pool leaves, the build lane's share (`cores.split_cores`) beside that pool and every core without it. `AMS_REVIEW_SCAN_THREADS` states the width instead, as it does for a bare build (`review_corpus.scan_threads`), floored at one; a value that is not a count raises here, while the plan resolves. `ncores` is a keyword so a test can compute the width for an invented machine."""
    if skip_corpus:
        return 0
    stated = os.environ.get("AMS_REVIEW_SCAN_THREADS")
    if stated is not None:
        return review_corpus.scan_threads()
    return _corpus_scan_terms(
        skip_gates=skip_gates,
        skip_make_test=skip_make_test,
        skip_conform=skip_conform,
        skip_contracts=skip_contracts,
        skip_corpus=skip_corpus,
        build_lane_runs=build_lane_runs,
        ncores=ncores,
    )[3]


def corpus_scan_derivation(
    *,
    skip_gates: bool,
    skip_make_test: bool = False,
    skip_conform: bool = False,
    skip_contracts: bool = False,
    skip_corpus: bool = False,
    build_lane_runs: bool = True,
    ncores: int | None = None,
) -> str:
    """Return `corpus_scan_threads`' width as a clause for the plan's line: the stated width, the corpus build's one booked core beside the pools that take the rest, or the cores gate:make-test's pool leaves."""
    stated = os.environ.get("AMS_REVIEW_SCAN_THREADS")
    if stated is not None:
        return f"AMS_REVIEW_SCAN_THREADS states {stated.strip()}"
    cores, make_test, pools, cap = _corpus_scan_terms(
        skip_gates=skip_gates,
        skip_make_test=skip_make_test,
        skip_conform=skip_conform,
        skip_contracts=skip_contracts,
        skip_corpus=skip_corpus,
        build_lane_runs=build_lane_runs,
        ncores=ncores,
    )
    if pools:
        return f"{CORPUS_BUILD_PROCESS}'s one core, since gate:conform's sweep or gate:engine-contracts' pool takes the cores it and gate:make-test's pool leave"
    lane = (
        f"the {cap} of {cores} cores gate:make-test's {make_test} leave"
        if make_test
        else f"all {cores} cores"
    )
    return f"{lane}, no build-lane pool running beside it"


def build_plan(
    *,
    skip_gates: bool,
    first_run: bool,
    short_id: str,
    skip_conform: bool = False,
    skip_make_test: bool = False,
    make_test_note: str = "",
    make_test_fingerprint: str | None = None,
    force_make_test: bool = False,
    conform_max_length: int = skip_keys.CONFORM_MAX_LENGTH_DEFAULT,
    pool_policy: str = POOL_POLICY_DEFAULT,
    ncores: int | None = None,
    skip_run_build: bool = False,
    rerun_kern_only: bool = False,
    run_build_note: str = "",
    run_build_fingerprint: str | None = None,
    fresh: bool = False,
    skip_corpus: bool = False,
    refresh_assets: bool = False,
    corpus_note: str = "",
    skip_contracts: bool = False,
    contracts_note: str = "",
    contracts_run: contracts.ContractsRun | None = None,
    conform_note: str = "",
    conform_proven: bool = False,
    record_greens: bool = False,
    keep_history: bool = False,
    recipe_serves: bool = False,
    scratch_dir: Path | None = None,
) -> Plan:
    """Resolve the pass's plan: run_build as a skip, a full build or a kern-only rebuild, the table-diff corpus build into `review.next` beside the served corpus (in place on a first run), the land that swaps it in and carries the verdict store onto it by unit id, the four gates and retention."""
    build_lane_runs = not (skip_run_build and skip_corpus)
    make_test_workers = make_test_pool_width(build_lane_runs=build_lane_runs, ncores=ncores)
    make_test_reason = make_test_pool_derivation(build_lane_runs=build_lane_runs, ncores=ncores)
    contracts_workers = contracts_pool_width(
        skip_gates=skip_gates,
        skip_make_test=skip_make_test,
        skip_corpus=skip_corpus,
        pool_policy=pool_policy,
        build_lane_runs=build_lane_runs,
        ncores=ncores,
    )
    contracts_reason = contracts_pool_derivation(
        skip_gates=skip_gates,
        skip_make_test=skip_make_test,
        skip_corpus=skip_corpus,
        pool_policy=pool_policy,
        build_lane_runs=build_lane_runs,
        ncores=ncores,
    )
    conform_jobs = conform_job_budget(
        skip_gates=skip_gates,
        skip_make_test=skip_make_test,
        skip_corpus=skip_corpus,
        pool_policy=pool_policy,
        build_lane_runs=build_lane_runs,
        ncores=ncores,
    )
    conform_reason = conform_job_derivation(
        skip_gates=skip_gates,
        skip_make_test=skip_make_test,
        skip_corpus=skip_corpus,
        pool_policy=pool_policy,
        build_lane_runs=build_lane_runs,
        ncores=ncores,
    )
    scan_terms = {
        "skip_gates": skip_gates,
        "skip_make_test": skip_make_test,
        "skip_conform": skip_conform,
        "skip_contracts": skip_contracts,
        "skip_corpus": skip_corpus,
        "build_lane_runs": build_lane_runs,
        "ncores": ncores,
    }
    corpus_scan = corpus_scan_threads(**scan_terms)
    corpus_scan_reason = corpus_scan_derivation(**scan_terms) if corpus_scan else ""
    # gate:make-test starts once the build gate has passed (`_run_cycle`), so no pytest pool runs beside the table build or the string replay, and their widths subtract none.
    kernel_threads = kernel_threads_budget(ncores=ncores)
    kernel_reason = (
        "AMS_KERNEL_THREADS where set, else the cores, the re-settle's workers; capped at the cores"
    )
    replay_threads = replay_threads_budget(ncores=ncores)
    replay_reason = "AMS_REPLAY_THREADS where set, else the cores; capped at the cores, and the replay itself at the combinations of the settlement sets"
    do_retention = not keep_history and not first_run
    next_corpus = None if first_run or skip_corpus else next_corpus_dir()
    land_dir = scratch_dir if scratch_dir is not None else cycle_paths.CYCLE_VAR / short_id
    if next_corpus is not None:
        scratch_dir = land_dir

    plan = Plan(
        short_id=short_id,
        first_run=first_run,
        skip_gates=skip_gates,
        skip_conform=skip_conform,
        skip_make_test=skip_make_test,
        make_test_note=make_test_note,
        make_test_fingerprint=make_test_fingerprint,
        skip_run_build=skip_run_build,
        rerun_kern_only=rerun_kern_only and not skip_run_build,
        run_build_note=run_build_note,
        run_build_fingerprint=run_build_fingerprint,
        fresh=fresh,
        skip_corpus=skip_corpus,
        refresh_assets=refresh_assets,
        corpus_note=corpus_note,
        skip_contracts=skip_contracts,
        contracts_note=contracts_note,
        contracts_run=contracts_run,
        conform_note=conform_note,
        conform_proven=conform_proven,
        record_greens=record_greens,
        retention=do_retention,
        recipe_serves=recipe_serves,
        pool_policy=pool_policy,
        kernel_threads=kernel_threads,
        kernel_reason=kernel_reason,
        replay_threads=replay_threads,
        replay_reason=replay_reason,
        make_test_workers=make_test_workers,
        make_test_reason=make_test_reason,
        contracts_workers=contracts_workers,
        contracts_reason=contracts_reason,
        conform_jobs=conform_jobs,
        conform_reason=conform_reason,
        corpus_scan_threads=corpus_scan,
        corpus_scan_reason=corpus_scan_reason,
        conform_max_length=conform_max_length,
        next_corpus=next_corpus,
        land=next_corpus is not None,
        scratch_dir=scratch_dir,
    )

    if skip_run_build:
        plan.steps.append(
            Step(
                "build",
                None,
                f"SKIPPED ({run_build_note}); gate re-evaluated from the recorded summaries",
                lane="build",
                skipped=True,
            )
        )
    elif plan.rerun_kern_only:
        plan.steps.append(
            Step(
                "build",
                ["uv", "run", "python", "-m", "engine.pipeline.run_build", "--kern-only"],
                run_build_note,
                lane="build",
                describe=step_description(BUILD_KERN_ONLY_STEP),
            )
        )
    else:
        run_build_argv = ["uv", "run", "python", "-m", "engine.pipeline.run_build"]
        run_build_argv += [
            "--kernel-threads",
            str(kernel_threads),
            "--replay-threads",
            str(replay_threads),
        ]
        if fresh:
            run_build_argv += ["--fresh-tables"]
        plan.steps.append(Step("build", run_build_argv, run_build_note, lane="build"))

    if skip_corpus:
        plan.steps.append(Step("corpus-build", None, f"SKIPPED ({corpus_note})", lane="build", skipped=True))
        if refresh_assets:
            plan.steps.append(
                Step(
                    "assets-refresh",
                    ["uv", "run", "python", "-m", "engine.review.build", "refresh-assets"],
                    "copy engine/review/static/ over the served copy and restamp the manifest's static component; the units are untouched, so the autosave stays aligned",
                    lane="build",
                )
            )
    else:
        corpus_argv = ["uv", "run", "python", "-m", "engine.review.build"]
        if next_corpus is not None:
            corpus_argv += ["--out", str(next_corpus)]
        corpus_argv += ["--scan-threads", str(corpus_scan)]
        corpus_note_text = (
            f"the accepted snapshot against engine/out/build, into {next_corpus or REVIEW_OUT}"
            + (", which it empties first" if next_corpus is not None else "")
        )
        plan.steps.append(Step("corpus-build", corpus_argv, corpus_note_text, lane="build"))

    if next_corpus is not None:
        land_argv = landing.land_argv(
            AUTOSAVE,
            land_dir,
            next_corpus,
            staged=next_corpus,
            live=REVIEW_OUT,
            keep_discard=True,
        )
        land_note = f"swaps {next_corpus} in for engine/out/review and, when the stamp moves, carries the verdict store onto it by unit id under the verdict store's lock: a verdict whose unit the new corpus still has stays, a skip is dropped, and the rest go to var/verdict-orphans/; the review server keeps running"
        plan.steps.append(Step("land", land_argv, land_note, lane="build"))

    if skip_gates:
        plan.steps.append(Step("gates", None, "SKIPPED (--skip-gates)", skipped=True))
    else:
        plan.steps.append(Step("gate:js", jstest_argv(), lane="t0"))
        if skip_conform:
            plan.steps.append(
                Step(
                    "gate:conform",
                    None,
                    f"SKIPPED ({conform_note or '--skip-conform'})",
                    lane="conform",
                    skipped=True,
                )
            )
        else:
            plan.steps.append(
                Step("gate:conform", conform_gate_argv(conform_jobs, conform_max_length), lane="conform")
            )
        if skip_contracts:
            plan.steps.append(
                Step(
                    "gate:engine-contracts",
                    None,
                    f"SKIPPED ({contracts_note})",
                    lane="contracts",
                    skipped=True,
                )
            )
        else:
            plan.steps.append(
                Step(
                    "gate:engine-contracts",
                    contracts_argv(),
                    contracts_submission_note(skip_corpus=skip_corpus)
                    + (f"; {contracts_note}" if contracts_note else ""),
                    lane="contracts",
                )
            )
        if skip_make_test:
            plan.steps.append(
                Step("gate:make-test", None, f"SKIPPED ({make_test_note})", lane="make-test", skipped=True)
            )
        elif force_make_test or fresh:
            plan.steps.append(
                Step(
                    "gate:make-test",
                    make_test_gate_argv(force=True),
                    "forced: the suite and pyright run even where their green records answer for the closure",
                    lane="make-test",
                )
            )
        else:
            plan.steps.append(Step("gate:make-test", make_test_gate_argv(force=False), lane="make-test"))

    if do_retention:
        plan.steps.append(
            Step(
                "retention",
                None,
                f"on green finish: keep the newest {cycle_paths.BUILD_LOGS_KEEP} build-log runs and delete the older ones; --keep-history skips",
            )
        )
    elif keep_history:
        plan.steps.append(Step("retention", None, "SKIPPED (--keep-history)", skipped=True))
    else:
        plan.steps.append(
            Step("retention", None, "SKIPPED (first run: nothing accumulated yet)", skipped=True)
        )

    for step in plan.steps:
        if not step.describe:
            step.describe = step_description(step.name)

    return plan


def resolve_short_id() -> str:
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=True,
        )
        head = result.stdout.strip()
        if head:
            return head
    except OSError, subprocess.SubprocessError:
        pass
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


@dataclass(frozen=True)
class ServerProbe:
    """What listens on the review server's port, as `probe_server` classifies it. `kind` is `none` (nothing listens), `current` (a server from this checkout whose land-protocol and freshness code (`landing.code_digest`) is the working tree's), `stale` (a server from this checkout running other code), `foreign` (a server from another checkout, whose root is `root`), or `unanswered` (a listener that gave no usable /capabilities answer in `CAPABILITIES_ATTEMPTS` tries, such as a current server stalled on a long request or a process that is not a review server)."""

    kind: str
    root: str | None = None


def probe_server() -> ServerProbe:
    """Classify what listens on the review server's port from its /capabilities answer (`review_server.capabilities`), comparing its root with this checkout's and its code digest with the working tree's (`landing.code_digest`). A server whose digest differs was started from other code, possibly an intermediate commit, so the cycle never trusts it to run through a pass. A listener that does not answer is asked again, `CAPABILITIES_RETRY_S` apart, and is `unanswered` after `CAPABILITIES_ATTEMPTS` tries, because a current server can stall for seconds on a request that rewrites or sends the whole store; a process that is not a review server, which answers with an error status or not at all, ends there too, as does an answer that names no land protocol."""
    if not server_listening():
        return ServerProbe("none")
    answer = capabilities()
    for _attempt in range(CAPABILITIES_ATTEMPTS - 1):
        if answer is not None:
            break
        time.sleep(CAPABILITIES_RETRY_S)
        answer = capabilities()
    if not isinstance(answer, dict) or not isinstance(answer.get("land_protocol"), int):
        return ServerProbe("unanswered")
    root = answer.get("root")
    if not isinstance(root, str) or Path(root).resolve() != ROOT.resolve():
        return ServerProbe("foreign", root if isinstance(root, str) else None)
    if answer["land_protocol"] != landing.LAND_PROTOCOL or answer.get("code") != landing.code_digest(
        ROOT / "engine" / "review"
    ):
        return ServerProbe("stale", root)
    return ServerProbe("current", root)


def review_server_pid() -> int | None:
    """Return the pid of the process listening on the review server's port, which the write meter reports apart (`write_meter.read`'s `named`), or None when `lsof` names no single listener or cannot run. `_run_pass` asks only once `probe_server` has placed the server in this checkout and `_preflight` has restarted it if it had to, so the pid is this checkout's live server and never another checkout's."""
    try:
        reply = subprocess.run(
            ["lsof", "-nP", f"-iTCP:{REVIEW_PORT}", "-sTCP:LISTEN", "-t"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except OSError, subprocess.SubprocessError:
        return None
    pids = {int(token) for token in reply.stdout.split() if token.isdigit()}
    return pids.pop() if len(pids) == 1 else None


def start_review_server() -> None:
    """Start the review server detached from this pass, as `make review-cycle SERVE=bg` does: its own session, so it outlives the pass and the shell that started it, with its output in tmp/review-serve.log."""
    log = ROOT / "tmp" / "review-serve.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("wb") as out:
        subprocess.Popen(
            ["uv", "run", "python", "-m", "engine.review.serve"],
            cwd=ROOT,
            stdin=subprocess.DEVNULL,
            stdout=out,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )


def restart_review_server(timeout: float | None = None) -> bool:
    """Stop a review server that runs older code and start one on the working tree's (`start_review_server`), then wait up to `timeout` seconds (`SERVER_START_TIMEOUT` by default) for its /capabilities to answer as `current`. Open tabs keep their unconfirmed saves in their outbox and send them again once it answers. Returns False when the old server would not stop or the new one did not come up."""
    if not stop_review_server():
        return False
    start_review_server()
    deadline = time.monotonic() + (SERVER_START_TIMEOUT if timeout is None else timeout)
    while time.monotonic() < deadline:
        if probe_server().kind == "current":
            return True
        time.sleep(0.5)
    return False


def stop_review_server(timeout: float = SERVER_STOP_TIMEOUT) -> bool:
    """Stop the review server and wait for port 7294 to come free, before `restart_review_server` starts one on the working tree's code. Returns False when something is still listening at the deadline (a server started another way, or one stuck in shutdown); the caller then reports it and does not run the pass."""
    subprocess.run(["pkill", "-f", SERVER_STOP_PATTERN], check=False, capture_output=True)
    deadline = time.monotonic() + timeout
    while server_listening():
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.2)
    return True


def _queue_reason(plan: Plan) -> str:
    """Return why the heavy gates queue on this pass, for the lane lines: the queue policy, or under the overlap policy a pass that runs gate:make-test and whose build lane does not run (`gates_queue`)."""
    return "queue policy" if plan.pool_policy == "queue" else "no build lane this pass"


def _overlap_note(pools: list[str]) -> str:
    """Return what a gate's lane line says runs beside it under the overlap policy: the heavy gate pools named in `pools`, or that none runs."""
    if not pools:
        return "no other heavy gate pool runs this pass"
    return f"CO-RESIDENT with {' and '.join(pools)} (overlap policy)"


def _no_fanout(plan: Plan) -> str:
    """The note that stands in for the table build's and the string replay's widths on a pass whose run_build enumerates and replays nothing, or the empty string."""
    return "not passed (kern-only rebuild)" if plan.rerun_kern_only else ""


def _render_concurrency(plan: Plan) -> list[str]:
    scan_line = (
        [f"    corpus-build --scan-threads         : {plan.corpus_scan_threads}  ({plan.corpus_scan_reason})"]
        if plan.corpus_scan_threads
        else []
    )
    if plan.skip_gates:
        return [
            "",
            "  Concurrency (--skip-gates):",
            f"    Lane build only; no gates; run_build at --kernel-threads {_no_fanout(plan) or plan.kernel_threads} and --replay-threads {_no_fanout(plan) or plan.replay_threads}",
            *scan_line,
        ]
    make_test_lane = (
        f"SKIPPED ({plan.make_test_note})"
        if plan.skip_make_test
        else f"starts when run_build's two JSONs pass, since its session checks the pins against the built Senior run_build leaves; -n {plan.make_test_workers} ({plan.make_test_reason})"
    )
    lines = [
        "",
        f"  Concurrency (pool policy: {plan.pool_policy}):",
        "    Lane t0   [from t=0, background]  : gate:js",
        "    Lane build[main thread]          : build -> submit gate:engine-contracts -> corpus-build -> land",
        f"    Lane make-test                   : {make_test_lane}",
    ]
    if plan.skip_conform:
        lines.append(
            f"    Lane conform                     : SKIPPED ({plan.conform_note or '--skip-conform'})"
        )
    elif not plan.gates_queue:
        beside = _overlap_note(
            [
                pool
                for pool, runs in (
                    ("gate:make-test's pool", not plan.skip_make_test),
                    ("gate:engine-contracts' pool", not plan.skip_contracts),
                )
                if runs
            ]
        )
        lines.append(
            f"    Lane conform                     : starts when run_build's two JSONs pass; {beside} (--jobs {plan.conform_jobs}; {plan.conform_reason})"
        )
    elif not plan.skip_make_test:
        lines.append(
            f"    Lane conform                     : starts when run_build's two JSONs pass; QUEUED behind gate:make-test ({_queue_reason(plan)} — one heavy pool at a time) (--jobs {plan.conform_jobs}; {plan.conform_reason})"
        )
    else:
        lines.append(
            f"    Lane conform                     : starts when run_build's two JSONs pass; gate:make-test not running, so no queueing (--jobs {plan.conform_jobs}; {plan.conform_reason})"
        )
    if plan.skip_contracts:
        lines.append(
            "    Lane engine-contracts           : SKIPPED (inputs unchanged since its last green run)"
        )
    else:
        lines.append(
            f"    Lane engine-contracts           : {contracts_submission_note(skip_corpus=plan.skip_corpus)}, -n {plan.contracts_workers} ({plan.contracts_reason});"
        )
        if not plan.gates_queue:
            beside = _overlap_note(
                [
                    pool
                    for pool, runs in (
                        ("gate:make-test's pool", not plan.skip_make_test),
                        ("gate:conform's sweep", not plan.skip_conform),
                    )
                    if runs
                ]
            )
            lines.append(f"                                       {beside}")
        elif not plan.skip_conform:
            lines.append(
                f"                                       QUEUED behind gate:conform ({_queue_reason(plan)} — one heavy pool at a time)"
            )
        elif not plan.skip_make_test:
            lines.append(
                f"                                       QUEUED behind gate:make-test ({_queue_reason(plan)}; gate:conform not running)"
            )
        else:
            lines.append("                                       no other heavy pool running, so no queueing")
    if plan.rerun_kern_only:
        lines.append(
            "    run_build --kernel-threads          : not passed (a kern-only rebuild enumerates nothing, so there is no fan-out to size)"
        )
    else:
        lines.append(
            f"    run_build --kernel-threads          : {plan.kernel_threads}  ({plan.kernel_reason})"
        )
    if plan.rerun_kern_only:
        lines.append(
            "    run_build --replay-threads          : not passed (a kern-only rebuild replays nothing, so there is no wave to size)"
        )
    else:
        lines.append(
            f"    run_build --replay-threads          : {plan.replay_threads}  ({plan.replay_reason})"
        )
    return lines + scan_line


def plan_rows(plan: Plan) -> list[console.PlanRow]:
    """Return the plan's steps as the console's rows. Only gate:conform and gate:make-test can show `run?`, which makes the counts line a range: each skip key covers artifacts run_build writes, so a pass that plans the gate may still skip it once the build finishes (`Plan.conform_undecided`, `Plan.make_test_undecided`). That row's note comes from `UNDECIDED_UNTIL_BUILD` and states the condition.

    A pass that skips run_build shows `run` instead, because nothing is rebuilt and `main` has already compared the same key and found no matching green record. A `--fresh` pass also shows `run`, because it reads no green record.
    """
    rows: list[console.PlanRow] = []
    for step in plan.steps:
        undecided = (
            step.name in UNDECIDED_UNTIL_BUILD
            and not step.skipped
            and (plan.make_test_undecided() if step.name == "gate:make-test" else plan.conform_undecided())
        )
        status = (
            console.STATUS_SKIP
            if step.skipped
            else (console.STATUS_MAYBE if undecided else console.STATUS_RUN)
        )
        rows.append(
            console.PlanRow(
                status=status,
                name=step.name,
                note=UNDECIDED_UNTIL_BUILD[step.name] if undecided else step.note,
                argv="" if step.argv is None else " ".join(step.argv),
            )
        )
    return rows


def render_plan(plan: Plan) -> list[str]:
    """Return the plan block, the lines the console prints before step 1 and writes to plan.txt: the commit, the log directory, the step counts and each step's command, then the paths this pass resolved and the concurrency block."""
    stamp = plan.stamp or "(--dry-run: nothing executed)"
    lines = [f"artifact cycle {stamp}  sha {plan.short_id}  host {socket.gethostname()}"]
    if plan.log_dir is not None:
        lines.append(f"logs {plan.log_dir}")
    rows = plan_rows(plan)
    lines.extend(["", console.counts_line(rows), *console.plan_lines(rows), ""])
    lines.append(f"  first run    : {plan.first_run}")
    lines.append(f"  corpus       : {plan.next_corpus or REVIEW_OUT}")
    lines.extend(_render_concurrency(plan))
    return lines


@dataclass
class CycleReport:
    """The pass's running record. The `*_status` strings are prose for the summary. The gate strings (`gate_js` and the others) are prose too, but `_step_outcome` reads their leading words (`not run`, `skipped`, `self-skipped`, `green`) to fill the table's outcome column. Decisions read the booleans (`gate_*_green`), which are set when each outcome is decided. A gate that was never joined, because it was skipped or never submitted, leaves its boolean None, which is neither green nor red.

    `step_seconds` and `step_returncodes` fill the summary table's time and outcome columns, and `step_written` its written column: the write meter's figure over the step's window and whether another step's window overlapped it. They come from the same `_StepResult` the timings journal records, so the table and the journal agree, and they are keyed through STEP_ALIASES, so the kern-only child fills the run_build row. `written` is what the meter read over the whole pass (`cycle_timings.PassWrites`), set as the run line is written, for the summary's written line. `run_build_failed` records the cycle's own evaluation of the build gate from the two summary JSONs, which `_step_outcome` reads before the return code. `retention_outcome` is how `_finish`'s retention attempt ended (`ok` or `FAILED`, empty until the attempt ends), so the table reports it even when a stop signal lands after retention.
    """

    pins_pass: bool | None = None
    corpus_units: int | None = None
    corpus_rows: int | None = None
    corpus_batches: int | None = None
    assets_status: str = "not run"
    land_status: str = "not run"
    land: dict | None = None
    land_started: float | None = None
    gate_js: str = "not run"
    gate_js_green: bool | None = None
    gate_contracts: str = "not run"
    gate_contracts_green: bool | None = None
    gate_conform: str = "not run"
    gate_conform_green: bool | None = None
    gate_make_test: str = "not run"
    gate_make_test_green: bool | None = None
    contracts_proven: bool = False
    conform_proven: bool = False
    interrupted: bool = False
    run_build_failed: bool = False
    retention_detail: str = ""
    retention_outcome: str = ""
    step_seconds: dict[str, float] = field(default_factory=dict)
    step_returncodes: dict[str, int] = field(default_factory=dict)
    step_written: dict[str, tuple[int, bool]] = field(default_factory=dict)
    written: PassWrites | None = None


class _ChildRegistry:
    """Thread-safe set of live subprocesses, so a Ctrl-C or any signal `stop_signals` catches can terminate and reap every child. A child added as uninterruptible (the land, which moves the corpus and the store together) is never signaled: `terminate_all` waits for it to finish, however long that takes."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._children: set[subprocess.Popen] = set()
        self._uninterruptible: set[subprocess.Popen] = set()
        self._closed = False
        self.killed_count = 0

    @property
    def closed(self) -> bool:
        with self._lock:
            return self._closed

    def add(self, proc: subprocess.Popen, *, uninterruptible: bool = False) -> bool:
        """Track a live child. Return False once terminate_all has run, so a thread that unblocks after a stop (a queue-policy gate task waiting on an earlier gate's future) never leaves a new subprocess untracked. The caller terminates that child instead, or waits for an uninterruptible one."""
        with self._lock:
            if self._closed:
                return False
            (self._uninterruptible if uninterruptible else self._children).add(proc)
            return True

    def remove(self, proc: subprocess.Popen) -> None:
        with self._lock:
            self._children.discard(proc)
            self._uninterruptible.discard(proc)

    def waits_for_uninterruptible(self) -> bool:
        """Return whether an uninterruptible child is still running, so the caller can say it is waiting for it before `terminate_all` does."""
        with self._lock:
            return any(proc.poll() is None for proc in self._uninterruptible)

    def terminate_all(self) -> None:
        with self._lock:
            self._closed = True
            children = list(self._children)
            steady = list(self._uninterruptible)
            self._children.clear()
            self._uninterruptible.clear()
        for proc in children:
            if proc.poll() is None:
                proc.terminate()
        for proc in children:
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
            self.killed_count += 1
        for proc in steady:
            proc.wait()


@dataclass
class _StepResult:
    name: str
    returncode: int
    stdout: str
    stderr: str
    elapsed: float
    peak_rss_bytes: int | None = None
    written_bytes: int | None = None
    written_overlap: tuple[str, ...] = ()
    own_written_bytes: int | None = None


def _terminate_child(proc: subprocess.Popen, *, uninterruptible: bool = False) -> None:
    """Terminate one child (SIGTERM, 3 s grace, then SIGKILL) and close its pipes, or, for an uninterruptible child, wait for it to finish. This handles the race where the registry is torn down between a `Popen` and its `registry.add`."""
    if uninterruptible:
        proc.wait()
    else:
        if proc.poll() is None:
            proc.terminate()
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
    for pipe in (proc.stdout, proc.stderr):
        if pipe is not None:
            pipe.close()


def _run_step(
    name: str,
    argv: list[str],
    *,
    emit: console.CycleConsole,
    registry: _ChildRegistry,
    stream: bool,
    env: dict[str, str] | None = None,
    uninterruptible: bool = False,
    spawn_lock: Callable[[], contextlib.AbstractContextManager] | None = None,
) -> _StepResult:
    """Run one child to completion, passing every line of both pipes to the console, which logs each line and shows the ones that matter. This opens the step's banner but does not close it: the caller closes it with `_close_step` once it has read the step's detail from the files the child wrote. `env`, when given, is overlaid on this process's environment for this child only. The one `os.wait4` that reaps the child gives the result's `peak_rss_bytes` and, on Linux, its `own_written_bytes`, what the child and the descendants it reaped wrote (`write_meter.reaped_bytes`).

    `stream` also sends the child's unparsed lines to the terminal, which no step of the cycle asks for: child output reaches the terminal only as console events, and every line reaches the log, so a failed step's full output is replayed under its banner.

    When the registry has been torn down, a stop signal has already arrived, so the child is not started (or is terminated at once), no banner opens, and the result's return code is 130. The child stays in the cycle's process group, so a signal sent to that group reaches it and everything it spawns. An `uninterruptible` child (the land) starts its own session instead, so neither a Ctrl-C at the terminal nor a signal to the group reaches it, and the registry waits for it rather than signaling it. It also inherits the pass lock's descriptor when this process holds the lock (`pass_lock`), so a driver that dies while its land runs does not let the next pass start before the land has finished. `spawn_lock`, when given, is held around the spawn alone, as a binary's relink lock is held for its spawns (`sweep_binary.spawn_held`); a spawn that fails raises `StepNotStarted`, an `OSError` with the spawn's own error number, message and file, before any banner opens.
    """
    if registry.closed:
        return _StepResult(name, 130, "", "", 0.0)
    start = time.perf_counter()
    try:
        with spawn_lock() if spawn_lock is not None else contextlib.nullcontext():
            proc = subprocess.Popen(
                argv,
                cwd=ROOT,
                env=None if env is None else {**os.environ, **env},
                text=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                bufsize=1,
                start_new_session=uninterruptible,
                pass_fds=tuple(_held_pass_lock) if uninterruptible else (),
            )
    except OSError as error:
        if error.errno is None:
            raise StepNotStarted(*error.args) from error
        raise StepNotStarted(error.errno, error.strerror, error.filename) from error
    if not registry.add(proc, uninterruptible=uninterruptible):
        _terminate_child(proc, uninterruptible=uninterruptible)
        return _StepResult(name, 130, "", "", 0.0)
    emit.step_start(name, argv, step_description(name), verbatim=stream)
    out_buf: list[str] = []
    err_buf: list[str] = []

    def pump(pipe, buf: list[str], which: str) -> None:
        for line in pipe:
            line = line.rstrip("\r\n")
            buf.append(line)
            emit.child_line(name, which, line)
        pipe.close()

    threads = [
        threading.Thread(target=pump, args=(proc.stdout, out_buf, console.STDOUT)),
        threading.Thread(target=pump, args=(proc.stderr, err_buf, console.STDERR)),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    usage = reap_usage(proc)
    returncode = proc.wait()
    registry.remove(proc)
    elapsed = time.perf_counter() - start
    result = _StepResult(
        name,
        returncode,
        "\n".join(out_buf),
        "\n".join(err_buf),
        elapsed,
        None if usage is None else maxrss_to_bytes(usage.ru_maxrss),
        own_written_bytes=write_meter.reaped_bytes(usage),
    )
    if returncode != 0:
        emit.failure_dump(name)
    return result


_ANSI_SGR = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
_PYTEST_SUMMARY_LINE = re.compile(r"(?:FAILED|ERROR) ([^\s\[]+|\S+?\[.*?\])(?: - |$)")


def _summary_line_id(line: str) -> str:
    """Return the test id on a pytest FAILED or ERROR summary line, or the line itself, marked as unparsed, when it fits no id shape."""
    match = _PYTEST_SUMMARY_LINE.match(line)
    return match[1] if match else f"unparsed summary line: {line}"


def classify_engine_suite_output(stdout: str, returncode: int, check: str) -> CheckResult:
    """Return the engine suite's gate result from pytest's FAILED and ERROR summary lines. The cycle's engine gate and `engine.tools.engine_gate` both use it. `check` ("engine-contracts") is only copied into the result to name the suite. ANSI escape codes are stripped first, because pytest colors its output whenever FORCE_COLOR is set (the agent harness sets it), and a colored line does not start with "FAILED " or "ERROR ". An id ends at the ` - ` that opens its line's message or at the end of the line, and a parametrized id at the first `]` followed by either, because a parameter can hold spaces, a ` - ` or a `]` of its own; a parameter that holds `] - ` is cut there, because the line alone cannot tell it from a message. A line that fits no id shape is a failure too, filed under its own text so the run stays red and the line stays readable. A nonzero exit with no parsed failure lines is red. Every failure counts as unexplained, because the suite has no list of accepted failures, and every green result is recordable."""
    lines = [_ANSI_SGR.sub("", line) for line in stdout.splitlines()]
    failed_ids = [_summary_line_id(line) for line in lines if line.startswith("FAILED ")]
    error_ids = [_summary_line_id(line) for line in lines if line.startswith("ERROR ")]
    hard = failed_ids + error_ids
    if returncode != 0 and not hard:
        hard.append(f"pytest exited {returncode} with no parsed FAILED/ERROR lines")
    return CheckResult(
        check=check,
        outcome="red" if hard else "green",
        status=f"FAILED ({len(hard)} unexplained)" if hard else "green",
        failures=[f"engine suite: {len(hard)} unexplained failure(s)"] if hard else [],
        failed_ids=hard,
        recordable=not hard,
    )


# The failure reason for a run_build that left a summary missing, except a child that reported its red (`_reported_red`). The cycle's failure list and the timings journal's check line both use it, so the two record the same text.
_NO_SUMMARIES_REASONS = ("run_build did not write both summary files",)

BUILD_KERN_ONLY_STEP = "build:kern-only"

STEP_ALIASES = {BUILD_KERN_ONLY_STEP: "build"}


def _summary_object(path: Path) -> dict | None:
    try:
        summary = json.loads(path.read_text())
    except OSError, ValueError:
        return None
    return summary if isinstance(summary, dict) else None


def _unreadable_summary_red(check: str, paths: list[Path]) -> CheckResult:
    """Return the red of a `check` whose summaries at `paths` exist but do not parse to an object (`_summary_object`), as a child killed while it wrote one or a full disk leaves them, naming each file."""
    return CheckResult(
        check=check,
        outcome="red",
        status="FAILED (unreadable summary)",
        failures=[f"{check} gate: {path} is unreadable or not a JSON object" for path in paths],
        failed_ids=[],
    )


def _reported_red(stdout: str, check: str) -> CheckResult | None:
    """Return the red a `check` child reported on the last `console.CHECK` line of `stdout` (`run_build_gates._record_cli_check` prints one under `CYCLE_RUN_ENV`), or None when it printed none, as a child killed before it reported does, or when that line is not a red of `check` with its status and at least one failure."""
    lines = [line for line in stdout.splitlines() if line.startswith(console.CHECK)]
    if not lines:
        return None
    try:
        reported = json.loads(lines[-1][len(console.CHECK) :])
    except ValueError:
        return None
    if not isinstance(reported, dict) or reported.get("check") != check or reported.get("outcome") != "red":
        return None
    status = reported.get("status")
    failures = reported.get("failures")
    if not isinstance(status, str) or not isinstance(failures, list) or not failures:
        return None
    if not all(isinstance(failure, str) for failure in failures):
        return None
    return CheckResult(check=check, outcome="red", status=status, failures=list(failures), failed_ids=[])


def _do_run_build(
    report: CycleReport,
    *,
    spawn,
    emit: console.CycleConsole,
    registry: _ChildRegistry,
    argv: list[str] | None = None,
    skip: bool = False,
    skip_note: str = "",
    kern_only: bool = False,
    record: bool = False,
    fingerprint: str | None = None,
    timings: CycleTimings | None = None,
) -> CheckResult | None:
    """Run the build, or reuse it when `skip` is set, and evaluate its gate from the two summary JSONs. The skip path leaves engine/out/build untouched and re-evaluates the summaries on disk, which is sound because run_build's outputs are deterministic and carry no timestamps; it reads them as one of the build directory's readers (`build_lock.reading`), so a build started by hand deletes none of them meanwhile. A live green is recorded only if the fingerprint still matches after the run, because an input edited mid-run means the tested content is no longer on disk, and only while no other run has taken the build directory since the child let it go (`build_lock.after`, held from before the summaries are read until the green is written): such a run has marked the record and may have replaced files, so the record is its own to settle. When it has deleted a summary of a child that passed, the pass is filed as overtaken (`OVERTAKEN_STATUS`). A live red whose fingerprint matches the green record deletes the record while the inputs still give that fingerprint (`green_record.settle_build_red`). The cycle alone records and clears a green for its children, and a nonzero exit overrides passing summaries; a child only marks the record before it replaces the files it vouches for (`green_record.mark_artifacts_replaced`).

    With `kern_only`, the child is `run_build --kern-only`, which recompiles the font over the tables on disk after an edit that moved only runes' kern blocks. No summary is deleted before the spawn: the child runs its glyph chain beside engine/out/build and replaces the font, the kern files and `pipeline_summary.json` only once read-back and the kern inventory's position check have passed, deleting that summary first and writing it last (`run_build._publish_kern_only`), and it keeps the Manual-pin summary, whose inputs the edit did not move. So a child that fails before it publishes leaves the prior font beside the summaries that describe it, and its nonzero exit files a red whatever those summaries say, while the next pass can plan a kern-only rebuild again; a child whose edit the defect gates reject has published the rejected font beside a summary that says so, over a marked green, and the pass after a fix or a revert is a kern-only rebuild; a child overtaken before it publishes (`OVERTAKEN_STATUS`) is filed under the red it reported, not under what the summaries say of an earlier build, and leaves the green record as it was; a child killed while it publishes leaves no pipeline summary, which is filed as a missing summary and makes the next pass rebuild. Its green rests on a prior green build with only kern lines moved since (`skip_keys.kern_only_rebuild`), tables stamped before and after the child runs (`tables_stamped`), and a Stage A record matching the sources before and after it (`skip_keys.stage_a_current`). It spawns as `BUILD_KERN_ONLY_STEP`, not `build`, because `make cycle-timings ARGS='--by-step'` groups rows by step name and host, and a rebuild of a few seconds recorded as `build` would distort the figures for a full build.

    Every path, the skip included, records a check line in the timings journal, because a skip is an evaluation of this build's summaries. The child records none of its own, because it inherits CYCLE_RUN_ENV; it prints the result it would have recorded on a `console.CHECK` line instead. Any child that left a summary missing, or exited nonzero despite passing summaries, is recorded with the red it reported (`_reported_red`): for a full build whose run did not pass, that run's first red (`run_build_exec.Red.text`), whichever summaries it removed; for one stopped at the defect gate or the Manual-pin gate, that gate's failure; for one whose run gave no answer, what ended it; and for any child, a refusal before any gate. One that reported none, as a child killed outright does, is recorded with `_NO_SUMMARIES_REASONS` or its exit code. When every summary is present, one that does not parse to an object is recorded red naming the file (`_unreadable_summary_red`), on the skip path too. A run that left a summary missing is filed as above even when another summary does not parse. The cycle's failure list gets the same text in every case.
    """
    from engine.pipeline import build_lock

    step = BUILD_KERN_ONLY_STEP if kern_only else "build"
    result: _StepResult | None = None
    kern_only_eligible = False
    if skip:
        emit.step_skipped("build", f"{skip_note}; evaluating the gate from the recorded summaries")
    else:
        if kern_only and record and fingerprint is not None:
            prior = read_green_record(cycle_paths.BUILD_GREEN)
            kern_only_eligible = (
                skip_keys.kern_only_rebuild(prior, skip_keys.run_build_skip_files(ROOT)) is not None
                and tables_stamped()
                and skip_keys.stage_a_current(ROOT)
            )
        if not kern_only:
            for path in cycle_paths.BUILD_SUMMARY_FILES.values():
                path.unlink(missing_ok=True)
        result = spawn(step, argv, emit=emit, registry=registry, stream=False)
    with contextlib.ExitStack() as holding:
        # From before the summaries are read: another run may begin at any moment after the child ends, and deletes them.
        own = True
        if result is None:
            holding.enter_context(build_lock.reading(cycle_paths.BUILD_OUT))
        else:
            own = holding.enter_context(
                build_lock.after(cycle_paths.BUILD_OUT, os.environ.get(CYCLE_RUN_ENV))
            )
        reported = _reported_red(result.stdout, "build") if result is not None else None
        overtaken = reported is not None and reported.status == OVERTAKEN_STATUS
        missing = [name for name, path in cycle_paths.BUILD_SUMMARY_FILES.items() if not path.exists()]
        summaries = (
            {}
            if missing
            else {name: _summary_object(path) for name, path in cycle_paths.BUILD_SUMMARY_FILES.items()}
        )
        unreadable = [
            cycle_paths.BUILD_SUMMARY_FILES[name] for name, summary in summaries.items() if summary is None
        ]
        if missing or unreadable:
            stopped: CheckResult | None = None
            if unreadable:
                stopped = _unreadable_summary_red("build", unreadable)
            elif result is not None:
                stopped = reported
            if stopped is None and not own and result is not None and result.returncode == 0:
                overtaken = True
                stopped = CheckResult(
                    check="build",
                    outcome="red",
                    status=OVERTAKEN_STATUS,
                    failures=[
                        "another run took engine/out/build before this pass read its build's summaries; run the cycle again"
                    ],
                    failed_ids=[],
                )
            if stopped is None:
                for name in missing:
                    emit.note(
                        "build",
                        f"build gate failure: missing {name} summary ({cycle_paths.BUILD_SUMMARY_FILES[name]}) — run_build did not complete",
                    )
            if result is not None:
                _close_step(
                    emit, report, step, result, "FAILED (no summaries)" if stopped is None else "FAILED"
                )
            if record and fingerprint is not None and not overtaken:
                settle_build_red(
                    cycle_paths.BUILD_GREEN, fingerprint, lambda: skip_keys.run_build_skip_fingerprint(ROOT)
                )
            if timings is not None:
                timings.record_check(
                    stopped
                    if stopped is not None
                    else CheckResult(
                        check="build",
                        outcome="red",
                        status="FAILED (no summaries)",
                        failures=list(_NO_SUMMARIES_REASONS),
                        failed_ids=[],
                    )
                )
            return stopped
        loaded = {name: summary for name, summary in summaries.items() if summary is not None}
        gate = run_build_gates.evaluate_run_build_gate(loaded["pipeline"], loaded["manual_pins"])
        if overtaken and reported is not None:
            gate = reported
        elif result is not None and result.returncode != 0 and gate.ok:
            gate = reported or CheckResult(
                check="build",
                outcome="red",
                status=f"FAILED (exit {result.returncode})",
                failures=[f"build gate: exited {result.returncode} despite passing summaries"],
                failed_ids=[],
            )
        if timings is not None:
            timings.record_check(gate)
        report.pins_pass = bool(loaded["manual_pins"].get("pass"))
        if result is not None:
            _close_step(emit, report, step, result, "ok" if gate.ok else "FAILED")
        if record and fingerprint is not None and not overtaken:
            if not gate.ok:
                settle_build_red(
                    cycle_paths.BUILD_GREEN, fingerprint, lambda: skip_keys.run_build_skip_fingerprint(ROOT)
                )
            elif not skip:
                if not own:
                    emit.note(
                        "build",
                        "run_build green, but another run has taken engine/out/build since — green not recorded",
                    )
                elif kern_only and not (
                    kern_only_eligible and tables_stamped() and skip_keys.stage_a_current(ROOT)
                ):
                    emit.note(
                        "build",
                        "run_build kern-only green, but the prior build or tables stamp does not permit reusing these artifacts — green not recorded",
                    )
                elif not settle_green(
                    cycle_paths.BUILD_GREEN,
                    fingerprint,
                    True,
                    lambda: skip_keys.run_build_skip_fingerprint(ROOT),
                    files_of=lambda: skip_keys.run_build_skip_files(ROOT),
                    fonts=cycle_paths.BUILD_FONTS,
                ):
                    mark_artifacts_replaced(cycle_paths.BUILD_GREEN)
                    emit.note(
                        "build", "run_build green, but its inputs changed while it ran — green not recorded"
                    )
        return gate


def _run_build_reasons(gate: CheckResult | None) -> list[str]:
    if gate is None:
        return list(_NO_SUMMARIES_REASONS)
    return list(gate.failures)


def _read_corpus_totals(report: CycleReport, corpus_dir: Path) -> bool:
    try:
        manifest = json.loads((corpus_dir / "manifest.json").read_text())
    except OSError, ValueError:
        return False
    totals = manifest.get("totals") or {}
    report.corpus_units = totals.get("units")
    report.corpus_rows = totals.get("rows")
    report.corpus_batches = totals.get("batches")
    return True


def _served_manifest() -> dict | None:
    try:
        manifest = json.loads((REVIEW_OUT / "manifest.json").read_text())
    except OSError, ValueError:
        return None
    return manifest if isinstance(manifest, dict) else None


def _served_generated_at() -> str | None:
    value = (_served_manifest() or {}).get("generated_at")
    return value if isinstance(value, str) else None


def _broadcast_review_reload(emit: console.CycleConsole, step: str, kind: str) -> None:
    """Tell the tabs open on a listening review server that what it serves changed, with the served manifest's value for `kind`: `ams:corpus/<generated_at>` once a pass's land has moved the served corpus and its store together, so the tabs move onto a corpus whose store is already on it, and `ams:assets/<static hash>` after an assets refresh. The app sends its unsaved changes and reloads when the reader is not typing (engine/review/static/reload.js). With no server listening, or a manifest that does not name the value, nothing is sent, and a tab moves on its next save or status check instead. The engine suite switches it off with `cycle_paths.REVIEW_RELOAD_ENABLED`, because it goes to the live port."""
    if not cycle_paths.REVIEW_RELOAD_ENABLED:
        return
    manifest = _served_manifest()
    if manifest is None:
        return
    if kind == "corpus":
        value = manifest.get("generated_at")
    else:
        value = (manifest.get("inputs_fingerprint") or {}).get("static")
    if not isinstance(value, str) or not value:
        return
    if force_reload(f"ams:{kind}/{value}"):
        what = "corpus" if kind == "corpus" else "app files"
        emit.note(step, f"told the open review tabs to move onto the new {what}")


def _do_assets_refresh(
    report: CycleReport, *, spawn, emit: console.CycleConsole, registry: _ChildRegistry, plan: Plan
) -> bool:
    """Copy the review app's static files over the served corpus and restamp the manifest's `static` component, on a pass where that component is the only input that changed. It runs in place of the corpus build, and later steps treat the pass as a corpus skip: no unit, shard or `generated_at` changes, so the carry is the identity and the review server keeps running. Once every file is in place, the open tabs are told to reload onto them (`_broadcast_review_reload`)."""
    result = spawn("assets-refresh", plan.argv("assets-refresh"), emit=emit, registry=registry, stream=False)
    if result.returncode != 0:
        emit.note("assets-refresh", f"ERROR: review.build refresh-assets exited {result.returncode}.")
        report.assets_status = f"FAILED (exit {result.returncode})"
        _close_step(emit, report, "assets-refresh", result)
        return False
    report.assets_status = "refreshed in place (units and generated_at unmoved)"
    if plan.broadcast:
        _broadcast_review_reload(emit, "assets-refresh", "assets")
    _close_step(emit, report, "assets-refresh", result)
    return True


def _land_report(plan: Plan) -> dict | None:
    if plan.scratch_dir is None:
        return None
    try:
        data = json.loads((plan.scratch_dir / landing.REPORT_NAME).read_text())
    except OSError, ValueError:
        return None
    return data if isinstance(data, dict) else None


def land_detail(data: dict) -> str:
    """Return the land row's detail from the report the land wrote: the stamp it landed and the verdicts the store holds after it, whether it carried the store onto that stamp with what it orphaned and dropped and how many units took an approval from units that showed the same, and how long it held the store's lock."""
    records = console.fmt_count(data.get("records") or 0)
    if data.get("carried"):
        parts = [f"carried {records} verdicts onto {data.get('new_stamp')}"]
    else:
        parts = [f"landed {data.get('new_stamp')}, the store's {records} verdicts as they were"]
    for key, label in (
        ("orphaned", "orphaned"),
        ("skips_dropped", "skips dropped"),
        ("approved_alike", "approved as they were"),
    ):
        if data.get(key):
            parts.append(f"{console.fmt_count(data[key])} {label}")
    if data.get("locked_s") is not None:
        parts.append(f"store locked {data['locked_s']:.1f} s")
    return ", ".join(parts)


def land_binary_stale() -> str | None:
    """Why the sweep binary on disk is not the one its sources build (`sweep_binary.require_current`, whose refusal names `make sweep-build`), or None. It is read holding the binary's relink lock shared (`sweep_binary.spawn_held`): a build in another process unlinks the binary, copies the new one in and then rewrites its stamp, and a read between those would call a current binary stale. A live pass has built the binary by the land, in the driver when it first loads the accepted snapshot (`install_accepted_snapshot`) and in the corpus build's process when that runs, so it is stale here only when what it is built from changed after that build, an edit made while the pass ran."""
    from engine.tools import sweep_binary

    with sweep_binary.spawn_held():
        try:
            sweep_binary.require_current()
        except sweep_binary.SweepStaleError as error:
            return str(error)
    return None


def _land_not_run(
    emit: console.CycleConsole, report: CycleReport, plan: Plan, started: float, status: str, lines: list[str]
) -> None:
    """Fail the land step with nothing moved and no land running: open its banner, say `lines`, the first as the error, and close it FAILED with `status` as its detail."""
    emit.step_start("land", plan.argv("land"), step_description("land"))
    first, *rest = lines
    emit.note("land", f"ERROR: the land did not complete: {first}")
    for line in rest:
        emit.note("land", line)
    report.land_status = f"FAILED ({status})"
    report.step_seconds["land"] = time.monotonic() - started
    report.step_returncodes["land"] = 1
    _close_step(emit, report, "land", None, "FAILED")


class StepNotStarted(OSError):
    """A step's child that did not start: the `OSError` its spawn raised, re-raised before any banner opens (`_run_step`), so a caller can tell a child that never ran from an error after it started."""


def _do_land(
    report: CycleReport, *, spawn, emit: console.CycleConsole, registry: _ChildRegistry, plan: Plan
) -> dict | None:
    """Run the land as its own child (`ams-sweep land`, with the arguments `landing.land_argv` writes), which neither a Ctrl-C nor a signal to the cycle's group reaches, and which the registry waits for rather than signals. It is spawned holding the sweep binary's relink lock shared, as every spawn of the binary is (`sweep_binary.spawn_held`), so no build replaces the binary under the exec, and the lock goes once the land has started. A binary that is not the one its sources build (`land_binary_stale`) is rebuilt once first, saying so; one that does not build, or is still stale after the build, and a spawn that fails (`StepNotStarted`), fail the land step with the reason, nothing moved and no land started. Returns the report the land wrote when it landed, and None when it aborted or failed."""
    from engine.tools import sweep_binary

    started = time.monotonic()
    unmoved = "nothing moved; the next pass builds the corpus again and lands it"
    stale = land_binary_stale()
    if stale is not None:
        emit.note("land", "the sweep binary is not the one its sources build; rebuilding it before the land")
        # A build here is rare: the binary is stale at the land only when what it is built from changed after the pass built it, an edit made while the pass ran (`land_binary_stale`). It is `build_binary` itself, since `ensure_built` does nothing in a driver that has built once. The compile runs `blood_build.BUILD_WORKERS` workers beside gate:conform's sweep, which slows the sweep and changes none of its results.
        try:
            sweep_binary.build_binary()
        except (sweep_binary.SweepBuildError, sweep_binary.SweepRunError) as error:
            _land_not_run(
                emit,
                report,
                plan,
                started,
                "the sweep binary did not build",
                [*(str(error).splitlines() or [type(error).__name__]), unmoved],
            )
            return None
        stale = land_binary_stale()
        if stale is not None:
            _land_not_run(
                emit,
                report,
                plan,
                started,
                "the sweep binary is not the one its sources build",
                [stale, unmoved],
            )
            return None
    report.land_started = time.monotonic()
    try:
        result = spawn(
            "land",
            plan.argv("land"),
            emit=emit,
            registry=registry,
            stream=False,
            uninterruptible=True,
            spawn_lock=sweep_binary.spawn_held,
        )
    except StepNotStarted as error:
        report.land_started = None
        _land_not_run(
            emit,
            report,
            plan,
            started,
            "the land did not start",
            [f"the land did not start: {error}", "nothing moved"],
        )
        return None
    data = _land_report(plan)
    if result.returncode == 0 and data is not None and data.get("landed"):
        report.land = data
        report.land_status = land_detail(data)
        _close_step(emit, report, "land", result)
        return data
    reason = (data or {}).get("reason") or f"exit {result.returncode}"
    report.land_status = f"FAILED ({reason})"
    emit.note("land", f"ERROR: the land did not complete: {reason}")
    _close_step(emit, report, "land", result, "FAILED")
    return None


def _delete_discard(landed: dict | None) -> None:
    """Delete the tree a land swapped out and left for the pass (`--keep-discard`), once the open tabs have been told to move off it. A delete cut short leaves it under its discard name, which the next pass's `clear_next_corpus` deletes."""
    discard = (landed or {}).get("discard")
    if isinstance(discard, str) and discard:
        shutil.rmtree(discard, ignore_errors=True)


def _settle_interrupted_land(
    report: CycleReport, plan: Plan, emit: console.CycleConsole, served_before: str | None
) -> None:
    """Finish what a pass owes a land that a stop signal did not reach, once the registry has waited for it: record it on the report when it landed, so the summary reads it as run, tell the open tabs to move when the served corpus changed and no broadcast has gone out, and delete the tree it swapped out."""
    if report.land_started is None:
        return
    if report.land is None:
        data = _land_report(plan)
        if data is not None and data.get("landed"):
            report.land = data
            report.land_status = land_detail(data)
            report.step_seconds["land"] = time.monotonic() - report.land_started
            report.step_returncodes["land"] = 0
    if plan.broadcast and _served_generated_at() != served_before:
        _broadcast_review_reload(emit, "land", "corpus")
    _delete_discard(report.land)


def _do_corpus_build(
    report: CycleReport,
    *,
    spawn,
    emit: console.CycleConsole,
    registry: _ChildRegistry,
    corpus_dir: Path,
    argv: list[str] | None = None,
    skip: bool = False,
    skip_note: str = "",
) -> bool:
    """Rebuild the review corpus into `corpus_dir`, or reuse the one there when `skip` is set. Both paths read the totals from the corpus's manifest.json, whose unit and row totals the build checks against the shards it wrote, so the summary reports what the corpus on disk contains. A nonzero exit reads no totals, since the manifest beside it is the previous pass's."""
    if skip:
        if not _read_corpus_totals(report, corpus_dir):
            emit.note(
                "corpus-build",
                "ERROR: corpus-build skip: the manifest vanished mid-cycle; rerun with --fresh.",
            )
            return False
        emit.step_skipped("corpus-build", skip_note)
        return True
    result = spawn("corpus-build", argv, emit=emit, registry=registry, stream=False)
    if result.returncode != 0:
        emit.note("corpus-build", f"ERROR: review.build exited {result.returncode}.")
        _close_step(emit, report, "corpus-build", result)
        return False
    if not _read_corpus_totals(report, corpus_dir):
        emit.note("corpus-build", "ERROR: review.build exited 0 but left no readable manifest.json.")
        _close_step(emit, report, "corpus-build", result, "FAILED (no manifest)")
        return False
    _close_step(emit, report, "corpus-build", result)
    return True


def _gate_js_task(
    argv: list[str], spawn, emit: console.CycleConsole, registry: _ChildRegistry
) -> _StepResult:
    result = spawn("gate:js", argv, emit=emit, registry=registry, stream=False)
    _close_gate(emit, "gate:js", result)
    return result


MAKE_TEST_SELF_SKIP = "make test: SKIPPED —"
MAKE_TEST_SELF_SKIP_STATUS = "self-skipped (input closure unchanged since its last green run)"


def make_test_self_skipped(stdout: str) -> bool:
    """Return whether the font suite's wrapper skipped itself because its input closure was unchanged. The wrapper exits zero either way, so without this check the cycle would report that the suite ran on a pass that tested nothing there."""
    return any(line.startswith(MAKE_TEST_SELF_SKIP) for line in stdout.splitlines())


def _gate_make_test_task(
    argv: list[str], spawn, emit: console.CycleConsole, registry: _ChildRegistry
) -> _StepResult:
    result = spawn("gate:make-test", argv, emit=emit, registry=registry, stream=False)
    if result.returncode == 0 and make_test_self_skipped(result.stdout):
        emit.step_end("gate:make-test", result, "ok", MAKE_TEST_SELF_SKIP_STATUS)
    else:
        _close_gate(emit, "gate:make-test", result)
    return result


def _spawn_with_env(spawn, env: dict[str, str]):
    """Return a spawn callable that overlays `env` on one child's environment. Setting the variables in os.environ would pass them to every child this process spawns (run_build, the corpus build, the engine suite), so one gate's pytest width would also apply to the others' `-n auto` pools. The wrapper changes only the environment, never the argv, so the plan stays the only source of each child's command, and it passes any other keyword through. An `env` given to the callable it returns is laid over `env`, as gate:engine-contracts gives its RAM disk's `TMPDIR` (`_contracts_disk`)."""

    def spawn_with_env(name, argv, *, emit, registry, stream, **passthrough):
        overlay = {**env, **(passthrough.pop("env", None) or {})}
        return spawn(name, argv, emit=emit, registry=registry, stream=stream, env=overlay, **passthrough)

    return spawn_with_env


def _gate_conform_task(
    queue: bool,
    make_fut: Future | None,
    spawn,
    emit: console.CycleConsole,
    registry: _ChildRegistry,
    argv: list[str],
) -> CheckResult:
    """Run gate:conform, the exhaustive font-versus-settlement sweep over the fresh Senior-Regular.otf (`run_build --conform-only`), and return its result. Under the default overlap policy it starts as soon as it is submitted, once the build gate has passed, and runs beside whichever of gate:make-test and the engine suite the pass runs. When the heavy gates queue (`queue`: the queue policy, or a pass that runs gate:make-test with no build lane, `gates_queue`), it waits for gate:make-test, and the engine suite waits for it, so only one heavy pool runs at a time. The module docstring gives the reason the overlap policy is the default. The previous conform_summary.json is deleted just before the sweep starts, so the result can only come from this pass's sweep. A child that exited nonzero, or left no summary that parses to an object, is filed under the red it reported (`_reported_red`), such as its refusal of tables stamped from other sources, or of an answer whose summary, which the driver writes before it answers, says `pass`. One that reported none is filed red naming the file when it left one that does not parse (`_unreadable_summary_red`), and under `run_build_gates.evaluate_conform_gate`'s missing-summary red when it left none. A skipped gate never runs this task and leaves the file alone."""
    cycle_paths.CONFORM_SUMMARY.unlink(missing_ok=True)
    if queue:
        _await_gate_futures(make_fut)
    result = spawn("gate:conform", argv, emit=emit, registry=registry, stream=False)
    summary = _summary_object(cycle_paths.CONFORM_SUMMARY)
    reported = _reported_red(result.stdout, "conform") if summary is None or result.returncode != 0 else None
    if reported is not None:
        gate = reported
    elif summary is not None:
        gate = run_build_gates.evaluate_conform_gate(summary)
    else:
        gate = (
            _unreadable_summary_red("conform", [cycle_paths.CONFORM_SUMMARY])
            if cycle_paths.CONFORM_SUMMARY.exists()
            else run_build_gates.evaluate_conform_gate(None)
        )
    if result.returncode != 0 and not gate.failures:
        # A sweep whose summary passed but whose process exited nonzero stopped somewhere the summary does not describe, so the exit code overrides the summary's outcome.
        gate = CheckResult(
            check="conform",
            outcome="red",
            status=f"FAILED (exit {result.returncode})",
            failures=[f"conform gate: exited {result.returncode} despite a passing summary"],
            failed_ids=[],
        )
    _close_gate(emit, "gate:conform", result, gate)
    return gate


def _await_gate_futures(*futures: Future | None) -> None:
    """Wait until each given gate has finished, however it finished. A gate that raised is reported when `_join_gates` collects it, and the waiting gate still runs."""
    for fut in futures:
        if fut is not None:
            try:
                fut.result()
            except Exception:
                pass


# Where a red gate:engine-contracts on the RAM disk has its pytest directories copied; `make test-engine` keeps its own in `engine_gate.KEPT_PYTEST`.
CONTRACTS_KEPT_PYTEST = ROOT / "tmp" / "cycle-engine-pytest"


def _contracts_disk(
    say: blood_scratch.Say,
) -> contextlib.AbstractContextManager[blood_scratch.RamDisk | None]:
    """The RAM disk gate:engine-contracts runs the suite on, on Darwin (`blood_scratch.child_ram_disk` of `blood_scratch.ENGINE_SUITE`), or none when `cycle_paths.ENGINE_RAM_DISK_ENABLED` switches it off."""
    if not cycle_paths.ENGINE_RAM_DISK_ENABLED:
        return contextlib.nullcontext(None)
    return blood_scratch.child_ram_disk(blood_scratch.ENGINE_SUITE, say)


def _gate_contracts_task(
    queue: bool,
    conform_fut: Future | None,
    make_fut: Future | None,
    spawn,
    emit: console.CycleConsole,
    registry: _ChildRegistry,
    argv: list[str],
    force: bool = False,
    record: bool = False,
) -> CheckResult:
    """Run gate:engine-contracts, the engine suite (every test under engine/, none of which reads a live build artifact), and return its result. Because it reads no build output, it is submitted right after gate:conform, once the build gate has passed, and runs beside the corpus build at the width `contracts_pool_width` sets on its environment: the cores the build's process leaves free, less gate:make-test's pool on a pass that runs that gate while the heavy gates overlap. Under the overlap policy it shares those cores with gate:conform's sweep. When the heavy gates queue (`queue`: the queue policy, or a pass that runs gate:make-test with no build lane, `gates_queue`), it also waits for gate:make-test and gate:conform, so only one heavy gate pool runs at a time.

    On Darwin the suite runs with `TMPDIR` on a RAM disk the gate attaches once it knows the suite runs, in this thread, and ejects once the suite's child is reaped (`_contracts_disk`); a red run that no stop ended has its pytest directories copied to `CONTRACTS_KEPT_PYTEST` first (`blood_scratch.keep_failed_run`).
    """
    if queue:
        _await_gate_futures(conform_fut, make_fut)
    run = contracts.prepare_run(ROOT, force)
    if run.skippable:
        emit.step_skipped("gate:engine-contracts", "input closure unchanged since its last green run")
        return CheckResult(
            check="engine-contracts",
            outcome="skipped",
            status="skipped (input closure unchanged since its last green run)",
            failures=[],
            failed_ids=[],
        )
    emit.note("gate:engine-contracts", run.selection.describe())
    contracts.start_run(run)
    say = functools.partial(emit.note, "gate:engine-contracts")
    with _contracts_disk(say) as disk:
        on_disk = {} if disk is None else {"env": {"TMPDIR": f"{disk.mount}/"}}
        try:
            result = spawn(
                "gate:engine-contracts", argv, emit=emit, registry=registry, stream=False, **on_disk
            )
        except Exception:
            if record:
                contracts.finish_run(ROOT, run, False)
            raise
        gate = classify_engine_suite_output(result.stdout, result.returncode, "engine-contracts")
        if disk is not None and not gate.ok and not registry.closed:
            blood_scratch.keep_failed_run(
                disk, CONTRACTS_KEPT_PYTEST, f"{result.stdout}\n{result.stderr}", say
            )
    if record:
        finished = contracts.finish_run(ROOT, run, gate.ok)
        if finished.status == "drifted":
            emit.note(
                "gate:engine-contracts",
                "gate:engine-contracts green, but its input closure changed while the cycle ran — green not recorded",
            )
        elif finished.status == "unavailable":
            emit.note(
                "gate:engine-contracts", "closure fingerprint unavailable without git — green not recorded"
            )
    _close_gate(emit, "gate:engine-contracts", result, gate)
    return gate


def _gate_result(fut: Future, name: str, failures: list[str]):
    try:
        return fut.result()
    except Exception as exc:
        failures.append(f"{name} raised: {exc!r}")
        return None


def _rc_result(check: str, returncode: int, failure: str) -> CheckResult:
    """Return the result for a gate evaluated by its exit code alone, with the summary's status strings. It names no failed ids because neither suite's output is parsed."""
    return CheckResult(
        check=check,
        outcome="green" if returncode == 0 else "red",
        status="green" if returncode == 0 else f"FAILED (exit {returncode})",
        failures=[] if returncode == 0 else [failure],
        failed_ids=[],
    )


def _join_contracts(
    report: CycleReport,
    failures: list[str],
    fut: Future,
    emit: console.CycleConsole,
    timings: CycleTimings | None = None,
) -> None:
    """Record the contracts outcome and its timings check. A task that raised records no check line, because the exception is a failure of the thread pool, not a suite result."""
    gate = _gate_result(fut, "gate:engine-contracts", failures)
    if gate is None:
        status, green = "FAILED (exception)", False
    else:
        status, green = gate.status, None if gate.outcome == "skipped" else gate.ok
        report.contracts_proven = gate.outcome == "skipped"
        for test_id in gate.failed_ids:
            emit.note("gate:engine-contracts", f"hard engine-suite failure (contracts): {test_id}")
        failures.extend(gate.failures)
        if timings is not None:
            timings.record_check(gate)
    report.gate_contracts, report.gate_contracts_green = status, green


def _join_gates(
    report: CycleReport,
    failures: list[str],
    js_fut: Future | None,
    contracts_fut: Future | None,
    conform_fut: Future | None,
    make_fut: Future | None,
    emit: console.CycleConsole,
    timings: CycleTimings | None = None,
) -> None:
    """Record every gate that ran in the report, and each gate's check result in the timings journal. The JS suite and `make test` are evaluated by exit code alone, so `_rc_result` builds their results here. gate:make-test's wrapper records no check line when CYCLE_RUN_ENV is set, so the line recorded here is the only one for it."""
    if js_fut is not None:
        js = _gate_result(js_fut, "gate:js", failures)
        if js is None:
            report.gate_js = "FAILED (exception)"
            report.gate_js_green = False
        else:
            gate = _rc_result("js", js.returncode, "JS suite failed")
            report.gate_js_green = gate.ok
            report.gate_js = gate.status
            failures.extend(gate.failures)
            if timings is not None:
                timings.record_check(gate)
    if contracts_fut is not None:
        _join_contracts(report, failures, contracts_fut, emit, timings)
    if conform_fut is not None:
        conform = _gate_result(conform_fut, "gate:conform", failures)
        if conform is None:
            report.gate_conform = "FAILED (exception)"
            report.gate_conform_green = False
        else:
            report.gate_conform = conform.status
            report.gate_conform_green = not conform.failures
            failures.extend(conform.failures)
            if timings is not None:
                timings.record_check(conform)
    if make_fut is not None:
        make = _gate_result(make_fut, "gate:make-test", failures)
        if make is None:
            report.gate_make_test = "FAILED (exception)"
            report.gate_make_test_green = False
        else:
            gate = _rc_result("make-test", make.returncode, "make test failed")
            report.gate_make_test_green = gate.ok
            report.gate_make_test = (
                MAKE_TEST_SELF_SKIP_STATUS if gate.ok and make_test_self_skipped(make.stdout) else gate.status
            )
            failures.extend(gate.failures)
            if timings is not None:
                timings.record_check(gate)


def _record_conform_green(
    report: CycleReport, plan: Plan, key: str | None, emit: console.CycleConsole
) -> None:
    """Publish the joined conformance result against the key captured after run_build. A passing sweep records only while its key still matches, and a failure clears only a record for that key. Over a build whose behavior-class sidecar does not read, `key` is None (`skip_keys.conform_skip_fingerprint`): a passing sweep then records nothing, and a failure clears whatever green is there (`green_record.settle_green`). The contracts task finalizes its own input snapshot through the shared contracts lifecycle."""
    if plan.record_greens and report.gate_conform_green is not None:
        settled = settle_green(
            cycle_paths.CONFORM_GREEN,
            key,
            report.gate_conform_green,
            lambda: skip_keys.conform_skip_fingerprint(ROOT, plan.conform_max_length),
            files_of=lambda: skip_keys.conform_skip_files(ROOT, plan.conform_max_length),
        )
        if report.gate_conform_green and not settled:
            why = (
                f"the build left no {skip_keys.BEHAVIOR_CLASSES.name} that reads to key it on"
                if key is None
                else "its inputs changed while the cycle ran"
            )
            emit.note("gate:conform", f"gate:conform green, but {why} — green not recorded")


def _timed_spawn(spawn, report: CycleReport):
    """Wrap `spawn` so each child's wall-clock time, exit status and write-meter window (`written_bytes`, which `CycleTimings.wrap_spawn` sets, and whether another step's window overlapped it) are recorded on the report under its plan step, for the summary table's time, outcome and written columns. The name goes through STEP_ALIASES, so `run_build --kern-only` fills the build's row. It is a wrapper, not part of `_run_step`, because the tests drive the cycle with their own spawn callables and the table must be filled for them too."""

    def recorded(name: str, argv, *, emit, registry, stream, **passthrough):
        result = spawn(name, argv, emit=emit, registry=registry, stream=stream, **passthrough)
        step = STEP_ALIASES.get(name, name)
        report.step_seconds[step] = result.elapsed
        report.step_returncodes[step] = result.returncode
        written = getattr(result, "written_bytes", None)
        if written is not None:
            report.step_written[step] = (written, bool(getattr(result, "written_overlap", ())))
        return result

    return recorded


def _run_cycle(
    plan: Plan,
    report: CycleReport,
    emit: console.CycleConsole,
    registry: _ChildRegistry,
    spawn=_run_step,
    timings: CycleTimings | None = None,
) -> int:
    if timings is not None:
        spawn = timings.wrap_spawn(spawn)
    spawn = _timed_spawn(spawn, report)
    pool = ThreadPoolExecutor(max_workers=_GATE_POOL_WORKERS)
    failures: list[str] = []
    served_before: str | None = None
    try:
        js_fut = (
            None
            if plan.skip_gates
            else pool.submit(_gate_js_task, plan.argv("gate:js"), spawn, emit, registry)
        )
        make_fut: Future | None = None
        contracts_fut: Future | None = None
        conform_fut: Future | None = None
        conform_key: str | None = None
        if plan.skip_gates:
            emit.step_skipped("gates", "--skip-gates")
        if not plan.skip_gates and plan.skip_conform:
            report.gate_conform = f"skipped ({plan.conform_note or '--skip-conform'})"
            emit.step_skipped("gate:conform", plan.conform_note or "--skip-conform")
        if not plan.skip_gates and plan.skip_contracts:
            report.gate_contracts = f"skipped ({plan.contracts_note})"
            emit.step_skipped("gate:engine-contracts", plan.contracts_note)
        if not plan.skip_gates and plan.skip_make_test:
            report.gate_make_test = f"skipped ({plan.make_test_note})"
            emit.step_skipped("gate:make-test", plan.make_test_note)

        gate = _do_run_build(
            report,
            spawn=spawn,
            emit=emit,
            registry=registry,
            argv=None if plan.skip_run_build else plan.argv("build"),
            skip=plan.skip_run_build,
            skip_note=plan.run_build_note,
            kern_only=plan.rerun_kern_only,
            record=plan.record_greens,
            fingerprint=plan.run_build_fingerprint,
            timings=timings,
        )
        # The snapshot of the build run_build has just left, before any gate but gate:js and the corpus build start (`install_accepted_snapshot`). A red build is refused before any take (`accept.built_refusal`), and the pass remakes the snapshot here instead. A pass that remakes here, or whose install or remake raises, leaves its writes out of every write class (`CycleTimings.unclass_writes`), since the remake's would be most of them. Such an exception is noted, and the pass goes on against whatever snapshot is current, which the readiness checklist reports.
        if plan.snapshot_install is not None:
            try:
                remade = install_built_snapshot(
                    plan.snapshot_install.digest,
                    plan.snapshot_install.commit,
                    functools.partial(emit.note, "build"),
                )
            except Exception as error:
                remade = True
                emit.note(
                    "build",
                    f"The accepted snapshot is not installed ({error!r}), so the pass goes on without it.",
                )
            if remade and timings is not None:
                timings.unclass_writes()
        if gate is None or not gate.ok:
            failures.extend(_run_build_reasons(gate))
            report.run_build_failed = True
            if plan.skip_gates or not plan.skip_contracts:
                report.gate_contracts = "not run (build gate failed)"
                emit.step_not_run("gate:engine-contracts", "build gate failed")
            if not plan.skip_gates and not plan.skip_conform:
                report.gate_conform = "not run (build gate failed)"
                emit.step_not_run("gate:conform", "build gate failed")
            if not plan.skip_gates and not plan.skip_make_test:
                report.gate_make_test = "not run (build gate failed)"
                emit.step_not_run("gate:make-test", "build gate failed")
            _join_gates(report, failures, js_fut, None, None, None, emit, timings)
            return _finish(report, failures, plan, timings, emit)

        # The font suite checks the data-expect pins against the built Senior, which its session copies from the build run_build has just left, so it starts here and not at t=0.
        if not (plan.skip_gates or plan.skip_make_test):
            make_fut = pool.submit(
                _gate_make_test_task,
                plan.argv("gate:make-test"),
                _spawn_with_env(spawn, {"PYTEST_XDIST_AUTO_NUM_WORKERS": str(plan.make_test_workers)}),
                emit,
                registry,
            )

        if not plan.skip_gates and not plan.skip_conform:
            current_conform_key = skip_keys.conform_skip_fingerprint(ROOT, plan.conform_max_length)
            green = None if plan.fresh else read_green_record(cycle_paths.CONFORM_GREEN)
            if green is not None and green["fingerprint"] == current_conform_key:
                report.conform_proven = True
                report.gate_conform = f"skipped ({CONFORM_SKIP_NOTE})"
                emit.step_skipped(
                    "gate:conform",
                    f"SKIPPED after run_build — {CONFORM_SKIP_NOTE}. The lookup this pass emits asks HarfBuzz for no shape its last green sweep did not shape, and run_build's string replay has held the tables to the engine over every swept text.",
                )
            else:
                if plan.record_greens:
                    conform_key = current_conform_key
                conform_fut = pool.submit(
                    _gate_conform_task,
                    plan.gates_queue,
                    make_fut,
                    spawn,
                    emit,
                    registry,
                    plan.argv("gate:conform"),
                )

        if not plan.skip_gates and (not plan.skip_contracts or plan.contracts_run is not None):
            contracts_fut = pool.submit(
                _gate_contracts_task,
                plan.gates_queue,
                conform_fut,
                make_fut,
                _spawn_with_env(
                    spawn,
                    {
                        **WHOLE_SUITE_ENV,
                        **({"AMS_RUN_PYRIGHT": "1"} if plan.contracts_type_check() else {}),
                        "PYTEST_XDIST_AUTO_NUM_WORKERS": str(plan.contracts_workers),
                    },
                ),
                emit,
                registry,
                contracts_argv() if plan.skip_contracts else plan.argv("gate:engine-contracts"),
                plan.fresh,
                plan.record_greens,
            )

        def stop_here(failure: str) -> int:
            failures.append(failure)
            _join_gates(report, failures, js_fut, contracts_fut, conform_fut, make_fut, emit, timings)
            _record_conform_green(report, plan, conform_key, emit)
            return _finish(report, failures, plan, timings, emit)

        served_before = _served_generated_at()
        if plan.next_corpus is not None:
            # The table-diff build starts from an empty directory.
            shutil.rmtree(plan.next_corpus, ignore_errors=True)

        if plan.runs("assets-refresh") and not _do_assets_refresh(
            report, spawn=spawn, emit=emit, registry=registry, plan=plan
        ):
            return stop_here("assets refresh failed")

        if not _do_corpus_build(
            report,
            spawn=spawn,
            emit=emit,
            registry=registry,
            corpus_dir=plan.next_corpus or REVIEW_OUT,
            argv=None if plan.skip_corpus else plan.argv("corpus-build"),
            skip=plan.skip_corpus,
            skip_note=plan.corpus_note,
        ):
            return stop_here("corpus rebuild failed")

        landed: dict | None = None
        if plan.runs("land"):
            landed = _do_land(report, spawn=spawn, emit=emit, registry=registry, plan=plan)
            if landed is None:
                failures.append("land failed")
        if plan.broadcast and _served_generated_at() != served_before:
            _broadcast_review_reload(emit, "land" if plan.runs("land") else "corpus-build", "corpus")
            served_before = _served_generated_at()
        _delete_discard(landed)

        _join_gates(report, failures, js_fut, contracts_fut, conform_fut, make_fut, emit, timings)
        _record_conform_green(report, plan, conform_key, emit)
        return _finish(report, failures, plan, timings, emit)
    except KeyboardInterrupt as stop:
        if registry.waits_for_uninterruptible():
            emit.note(
                "land",
                "waiting for the land to finish: it moves the corpus and the verdict store together and is never stopped halfway",
            )
        registry.terminate_all()
        pool.shutdown(wait=False, cancel_futures=True)
        _settle_interrupted_land(report, plan, emit, served_before)
        report.interrupted = True
        signum = stop.signum if isinstance(stop, CycleStopped) else signal.SIGINT
        return _finish_interrupted(
            report, failures, registry.killed_count, plan, timings, emit, signum=signum
        )
    finally:
        pool.shutdown(wait=True)


def _deep_sweep_report(root: Path = ROOT) -> tuple[str, str]:
    """Return `skip_keys.deep_sweep_status`, or `unknown` with the error when its record cannot be read. The deep sweep runs outside the cycle, which only reports it, so a read error must not fail the pass."""
    try:
        return skip_keys.deep_sweep_status(root)
    except Exception as exc:
        return "unknown", f"could not be read ({exc!r})"


def _deep_replay_report(root: Path | None = None) -> tuple[str, str]:
    """Return `skip_keys.deep_replay_status`, or `unknown` with the error, as `_deep_sweep_report` does."""
    try:
        return skip_keys.deep_replay_status(root)
    except Exception as exc:
        return "unknown", f"could not be read ({exc!r})"


_GATE_STATUS_FIELDS = {
    "gate:js": "gate_js",
    "gate:engine-contracts": "gate_contracts",
    "gate:conform": "gate_conform",
    "gate:make-test": "gate_make_test",
}


def step_detail(report: CycleReport, name: str) -> str:
    """Return one step's detail for the summary table and the step's closing line, or the empty string when the step has nothing to report.

    `summary_rows` drops the detail on a `skipped` or `not run` row, because the report can still hold the previous build's numbers for a step this pass did not run. A gate's detail is the status string its evaluator wrote (the report field `_GATE_STATUS_FIELDS` names), with a plain "green" dropped because the outcome column already says it.
    """

    def count(value: int | None) -> str:
        return "" if value is None else console.fmt_count(value)

    def prose(value: str) -> str:
        return "" if value.startswith(("skipped", "not run")) else value

    if name == "build":
        if report.pins_pass is None:
            return ""
        return "pins pass" if report.pins_pass else "PINS FAILED"
    if name == "corpus-build":
        parts = []
        if report.corpus_units is not None:
            parts.append(f"{count(report.corpus_units)} units")
        if report.corpus_rows is not None:
            parts.append(f"{count(report.corpus_rows)} rows")
        return ", ".join(parts)
    if name == "assets-refresh":
        return prose(report.assets_status)
    if name == "land":
        return prose(report.land_status)
    if name == "retention":
        return report.retention_detail
    status = _GATE_STATUS_FIELDS.get(name)
    if status is not None:
        shown = prose(str(getattr(report, status)))
        return "" if shown == "green" else shown
    return ""


def _detail_beside(outcome: str, detail: str) -> str:
    """Return `detail` with the leading `outcome` word removed, so `FAILED (exit 1)` beside the outcome `FAILED` becomes `exit 1`. Returns the empty string when the detail only repeats the outcome."""
    if not detail or detail == outcome:
        return ""
    if detail.startswith(outcome):
        rest = detail[len(outcome) :].strip()
        return rest[1:-1].strip() if rest.startswith("(") and rest.endswith(")") else rest
    return detail


def _close_step(
    emit: console.CycleConsole,
    report: CycleReport,
    name: str,
    result: _StepResult | None,
    outcome: str | None = None,
) -> None:
    """Print a spawned step's closing line with its detail. `outcome` defaults to one derived from the child's exit status; callers that decide it otherwise pass their own (run_build decides from its summaries)."""
    if outcome is None:
        outcome = "ok" if result is None or result.returncode == 0 else f"FAILED (exit {result.returncode})"
    detail = step_detail(report, STEP_ALIASES.get(name, name))
    emit.step_end(name, result, outcome, _detail_beside(outcome, detail))


def _close_gate(
    emit: console.CycleConsole, name: str, result: _StepResult, gate: CheckResult | None = None
) -> None:
    """Print a gate's closing line from the result its task just reached, or from the exit status when there is no result. `_close_step` would read the report, which `_join_gates` fills in only later, so at this point it still says the gate has not run. A plain green status is dropped from the detail, as in the table."""
    if gate is None:
        status = "green" if result.returncode == 0 else f"FAILED (exit {result.returncode})"
        passed = result.returncode == 0
    else:
        status, passed = gate.status, gate.ok
    outcome = "ok" if passed else "FAILED"
    emit.step_end(name, result, outcome, _detail_beside(outcome, "" if status == "green" else status))


def _step_outcome(report: CycleReport, plan: Plan, step: Step, *, retention_ran: bool) -> str:
    """Return the table's outcome for one step: `ok`, `FAILED`, `skipped`, or `not run`. The detail column carries anything more, and the plan block says why a step did not run.

    A gate's outcome comes from its status string. Any other step that ran takes its outcome from run_build's failure flag or the child's exit code, since having a recorded time only shows that it ran.

    Retention runs inside `_finish`, so it reads `not run` when an upstream failure ended the pass before retention, or a stop signal ended it before retention finished. It reads `FAILED` when retention raised, which `_finish` records in `retention_outcome`; the pass verdict stays green. A stop signal that lands after retention finished leaves the row reading as retention ended (`ok` or `FAILED`), because `_finish_interrupted` reads the same field. It reads `skipped` only when the plan ruled it out (`--keep-history` or a first run).
    """
    status = _GATE_STATUS_FIELDS.get(step.name)
    if status is not None:
        prose = str(getattr(report, status))
        if prose.startswith("not run"):
            return "not run"
        if prose.startswith("skipped"):
            return "skipped"
        if prose.startswith("self-skipped"):
            return "ok"
        return "ok" if prose == "green" or prose.startswith("green ") else "FAILED"
    if step.name == "retention":
        if retention_ran:
            return "ok"
        if report.retention_outcome == "FAILED":
            return "FAILED"
        return "skipped" if step.skipped else "not run"
    if step.skipped:
        return "skipped"
    if step.name == "build" and report.run_build_failed:
        return "FAILED"
    returncode = report.step_returncodes.get(step.name)
    if returncode:
        return "FAILED"
    return "ok" if step.name in report.step_seconds else "not run"


def summary_rows(report: CycleReport, plan: Plan, *, retention_ran: bool) -> list[console.SummaryRow]:
    """Return one summary-table row per planned step. A step that did not run gets no detail, because the report can still hold the previous build's counts for it (a skipped run_build's pin outcome, a skipped corpus build's totals)."""
    rows: list[console.SummaryRow] = []
    for step in plan.steps:
        outcome = _step_outcome(report, plan, step, retention_ran=retention_ran)
        ran = outcome not in ("skipped", "not run")
        written, overlapped = report.step_written.get(step.name, (None, False))
        rows.append(
            console.SummaryRow(
                number=None,
                name=step.name,
                outcome=outcome,
                detail=_detail_beside(outcome, step_detail(report, step.name)) if ran else "",
                seconds=report.step_seconds.get(step.name),
                written=written,
                overlapped=overlapped,
            )
        )
    return rows


def summary_cycle_lines(
    report: CycleReport, plan: Plan, retention_lines: list[str], diff_line: str | None = None
) -> list[str]:
    """Return the summary lines below the table: the table-diff corpus's unaccepted changes (`diff_line`, `verdict_ready.diff_summary_line`, which a green pass's `readiness_block` gives), what the pass wrote, the deep sweep and deep replay status, the output paths, and what retention pruned."""
    deep_status, deep_note = _deep_sweep_report()
    replay_status, replay_note = _deep_replay_report()
    lines = []
    if diff_line is not None:
        lines.append(f"  review diff      : {diff_line.removeprefix('review diff: ')}")
    lines += [
        *written_lines(report.written),
        f"  deep sweep       : {deep_status} ({deep_note})",
        f"  deep replay      : {replay_status} ({replay_note})",
        "  run_build summaries :",
        *(f"      {path}" for path in cycle_paths.BUILD_SUMMARY_FILES.values()),
        f"      {cycle_paths.CONFORM_SUMMARY}",
    ]
    if plan.log_dir is not None:
        lines.append(f"  logs             : {plan.log_dir}")
    if retention_lines:
        lines.extend(["", *retention_lines])
    return lines


def written_lines(writes: PassWrites | None) -> list[str]:
    """Return the summary's lines on what the pass wrote, nothing for a pass without a meter (`timings` None, as in the driver's tests). One line gives the write meter's figure and its basis, the review server's own writes, the device's and swap's machine-wide counts, and the pass's write class with its ceiling on this host, which an unclassified pass never has. A `rewritten whole: <output>` line follows for each output held as a base and segments that the pass rewrote whole outside a fold or an alphabet change (the `outputs` block's `rewritten`, `cycle_timings.sum_output_counts`), a finding to explain, and a last line when the pass wrote more than its class's ceiling. A pass that lost its first or last reading says so instead."""
    if writes is None:
        return []
    block = writes.block
    if block is None:
        return [
            "  written          : not measured (the write meter's first or last reading failed; see the [warn] line)"
        ]
    total = console.fmt_bytes(block.get("bytes")) or "unread"
    basis = block.get("basis")
    if basis == "own":
        parts = [f"{total} (the pass's own coalition)"]
    elif basis == "shared":
        others = console.fmt_bytes(block.get("outsiders_bytes")) or "0 B"
        parts = [
            f"{total} at most (the shared coalition, less the {others} other processes wrote, with {block.get('outsiders_unread')} processes' writes unread)"
        ]
    else:
        parts = [f"{total} (the device's machine-wide count, since the coalition read failed)"]
    server = block.get("review_server_bytes")
    if server is not None:
        parts.append(f"review server {console.fmt_bytes(server)}")
    device, swap = block.get("device_bytes"), block.get("swap_bytes")
    if device is not None or swap is not None:
        parts.append(
            f"machine-wide, the device took {console.fmt_bytes(device) or 'unread'} and swap {console.fmt_bytes(swap) or 'unread'}"
        )
    named = writes.write_class or UNCLASSIFIED
    if writes.ceiling is not None:
        ceiling = f"ceiling {console.fmt_bytes(writes.ceiling)}"
    else:
        ceiling = "no ceiling" if writes.write_class is None else "no ceiling yet"
    parts.append(f"class {named}, {ceiling}")
    lines = [f"  written          : {'; '.join(parts)}"]
    outputs = block.get("outputs")
    for output in outputs.get("rewritten", ()) if isinstance(outputs, dict) else ():
        lines.append(f"  rewritten whole: {output}")
    if writes.over:
        lines.append(
            f"  write ceiling    : OVER, {total} against the {named} class's {console.fmt_bytes(writes.ceiling)} (make cycle-timings ARGS='--writes')"
        )
    return lines


def _as_str(value: object | None) -> str | None:
    return None if value is None else str(value)


def _gate_entry(status: str, green: bool | None, skip: str | None = None) -> dict:
    """Return a gate's cycle-summary entry. `green` is the result the gate recorded when it was joined, True only when it ran in this pass and passed; a gate that was never joined passes None and is written as False. `status` is prose for people and is not parsed for greenness.

    `skip` says why the gate did not run, and the readiness check's gates row (`engine/sweep-blood/review_status.blood`) reads it: "proved" means a matching green record already showed this content passing, and "forced" means a flag suppressed the gate. Both kinds of status string start with "skipped", so the status alone cannot tell them apart.
    """
    return {"status": status, "green": green is True, "skip": skip}


def _skip_kind(*, proved: bool, forced: bool = False) -> str | None:
    """Return "proved", "forced", or None. "proved" wins when both are set, which happens when `main` auto-skips gate:conform on a green record: the plan then has `skip_conform` and `conform_proven` both True."""
    if proved:
        return "proved"
    if forced:
        return "forced"
    return None


def _corpus_block(corpus_dir: Path) -> dict:
    block: dict = {"dir": str(corpus_dir), "generated_at": None, "inputs_fingerprint": None}
    try:
        manifest = json.loads((corpus_dir / "manifest.json").read_text())
        block["generated_at"] = manifest.get("generated_at")
        block["inputs_fingerprint"] = manifest.get("inputs_fingerprint")
    except Exception:
        pass
    return block


def cycle_summary_payload(report: CycleReport, failures: list[str], plan: Plan, exit_kind: str) -> dict:
    deep_status, deep_note = _deep_sweep_report()
    replay_status, replay_note = _deep_replay_report()
    return {
        "format": "ams-cycle-summary/1",
        "finished_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "exit": exit_kind,
        "failures": list(failures),
        "gates": {
            "js": _gate_entry(report.gate_js, report.gate_js_green),
            "engine_contracts": _gate_entry(
                report.gate_contracts,
                report.gate_contracts_green,
                _skip_kind(
                    proved=report.contracts_proven
                    or (plan.skip_contracts and report.gate_contracts_green is None)
                ),
            ),
            "conform": _gate_entry(
                report.gate_conform,
                report.gate_conform_green,
                _skip_kind(proved=plan.conform_proven or report.conform_proven, forced=plan.skip_conform),
            ),
            "make_test": _gate_entry(
                report.gate_make_test,
                report.gate_make_test_green,
                _skip_kind(proved=plan.skip_make_test),
            ),
        },
        "deep_sweep": {"status": deep_status, "note": deep_note},
        "deep_replay": {"status": replay_status, "note": replay_note},
        "make_test_fingerprint": (
            plan.make_test_fingerprint if report.gate_make_test_green is True or plan.skip_make_test else None
        ),
        "pins_pass": report.pins_pass,
        "corpus_units": report.corpus_units,
        "corpus_rows": report.corpus_rows,
        "corpus_batches": report.corpus_batches,
        "assets_status": report.assets_status,
        "land_status": report.land_status,
        "land": report.land,
        "log_dir": _as_str(plan.log_dir),
        "interrupted": report.interrupted,
        "plan": {
            "conform_max_length": plan.conform_max_length,
            "kernel_threads": None if _no_fanout(plan) else plan.kernel_threads,
            "replay_threads": None if _no_fanout(plan) else plan.replay_threads,
            "make_test_workers": plan.make_test_workers if plan.runs("gate:make-test") else None,
            "contracts_workers": (
                plan.contracts_workers
                if report.gate_contracts_green is not None
                or (plan.runs("gate:engine-contracts") and not report.contracts_proven)
                else None
            ),
            "conform_jobs": (
                plan.conform_jobs if plan.runs("gate:conform") and not report.conform_proven else None
            ),
            "pool_policy": plan.pool_policy,
            "skip_gates": plan.skip_gates,
            "skip_conform": plan.skip_conform,
            "skip_run_build": plan.skip_run_build,
            "rerun_kern_only": plan.rerun_kern_only,
            "skip_corpus": plan.skip_corpus,
            "refresh_assets": plan.refresh_assets,
            "next_corpus": _as_str(plan.next_corpus),
            "land": plan.land,
            "skip_contracts": report.contracts_proven
            or (plan.skip_contracts and report.gate_contracts_green is None),
            "first_run": plan.first_run,
            "short_id": plan.short_id,
        },
        "argv": list(sys.argv),
        "corpus": _corpus_block(REVIEW_OUT),
    }


def write_cycle_summary(payload: dict) -> None:
    target = cycle_paths.CYCLE_SUMMARY
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(target.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2) + "\n")
    os.replace(tmp, target)


def _emit_cycle_summary(
    report: CycleReport,
    failures: list[str],
    plan: Plan,
    exit_kind: str,
    timings: CycleTimings | None = None,
) -> None:
    payload = cycle_summary_payload(report, failures, plan, exit_kind)
    try:
        write_cycle_summary(payload)
    except Exception as exc:
        print(f"warning: failed to write {cycle_paths.CYCLE_SUMMARY}: {exc!r}", file=sys.stderr)
    if timings is not None:
        report.written = timings.finish(payload)


def _preflight(*, can_keep_running: bool = False, probe: ServerProbe | None = None) -> bool:
    """Decide what happens to a listening review server before the pass, and return whether the pass may run. A server from this checkout that speaks the land protocol with the working tree's code keeps running through every pass, and one running other code is restarted on the tree's code first (`restart_review_server`) when the pass writes under it, and otherwise keeps running. A server serving another checkout is left alone. A listener that gave no /capabilities answer (`unanswered`) is never stopped: a pass that writes nothing under it runs beside it, and any other refuses, since it cannot tell a stalled current server from a process that is not a review server. `can_keep_running` says whether the pass writes nothing under the server: neither the corpus's units and stamp, which the land swaps, nor the verdict store the app saves into, which only the land writes. That is a pass that builds no corpus, an assets refresh included, which rewrites no shard and leaves `generated_at` unchanged. `probe` is `probe_server`'s answer when the caller already has it."""
    if probe is None:
        probe = probe_server()
    if probe.kind == "none":
        return True
    if probe.kind == "current":
        print(
            "The review server keeps running: it lands this pass's corpus and verdict store with it, and the open tabs move onto them by themselves."
        )
        return True
    if probe.kind == "foreign":
        print(
            f"A review server for another checkout ({probe.root}) is listening on 127.0.0.1:{REVIEW_PORT}; this pass leaves it alone and sends its tabs nothing."
        )
        return True
    if probe.kind == "unanswered":
        if can_keep_running:
            print(
                f"What listens on 127.0.0.1:{REVIEW_PORT} keeps running: it gave no /capabilities answer, and this pass {SERVER_KEEPS_RUNNING_NOTE}."
            )
            return True
        print("=" * 68)
        print(
            f"REFUSING TO RUN: something listens on 127.0.0.1:{REVIEW_PORT} but gave no /capabilities answer "
            f"in {CAPABILITIES_ATTEMPTS} tries, so this pass cannot tell whether it may keep running and "
            "stops nothing."
        )
        print(
            "Re-run once it answers: a review server busy with a long request answers again within seconds. "
            "A process that is not a review server never answers: stop it."
        )
        print("=" * 68)
        return False
    assert probe.kind == "stale", probe.kind
    if can_keep_running:
        print(
            f"The review server runs older code than this checkout and keeps running: this pass {SERVER_KEEPS_RUNNING_NOTE}. The next pass that writes under it restarts it on this tree's code."
        )
        return True
    print("The review server runs older code than this checkout; restarting it on this tree's code.")
    if restart_review_server():
        print("The review server is back on this tree's code and keeps running through the pass.")
        return True
    print("=" * 68)
    print(
        f"REFUSING TO RUN: the review server on 127.0.0.1:{REVIEW_PORT} did not come back on this "
        f"tree's code within {SERVER_START_TIMEOUT:.0f}s (log: tmp/review-serve.log)."
    )
    print("Start it by hand (make review-serve) and re-run.")
    print("=" * 68)
    return False


# The plan steps that can each run for minutes, a full run_build among them but not a kern-only rebuild, which takes seconds (`make cycle-timings ARGS='--by-step'` reports each step's cost on each machine).
HEAVY_STEPS = ("build", "corpus-build", "gate:make-test", "gate:conform", "gate:engine-contracts")


def heavy_stages(plan: Plan | None) -> list[str]:
    """Return the stages of a pass that can each run for minutes: the plan's `HEAVY_STEPS` that it runs or decides only after run_build, with the accepted snapshot's install after run_build when the plan holds one (`Plan.snapshot_install`), or, before a plan is resolved, the accepted snapshot's install when the pass lacks that snapshot (`install_accepted_snapshot`), named by the route it takes (`ROUTE_STAGES`, `snapshot_route`), since every route can end in the remake, a whole table build. Whether the pass lacks the snapshot is judged from the current snapshot's record, without the sweep binary, and the answer is none when the snapshot home's `current` names nothing, which stops the pass at once; naming the route fingerprints the sources, which runs the spec loader's program and builds it when it is stale."""
    if plan is None:
        try:
            missing = missing_accepted_snapshot(load=False) if cycle_paths.SNAPSHOT_INSTALL_ENABLED else None
        except snapshot.SnapshotError:
            missing = None
        return [] if missing is None else [ROUTE_STAGES[snapshot_route(*missing)]]
    stages: list[str] = []
    for name in HEAVY_STEPS:
        if name == "build" and not plan.rerun_kern_only and plan.runs(name):
            stages.append("run_build")
        elif name != "build" and plan.runs(name):
            stages.append(name)
        if name == "build" and plan.snapshot_install is not None:
            stages.append(ROUTE_STAGES[ROUTE_AFTER_BUILD])
    return stages


def foreground_refusal(args: argparse.Namespace, plan: Plan | None = None) -> str | None:
    """Return the refusal of a pass started on the command line in the foreground of an agent harness's shell whose stages include one that can run for minutes (`heavy_stages`), and None for any other pass. Only `main`'s command-line entry sets `args.foreground_guard`, and `--foreground` clears it; `engine.tools.cycle_control`'s module docstring says what counts as a harness's foreground."""
    if not getattr(args, "foreground_guard", False) or args.dry_run:
        return None
    from engine.tools import cycle_control

    harness = cycle_control.foreground_harness()
    if harness is None:
        return None
    heavy = heavy_stages(plan)
    if not heavy:
        return None
    return cycle_control.foreground_refusal_text(
        harness, heavy, getattr(args, "cycle_args", []), recipe_serves=args.recipe_serves
    )


def prune_build_logs(root: Path, keep: int) -> list[Path]:
    """Delete every run directory under `root` except the newest `keep`, and return the deleted paths. Run directories are named `<UTC stamp>-<short sha>`, so a lexical sort is chronological and mtime is not read. The `latest` symlink is skipped; it points at the newest run, which is kept."""
    if not root.is_dir():
        return []
    runs = sorted(
        path for path in root.iterdir() if path.is_dir() and not path.is_symlink() and path.name[:1].isdigit()
    )
    doomed = runs if keep <= 0 else runs[: max(0, len(runs) - keep)]
    for path in doomed:
        shutil.rmtree(path, ignore_errors=True)
    return doomed


@dataclass(frozen=True)
class RetentionResult:
    """A retention pass's result: `lines` for the summary block, and `detail` for the retention row and closing line."""

    lines: list[str]
    detail: str


def run_retention(plan: Plan) -> RetentionResult:
    """Prune the build logs after a green pass, keeping the newest `cycle_paths.BUILD_LOGS_KEEP` runs, and return the summary lines and detail. It returns the lines instead of printing them so they appear in the summary block below the table."""
    try:
        shown = str(cycle_paths.BUILD_LOGS_ROOT.relative_to(ROOT))
    except ValueError:
        shown = str(cycle_paths.BUILD_LOGS_ROOT)
    dropped = prune_build_logs(cycle_paths.BUILD_LOGS_ROOT, cycle_paths.BUILD_LOGS_KEEP)
    count = console.fmt_count(len(dropped))
    lines = [
        "Retention (skip with --keep-history):",
        f"  build logs: removed {count}; kept the last {cycle_paths.BUILD_LOGS_KEEP} runs under {shown}",
    ]
    return RetentionResult(lines, f"removed {count} build log{'' if len(dropped) == 1 else 's'}")


def pass_lock_path() -> Path:
    return cycle_paths.CYCLE_VAR / "pass.lock"


_held_pass_lock: list[int] = []


@contextlib.contextmanager
def pass_lock(*, blocking: bool = True) -> Iterator[None]:
    """Hold the pass lock, an exclusive `flock` on `pass_lock_path()` whose file holds the holder's pid, for a whole pass, from before the superseded-corpus recovery and the plan to the pass's end. A second pass prints the holder's pid once and waits; Ctrl-C stops the wait. With `blocking` false it raises `store_lock.LockBusy` instead of waiting. The land inherits the lock's descriptor (`_run_step`), and a `flock` belongs to the open file description, so the lock stays held until both the driver and the land have exited: a driver killed while its land still runs leaves the next pass waiting for the land. The kernel releases the lock when the last holder exits, `kill -9` included.

    A dry run holds it without waiting (`main`), because its recovery can also rename a tree back; when a pass holds it, the dry run skips the recovery.
    """

    def waiting(fd: int) -> None:
        holder = os.pread(fd, 32, 0).decode("utf-8", "replace").strip() or "of unknown pid"
        print(
            f"waiting for pass {holder} to finish ({pass_lock_path()} is held; Ctrl-C stops waiting)",
            flush=True,
        )

    with store_lock.hold_flock(pass_lock_path(), blocking=blocking, on_wait=waiting) as fd:
        os.ftruncate(fd, 0)
        os.pwrite(fd, f"{os.getpid()}\n".encode(), 0)
        _held_pass_lock.append(fd)
        try:
            yield
        finally:
            _held_pass_lock.remove(fd)


@contextlib.contextmanager
def gate_lock(gate: str) -> Iterator[bool]:
    """Hold the machine's gate lock for one gate, `make test`, `make test-engine` or a cycle pass, and yield whether this gate had to wait for it. Every gate sizes its pool to the whole machine, so two at once oversubscribe it. The lock is an exclusive `flock` on `cycle_paths.GATE_LOCK`, one file per user outside every checkout, so every clone and worktree on the machine shares it, and the file records the holder's pid, gate and checkout. A gate that finds the lock held prints that record once and waits; Ctrl-C stops the wait. The kernel releases the lock when its holder exits, `kill -9` included.

    The holder sets `cycle_paths.GATE_LOCK_HOLDER_ENV` to its pid while it holds the lock, so its children inherit it, and a gate whose inherited pid is the one the lock records runs under that holder's lock without taking it, as the cycle's gate:make-test runs `make test`. A lock file that cannot be opened, as under a sandbox that refuses the path, leaves the gate to run without the lock, and the gate says so.
    """
    path = cycle_paths.GATE_LOCK
    inherited = os.environ.get(cycle_paths.GATE_LOCK_HOLDER_ENV)
    if inherited:
        record = store_lock.holder(path)
        if record is not None and record.split()[0] == inherited:
            yield False
            return
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        os.close(os.open(path, os.O_RDWR | os.O_CREAT, 0o644))
    except OSError as error:
        print(
            f"{gate}: running without the machine's gate lock, because {path} cannot be opened ({error})",
            flush=True,
        )
        yield False
        return
    waited = False

    def waiting(fd: int) -> None:
        nonlocal waited
        waited = True
        pid, _, what = os.pread(fd, 4096, 0).decode("utf-8", "replace").strip().partition("\n")
        holder = f"pid {pid} ({what})" if pid else "another gate"
        print(
            f"{gate}: waiting for {holder} to finish, because one gate runs at a time on this machine and each sizes its pool to the whole machine ({path} is held; Ctrl-C stops waiting)",
            flush=True,
        )

    with store_lock.hold_flock(path, on_wait=waiting) as fd:
        os.ftruncate(fd, 0)
        os.pwrite(fd, f"{os.getpid()}\n{gate} in {ROOT}\n".encode(), 0)
        previous = os.environ.get(cycle_paths.GATE_LOCK_HOLDER_ENV)
        os.environ[cycle_paths.GATE_LOCK_HOLDER_ENV] = str(os.getpid())
        try:
            yield waited
        finally:
            if previous is None:
                os.environ.pop(cycle_paths.GATE_LOCK_HOLDER_ENV, None)
            else:
                os.environ[cycle_paths.GATE_LOCK_HOLDER_ENV] = previous


def sweep_run_dirs() -> list[Path]:
    """Delete the per-run scratch directories and the counts files (`cycle_timings.CycleTimings.open_output_counts`) under `cycle_paths.CYCLE_VAR` that earlier passes left, and return them. Each pass deletes its own when it ends, so only a pass killed outright leaves one. It runs under the pass lock and before this pass opens its counts file, so no running pass owns any of them, and after `recover_land`, so no unfinished land still needs one. A child that outlived the killed pass appends nothing once its counts file is gone, since `output_sink` never creates one."""
    root = cycle_paths.CYCLE_VAR
    if not root.is_dir():
        return []
    doomed = sorted(path for path in root.iterdir() if path.is_dir() and not path.is_symlink())
    for path in doomed:
        shutil.rmtree(path, ignore_errors=True)
    counts = sorted(
        path for path in root.glob("output-counts-*.tsv") if path.is_file() and not path.is_symlink()
    )
    for path in counts:
        path.unlink(missing_ok=True)
    return doomed + counts


def main(argv: list[str] | None = None, *, guard_foreground: bool = False) -> int:
    """Parse the command line and run a pass under the pass lock, or start one detached (`--detach`). `guard_foreground`, which only the command-line entry sets, has a pass refuse to run in the foreground of an agent harness's shell (`foreground_refusal`)."""
    from engine.pipeline import spec_load

    refusal = spec_load.small_alphabet_refusal("the artifact cycle")
    if refusal is not None:
        raise SystemExit(refusal)
    parser = argparse.ArgumentParser(
        description="Drive the commit-time artifact cycle: run_build, the table-diff corpus build and its land, gates."
    )
    parser.add_argument(
        "--skip-gates",
        action="store_true",
        help="skip the four post-build gates (JS suite, the engine suite, conformance sweep, make test)",
    )
    parser.add_argument(
        "--skip-conform",
        action="store_true",
        help="skip gate:conform (the exhaustive font-vs-settle sweep) while keeping the other gates",
    )
    parser.add_argument(
        "--force-make-test",
        action="store_true",
        help="run gate:make-test even when its input closure is unchanged since its last green run (the auto-skip)",
    )
    parser.add_argument(
        "--fresh",
        action="store_true",
        help="run every stage and gate even when a green record shows its inputs unchanged since the last green run (disables all auto-skips, gate:make-test's included, and has run_build run the kernel's table build rather than reuse the tables on disk, through its --fresh-tables)",
    )
    parser.add_argument(
        "--conform-max-length",
        type=int,
        default=skip_keys.CONFORM_MAX_LENGTH_DEFAULT,
        help=f"exhaustive sweep length for gate:conform, passed through to run_build --conform-only (default {skip_keys.CONFORM_MAX_LENGTH_DEFAULT}, the per-edit sweep); going deeper here is `make conform-deep`'s job, which runs out of band and keys its own green on the emitted lookup's behavior classes",
    )
    parser.add_argument(
        "--pool-policy",
        choices=POOL_POLICIES,
        default=POOL_POLICY_DEFAULT,
        help="how the heavy gates share cores: 'overlap' (default; conform and the engine suite start once run_build's gate passes and run beside make-test and each other, and when make-test runs their widths also leave it its pool) or 'queue' (one pool at a time — make-test, then conform, then the engine suite, as a pass that runs make-test and neither run_build nor the corpus build does under either policy)",
    )
    parser.add_argument(
        "--keep-history",
        action="store_true",
        help="skip the green-finish retention pass (every build log stays on disk)",
    )
    parser.add_argument(
        "--recipe-serves",
        action="store_true",
        help="say that the calling recipe serves the corpus after the pass, so the readiness checklist a green finish prints leaves out the server row, which the recipe answers instead: `make review-cycle` passes this, and after the pass starts the server when none is up or names the checkout a foreign server serves",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="print the resolved step plan and exit without executing anything",
    )
    parser.add_argument(
        "--detach",
        action="store_true",
        help="start the pass detached from this shell, in a session of its own under nohup (and caffeinate -i on macOS), and return at once, printing its log and the commands that wait for it (make cycle-wait) and stop it (make cycle-stop)",
    )
    parser.add_argument(
        "--foreground",
        action="store_true",
        help="run the pass here even in the foreground of an agent harness's shell, where a pass with a stage that can run for minutes otherwise refuses and gives the --detach command",
    )
    cycle_args = sys.argv[1:] if argv is None else list(argv)
    args = parser.parse_args(cycle_args)
    if args.detach and not args.dry_run:
        from engine.tools import cycle_control

        kept = [arg for arg in cycle_args if not (arg.startswith("--de") and "--detach".startswith(arg))]
        return cycle_control.detach(kept, recipe_serves=args.recipe_serves)
    args.cycle_args = cycle_args
    args.foreground_guard = guard_foreground and not args.foreground
    if args.fresh:
        args.force_make_test = True
    if args.dry_run:
        with contextlib.ExitStack() as held:
            try:
                held.enter_context(pass_lock(blocking=False))
            except store_lock.LockBusy:
                print(
                    f"A pass holds {pass_lock_path()}, so this dry run leaves any superseded corpus to it and plans against the corpus on disk now."
                )
                return _run_pass(args, recover=False)
            return _run_pass(args)
    with gate_lock("the artifact cycle"), pass_lock():
        return _run_pass(args)


def unfinished_kern_refusal() -> str | None:
    """Return the refusal of a pass that finds the record the review server keeps while it writes a kern answer or its undo (**A write cut short** in `engine/review/kern_routes.py`), or None. The server writes under the pass lock, which this pass holds, so a record found here is of a write that was cut short, and the rune files may hold half of it. The server settles it when it starts."""
    record = cycle_paths.CYCLE_VAR.parent / "kern" / "unfinished.json"
    if not os.path.lexists(record):
        return None
    return (
        f"The review server stopped while it wrote a kern answer, so the rune files may hold half of it ({record}), and this pass stops before it plans.\n"
        "Start the review server first (make review-serve; restart it if it is running), which puts the answer back or prints what keeps it from doing so, and re-run."
    )


def missing_accepted_snapshot(
    root: Path | None = None, home: Path | None = None, *, load: bool = True
) -> tuple[str, str] | None:
    """Return the accepted snapshot's digest and the commit whose build remakes it when this machine lacks that snapshot and a remake can install it, and None otherwise. The machine lacks it when the tracked pointer reads and names a snapshot in a format this checkout reads, and the snapshot current under `home` is missing, gone, does not read, or is another one: the states the readiness checklist's snapshot row answers with `make review-snapshot-remake` (`engine/sweep-blood/review_status.blood`). A remake can install it when the pointer on disk is the one the last commit to change it holds (`snapshot.last_pointer_commit`), since the remake builds that commit; a pointer an accept has written and nobody has committed names a snapshot taken here, which no commit remakes yet. With `load` the sweep binary checks the current snapshot (`snapshot.load`), and when it does not build or fails the answer is None, since whether the snapshot reads is unknown, and the corpus build reports the binary's failure; without it, for a caller that must build nothing, the current snapshot's record answers alone, its digest being the pointer's, and its files go unchecked: a snapshot whose record is right and whose files are not counts as present, so in that one state a dry run under-reports, saying nothing of the remake the pass, which loads the snapshot, would run. A `current` that names nothing raises `snapshot.SnapshotError` (`snapshot.read_current`), which no remake mends."""
    from engine.tools import sweep_binary

    root = ROOT if root is None else root
    try:
        pointer = snapshot.read_pointer(root / snapshot.POINTER_RELATIVE)
    except snapshot.SnapshotError:
        return None
    if pointer is None or pointer.get("snapshot_format") != snapshot.SNAPSHOT_FORMAT:
        return None
    digest = str(pointer["digest"])
    directory = snapshot.read_current(snapshot.DEFAULT_HOME if home is None else home).directory
    if directory is not None and not load:
        try:
            record = json.loads((directory / snapshot.RECORD_NAME).read_text(encoding="utf-8"))
        except OSError, ValueError:
            record = None
        if isinstance(record, dict) and record.get("digest") == digest:
            return None
    elif directory is not None:
        try:
            if snapshot.load(directory).digest == digest:
                return None
        except snapshot.SnapshotError:
            pass
        except sweep_binary.SweepBuildError, sweep_binary.SweepRunError:
            return None
    commit = snapshot.last_pointer_commit(root)
    if commit is None:
        return None
    try:
        committed = snapshot.pointer_at(commit, root)
    except snapshot.SnapshotError:
        return None
    return (digest, commit) if committed.get("digest") == digest else None


# The ways a pass that lacks the accepted snapshot installs it (`snapshot_route`): from the snapshot of engine/out/build before it plans, from the snapshot of its own build once run_build is done, or by the remake.
ROUTE_BUILT = "built"
ROUTE_AFTER_BUILD = "after-build"
ROUTE_REMAKE = "remake"
# Each route as `heavy_stages` names it: every route can end in the remake, a whole table build.
ROUTE_STAGES = {
    ROUTE_BUILT: "the accepted snapshot's install from engine/out/build, or its remake",
    ROUTE_AFTER_BUILD: "the accepted snapshot's install after run_build, or its remake",
    ROUTE_REMAKE: "the accepted snapshot's remake",
}
# The files a pass compares with the commit that accepted the snapshot before it takes `ROUTE_AFTER_BUILD` (`snapshot_inputs_moved`), as git pathspecs over the checkout: the data under glyph_data and engine/schema, the glyph names the font compile reads (`font_sources.font_data_paths`), the pipeline's code, the Blood workspace's files and its packages' sources and manifests, tests aside, the HarfBuzz pin in uv.lock, the module whose commands the HarfBuzz line hashes (`blood_harfbuzz.recipe_digest`), and the Python pin, whose minor version the stamp's AST dump follows (`fingerprint._projected_python`). They are meant to hold every file the tables' stamp hashes (`run_build.tables_inputs`) and the Regular font and the kern table are built from; a file they miss sends the pass to a take whose digest is not the pointer's and then to the remake, never to a wrong install, since `accept.install_built` checks the digest and the rows.
SNAPSHOT_INPUT_PATHSPECS = (
    "glyph_data",
    "postscript_glyph_names.yaml",
    "engine/schema",
    "engine/pipeline",
    "engine/workspace.blood",
    "engine/package.lock",
    ":(glob)engine/*-blood/**/*.blood",
    ":(exclude,glob)engine/*-blood/**/*_tests.blood",
    "engine/tools/blood_harfbuzz.py",
    "uv.lock",
    ".python-version",
)


@dataclass(frozen=True)
class DeferredInstall:
    """The accepted snapshot's install that waits for the pass's run_build (`ROUTE_AFTER_BUILD`): the snapshot's digest and the commit whose build remakes it."""

    digest: str
    commit: str


def snapshot_inputs_moved(commit: str, root: Path | None = None) -> str | None:
    """The first file under `SNAPSHOT_INPUT_PATHSPECS` in which the working tree under `root` differs from `commit`, said as a clause: a tracked file changed, added or deleted since `commit`, staged or not, or a file git neither tracks nor ignores. A git that fails is said as a clause too. None when the two agree on every such file."""
    root = ROOT if root is None else root
    for argv in (
        ["git", "diff", "--name-only", "--no-renames", commit, "--", *SNAPSHOT_INPUT_PATHSPECS],
        ["git", "ls-files", "--others", "--exclude-standard", "--", *SNAPSHOT_INPUT_PATHSPECS],
    ):
        try:
            listed = subprocess.run(argv, cwd=root, capture_output=True, text=True, check=True).stdout
        except (OSError, subprocess.CalledProcessError) as error:
            return f"`{' '.join(argv[:3])}` failed ({error})"
        if moved := listed.splitlines():
            return f"{moved[0]} is not as {commit[:12]} holds it"
    return None


def snapshot_route(digest: str, commit: str, root: Path | None = None) -> str:
    """Which way a pass that lacks the accepted snapshot with `digest`, which `commit` accepted, installs it. `ROUTE_REMAKE` when the snapshot home already holds a directory under the digest's name (`accept.held_refusal`), which the remake makes current with no build when it loads as that snapshot. Otherwise `ROUTE_BUILT` when engine/out/build is a build whose snapshot `accept.install_built` takes (`accept.built_refusal`): the pass takes it before it plans, as `install_accepted_snapshot` says. Otherwise `ROUTE_AFTER_BUILD` when the working tree under `root` and `commit` agree on every file under `SNAPSHOT_INPUT_PATHSPECS` (`snapshot_inputs_moved`), so the pass's own build stamps its tables as that commit's build does, and the pass takes the snapshot of its own build once run_build is done. Otherwise `ROUTE_REMAKE`. A file that differs does not prove the snapshots differ; such a pass remakes the snapshot, as on `ROUTE_REMAKE`. Asking `accept.built_refusal` fingerprints the sources, which runs the spec loader's program and builds it when it is stale."""
    if accept.held_refusal(digest, snapshot.DEFAULT_HOME) is not None:
        return ROUTE_REMAKE
    if accept.built_refusal(cycle_paths.BUILD_OUT) is None:
        return ROUTE_BUILT
    return ROUTE_AFTER_BUILD if snapshot_inputs_moved(commit, root) is None else ROUTE_REMAKE


def remake_accepted_snapshot(commit: str, say: Callable[[str], None] = print) -> None:
    """Run the remake of `commit` (`engine.review.accept.remake`, which `make review-snapshot-remake` runs too) under the pass lock this pass holds, and say through `say` when it does not install the snapshot, so the pass goes on against whatever snapshot is current, which the readiness checklist reports with its remedy."""
    if accept.remake(revision=commit, pass_held=True) != 0:
        say("The accepted snapshot is not installed, so the pass goes on without it.")


def install_built_snapshot(digest: str, commit: str, say: Callable[[str], None] = print) -> bool:
    """Install the snapshot of engine/out/build when it is the accepted one, with the digest `digest` (`engine.review.accept.install_built`), and remake the snapshot from a build of `commit` when it is not (`remake_accepted_snapshot`), saying through `say` which it did. Returns whether it ran the remake."""
    started = time.perf_counter()
    why = accept.install_built(digest, tables=cycle_paths.BUILD_OUT, home=snapshot.DEFAULT_HOME)
    if why is None:
        say(
            f"Installed the accepted snapshot, {digest[:12]}, from {cycle_paths.BUILD_OUT} in {time.perf_counter() - started:.0f}s."
        )
        return False
    say(
        f"The snapshot of {cycle_paths.BUILD_OUT} is not installed ({why}), so the pass remakes the accepted snapshot from a build of {commit[:12]}, the commit that accepted it."
    )
    remake_accepted_snapshot(commit, say)
    return True


def install_accepted_snapshot(*, dry_run: bool = False) -> str | DeferredInstall | None:
    """Install the accepted snapshot on a machine that lacks it (`missing_accepted_snapshot`), as a pass's first act once its recovery is done or, on one route, once its run_build is done, so the pass builds its corpus against the snapshot and can end ready on a fresh clone and after a pull that brings another machine's accept. Which way it goes is `snapshot_route`'s answer. Each of the first two ways installs only a snapshot whose digest is the pointer's and whose windows rows give its table digest from the parts on disk, into a home that holds no directory under its name (`accept.install_built`), and remakes the snapshot otherwise:

    - `ROUTE_BUILT`: before the pass plans anything, it takes a snapshot of engine/out/build and installs it when it is the accepted one (`install_built_snapshot`);
    - `ROUTE_AFTER_BUILD`: it returns a `DeferredInstall`, and the pass takes the snapshot of its own build once run_build is done, before it starts a gate but gate:js or builds its corpus (`_run_cycle`). A pass whose run_build is skipped remakes the snapshot instead before it decides whether to skip its corpus (`_run_pass`), so that no such decision reads the snapshot current before run_build; a pass that runs run_build makes no such decision;
    - `ROUTE_REMAKE`: it runs the remake (`remake_accepted_snapshot`), the build of the commit that accepted the snapshot, a whole table build, alone, before the pass plans anything or starts a gate.

    A remake that refuses prints why, and the pass goes on against whatever snapshot is current, which the readiness checklist reports with its remedy. The remake records its own `snapshot-remake` check line in the timings journal (`accept.record_remake`), and the install its `snapshot-install` line (`accept.record_install`). Before the plan they run before the pass's `CycleTimings` begins, so their seconds and writes are on those lines and in neither the pass's run line nor its write class; after run_build they run inside them, outside any step, so their seconds and writes are in the pass's run line too, and a pass that remakes there, or whose install there raises, has no write class (`CycleTimings.unclass_writes`). A dry run prints what a pass would do and builds neither tables nor the sweep binary: it answers from the current snapshot's record (`missing_accepted_snapshot`'s `load`), though naming the route fingerprints the sources, which runs the spec loader's program and builds it when it is stale (`snapshot_route`), and returns the `DeferredInstall` too, for `_run_pass` to say what the plan makes of it. Returns the pass's refusal when the snapshot home's `current` names nothing (`snapshot.read_current`), before any build, the `DeferredInstall` of `ROUTE_AFTER_BUILD`, and None otherwise. The engine suite switches it off (`cycle_paths.SNAPSHOT_INSTALL_ENABLED`).
    """
    if not cycle_paths.SNAPSHOT_INSTALL_ENABLED:
        return None
    try:
        missing = missing_accepted_snapshot(load=not dry_run)
    except snapshot.SnapshotError as error:
        return f"The snapshot home's current names nothing, so this pass stops before it plans: {error}."
    if missing is None:
        return None
    digest, commit = missing
    lacks = f"This machine lacks the accepted snapshot, {digest[:12]}"
    accepted = f"from a build of {commit[:12]}, the commit that accepted it"
    route = snapshot_route(digest, commit)
    if route == ROUTE_AFTER_BUILD:
        print(
            f"{lacks}; {'a pass' if dry_run else 'this pass'} installs the snapshot of its own build once run_build is done when it is that one, and otherwise remakes it {accepted}.",
            flush=True,
        )
        return DeferredInstall(digest, commit)
    if dry_run:
        if route == ROUTE_BUILT:
            print(
                f"{lacks}; a pass first installs the snapshot of {cycle_paths.BUILD_OUT} when it is that one, and otherwise remakes it {accepted}."
            )
        else:
            print(f"{lacks}; a pass first remakes it {accepted}.")
        return None
    if route == ROUTE_BUILT:
        print(
            f"{lacks}, so this pass first takes a snapshot of {cycle_paths.BUILD_OUT} and installs it when it is that one.",
            flush=True,
        )
        install_built_snapshot(digest, commit, functools.partial(print, flush=True))
        return None
    print(f"{lacks}, so this pass first remakes it {accepted}.", flush=True)
    remake_accepted_snapshot(commit, functools.partial(print, flush=True))
    return None


def _run_pass(args: argparse.Namespace, *, recover: bool = True) -> int:
    """Resolve the plan for the parsed arguments and run it, or print it on a dry run. `main` runs it under the pass lock (`pass_lock`), except a dry run that found the lock held, which passes `recover=False` and leaves what earlier passes left to the pass that holds it. A pass that holds the lock refuses first while a kern answer is half written (`unfinished_kern_refusal`). Recovery runs next, in order: a `.superseded` tree (`recover_superseded_corpus`), then the run directories and counts files (`sweep_run_dirs`), then a `review.next` that did not land (`clear_next_corpus`). The pass then installs the accepted snapshot when the machine lacks it (`install_accepted_snapshot`), before anything is planned, or leaves the install for after its run_build in the plan (`Plan.snapshot_install`), which a pass that skips run_build turns into the remake before it decides on its corpus."""
    if recover and (refusal := unfinished_kern_refusal()) is not None:
        print(refusal)
        return 2
    recovered = recover_superseded_corpus(delete=not args.dry_run) if recover else None
    if recover and not args.dry_run:
        sweep_run_dirs()
    cleared_next = clear_next_corpus(delete=not args.dry_run) if recover else None
    deferred: DeferredInstall | None = None
    if recover:
        if (refusal := foreground_refusal(args)) is not None:
            print(refusal)
            return 2
        installing = install_accepted_snapshot(dry_run=args.dry_run)
        if isinstance(installing, str):
            print(installing)
            return 2
        deferred = installing
    first_run = not (REVIEW_OUT / "manifest.json").exists()

    skip_make_test = False
    make_test_note = ""
    make_test_fp: str | None = None

    run_build_fp = skip_keys.run_build_skip_fingerprint(ROOT)
    skip_run_build = False
    rerun_kern_only = False
    run_build_note = ""
    skip_corpus = False
    refresh_assets = False
    corpus_note = ""
    skip_contracts = False
    contracts_note = ""
    conform_note = ""
    auto_skip_conform = False
    contracts_run = None
    if not args.skip_gates:
        contracts_run = contracts.prepare_run(ROOT, args.fresh)
        if contracts_run.skippable:
            skip_contracts = True
            contracts_note = "input closure unchanged since its last green run; --fresh overrides"
        else:
            contracts_note = contracts_run.selection.describe()
    if not args.fresh:
        green = read_green_record(cycle_paths.BUILD_GREEN)
        if (
            green is not None
            and green["fingerprint"] == run_build_fp
            and not artifacts_replaced(green)
            and build_artifacts_present(ROOT)
            and skip_keys.stage_a_current(ROOT)
        ):
            skip_run_build = True
            run_build_note = "build inputs unchanged since the last green build; --fresh overrides"
        elif green is not None:
            current = skip_keys.run_build_skip_files(ROOT)
            kerned = skip_keys.kern_only_rebuild(green, current)
            if (
                kerned is not None
                and build_fonts.kern_only_base_present()
                and skip_keys.stage_a_current(ROOT)
            ):
                rerun_kern_only = True
                why = (
                    f"only kern blocks or font data moved since the last green build ({skip_keys.capped_labels(kerned)})"
                    if kerned
                    else "nothing moved since the last green build, but a later run replaced its font"
                )
                run_build_note = (
                    f"{why}; "
                    "the font is recompiled over the tables on disk, and every other gate's green stands; --fresh overrides"
                )
            else:
                note = skip_keys.moved_inputs_note(green, current)
                if note is not None:
                    run_build_note = f"inputs moved since its last green: {note}"
                elif artifacts_replaced(green):
                    run_build_note = (
                        "nothing moved since its last green, but a later run replaced that build's files"
                    )
    # A pass that skips run_build can skip its corpus below against the snapshot current before run_build, so it remakes the accepted snapshot here, before those decisions read it (`install_accepted_snapshot`).
    if deferred is not None and skip_run_build:
        said = f"This pass skips run_build, so it {'would first remake' if args.dry_run else 'first remakes'} the accepted snapshot from a build of {deferred.commit[:12]}, the commit that accepted it, before it decides on its corpus."
        print(said, flush=True)
        if not args.dry_run:
            remake_accepted_snapshot(deferred.commit, functools.partial(print, flush=True))
        deferred = None
    # gate:make-test's key covers the built Senior (`make_test_key.make_test_font_lines`), which a full or kern-only build rewrites, so the plan can skip the gate only on a pass that skips run_build; on any other the wrapper decides once run_build has finished.
    if not args.skip_gates:
        make_test_fp = make_test_key.make_test_closure_fingerprint(ROOT)
        if skip_run_build and make_test_key.make_test_skippable(
            make_test_fp, make_test_key.prior_make_test_fingerprint(), force=args.force_make_test
        ):
            skip_make_test = True
            make_test_note = "closure unchanged since its last green run; --force-make-test overrides"

    # A build, a kern-only rebuild included, rewrites Senior-Regular.otf and kern.tsv, which the table-diff corpus's after font and kerning units show, so only a pass that skips run_build may skip the corpus build.
    if skip_run_build and not first_run:
        if corpus_build_skippable(ROOT):
            skip_corpus = True
            corpus_note = (
                "the corpus already reflects these inputs byte for byte, stamp included; --fresh overrides"
            )
        elif corpus_build_skippable(ROOT, ignore=shards.ASSET_COMPONENTS):
            skip_corpus = True
            refresh_assets = True
            corpus_note = ASSETS_REFRESH_NOTE
    if skip_run_build:
        if not args.skip_gates and not args.skip_conform:
            green = read_green_record(cycle_paths.CONFORM_GREEN)
            if green is not None and green["fingerprint"] == skip_keys.conform_skip_fingerprint(
                ROOT, args.conform_max_length
            ):
                auto_skip_conform = True
                conform_note = CONFORM_SKIP_NOTE

    preamble: list[str] = []

    def announce(text: str) -> None:
        """Print a line before the console exists, and queue it for `cycle_console.replay` so terminal.log also gets it."""
        preamble.append(text)
        print(text)

    for line in (recovered, cleared_next):
        if line is not None:
            announce(line)

    short_id = resolve_short_id()
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    plan = build_plan(
        skip_gates=args.skip_gates,
        first_run=first_run,
        short_id=short_id,
        skip_conform=args.skip_conform or auto_skip_conform,
        skip_make_test=skip_make_test,
        make_test_note=make_test_note,
        make_test_fingerprint=make_test_fp,
        force_make_test=args.force_make_test,
        conform_max_length=args.conform_max_length,
        pool_policy=args.pool_policy,
        skip_run_build=skip_run_build,
        rerun_kern_only=rerun_kern_only,
        run_build_note=run_build_note,
        run_build_fingerprint=run_build_fp,
        fresh=args.fresh,
        skip_corpus=skip_corpus,
        refresh_assets=refresh_assets,
        corpus_note=corpus_note,
        skip_contracts=skip_contracts,
        contracts_note=contracts_note,
        contracts_run=contracts_run,
        conform_note=conform_note,
        conform_proven=auto_skip_conform,
        record_greens=not args.dry_run,
        keep_history=args.keep_history,
        recipe_serves=args.recipe_serves,
        scratch_dir=cycle_paths.CYCLE_VAR / f"{stamp}-{short_id}",
    )
    plan.snapshot_install = deferred

    if args.dry_run:
        print("\n".join(render_plan(plan)))
        return 0
    if (refusal := foreground_refusal(args, plan)) is not None:
        print(refusal)
        return 2
    if cycle_paths.READINESS_ENABLED:
        from engine.tools import owed_gates

        plan.owed = owed_gates.summary_lines(ROOT)

    plan.stamp = stamp
    plan.log_dir = cycle_paths.BUILD_LOGS_ROOT / f"{plan.stamp}-{plan.short_id}"
    if plan.scratch_dir is not None:
        plan.scratch_dir.mkdir(parents=True, exist_ok=True)
    cycle_console = console.CycleConsole(
        steps=[step.name for step in plan.steps], log_dir=plan.log_dir, aliases=STEP_ALIASES
    )
    with cycle_console:
        cycle_console.replay(preamble)
        cycle_console.plan_block(render_plan(plan))
        probe = probe_server()
        plan.broadcast = probe.kind != "foreign"
        if not _preflight(can_keep_running=skip_corpus, probe=probe):
            return 2

        if first_run:
            print(
                "First-run mode: no existing corpus at engine/out/review — the corpus is built in place and lands no store."
            )

        report = CycleReport()
        from engine.pipeline.alphabet import ALPHABET
        from engine.tools.cycle_timings import CycleTimings

        server_pid = review_server_pid() if probe.kind in ("current", "stale") else None
        timings = CycleTimings(
            CYCLE_TIMINGS,
            meter=functools.partial(write_meter.read, named=server_pid),
            alphabet=ALPHABET,
        )
        # run_build's CLI and the make_test_gate wrapper skip writing their own check line to the timings journal when this is set, because the cycle records it. It goes in the environment because the wrapper runs as a grandchild, under the `make test` recipe, where an argv flag would not reach it.
        os.environ[CYCLE_RUN_ENV] = timings.run_id
        os.environ[OUTPUT_COUNTS_ENV] = str(timings.open_output_counts(cycle_paths.CYCLE_VAR))

        registry = _ChildRegistry()
        try:
            with stop_signals():
                return _run_cycle(plan, report, cycle_console, registry, timings=timings)
        finally:
            timings.drop_output_counts()
            if plan.scratch_dir is not None:
                shutil.rmtree(plan.scratch_dir, ignore_errors=True)


def readiness_block(plan: Plan) -> tuple[list[str], str | None]:
    """Return the checklist `make verdict-ready` prints, so a green pass ends with it, and the summary's line counting the table-diff corpus's unaccepted changes (`verdict_ready.diff_summary_line`), None for another corpus. It reads the cycle summary, so it must run after `_emit_cycle_summary`. When `--recipe-serves` is passed (as `make review-cycle` does), the server row is left out, because the recipe starts the server after the pass when none is up, or reports that it left none running. Any other pass shows a server that is not listening as a `!` row naming `make review-serve`, which leaves the checklist READY, since recording verdicts needs a server and finishing the pass does not; a server for another checkout still ends it NOT READY. The diff is a row and a line, never a red gate: a pass whose corpus holds unaccepted changes ends green and READY. The sweep binary computes the rows (`status.compute_status`), building nothing; the pass has built it from the sources on disk and run it by then, so it answers, and were its sources edited during the pass, every row it computes reads not checked, naming `make sweep-build`, the diff line says so, and the checklist ends NOT READY. The engine suite switches this off with `cycle_paths.READINESS_ENABLED`, because it reads the live corpus."""
    try:
        result, ready = verdict_ready.readiness(
            with_server=not plan.recipe_serves,
            absent_server_blocks=False,
            repo_root=ROOT,
            review_dir=REVIEW_OUT,
            build_out=cycle_paths.BUILD_OUT,
            autosave_path=AUTOSAVE,
            cycle_summary_path=cycle_paths.CYCLE_SUMMARY,
        )
    except Exception as exc:
        return [f"readiness: the checklist could not be computed ({exc!r})"], None
    return verdict_ready.checklist(result, ready), verdict_ready.diff_summary_line(result)


def _finish(
    report: CycleReport,
    failures: list[str],
    plan: Plan,
    timings: CycleTimings | None = None,
    emit: console.CycleConsole | None = None,
) -> int:
    """Finish the pass and return its exit status: run retention on a green pass, write the cycle summary, then print the summary block, with the table-diff corpus's diff line and ending, on a green pass, with the gates the pass owes outside the cycle (`Plan.owed`) and the readiness checklist (`readiness_block`). Retention runs before the table is printed so its row has an outcome and detail. The engine suite sets `cycle_paths.RETENTION_ENABLED` False so a test that reaches a green finish does not prune the live repo; retention then counts as run with no lines. `cycle_paths.READINESS_ENABLED` switches the checklist off the same way."""
    cycle_console = console.CycleConsole() if emit is None else emit
    retention_lines: list[str] = []
    retention_ran = False
    if not failures and plan.retention and plan.record_greens:
        cycle_console.step_start("retention", None, plan.describe("retention"))
        started = time.perf_counter()
        try:
            pruned = run_retention(plan) if cycle_paths.RETENTION_ENABLED else RetentionResult([], "")
            retention_lines = list(pruned.lines)
            report.retention_detail = pruned.detail
            retention_ran = True
        except Exception as exc:
            retention_lines = [f"warning: retention pass failed: {exc!r}"]
        report.step_seconds["retention"] = time.perf_counter() - started
        report.retention_outcome = "ok" if retention_ran else "FAILED"
        cycle_console.step_end("retention", None, report.retention_outcome, report.retention_detail)
    _emit_cycle_summary(report, failures, plan, "failed" if failures else "ok", timings)
    readiness, diff_line = (
        ([], None) if failures or not cycle_paths.READINESS_ENABLED else readiness_block(plan)
    )
    cycle_console.summary(
        summary_rows(report, plan, retention_ran=retention_ran),
        summary_cycle_lines(report, plan, retention_lines, diff_line)
        + (plan.owed if readiness else [])
        + (["", *readiness] if readiness else []),
        console.VERDICT_FAILED if failures else console.VERDICT_OK,
        failures,
    )
    return 1 if failures else 0


def _finish_interrupted(
    report: CycleReport,
    failures: list[str],
    killed_count: int,
    plan: Plan,
    timings: CycleTimings | None = None,
    emit: console.CycleConsole | None = None,
    *,
    signum: int = signal.SIGINT,
) -> int:
    """Finish a pass that a stop signal ended, after its children were terminated. The cycle summary and timings journal record it as interrupted, the summary block names the signal and the number of children killed, and the exit status is 128 plus the signal number, as a shell reports it."""
    cycle_console = console.CycleConsole() if emit is None else emit
    _emit_cycle_summary(report, failures, plan, "interrupted", timings)
    cycle_console.summary(
        summary_rows(report, plan, retention_ran=report.retention_outcome == "ok"),
        summary_cycle_lines(report, plan, []),
        console.VERDICT_INTERRUPTED,
        [*failures, f"{signal.Signals(signum).name}: terminated {killed_count} child process(es)"],
    )
    return 128 + signum


if __name__ == "__main__":
    sys.exit(main(guard_foreground=True))
