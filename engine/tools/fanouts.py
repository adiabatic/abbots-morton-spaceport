"""Every fan-out in the repository: what runs at once, the functions that compute and cap its width, the pools that run it, the `*_BYTES` constants its width is divided or booked by, and the environment variables and flags that state it. Run as `uv run python -m engine.tools.fanouts` to print the list.

`engine/tools/memory_budget.py` does the arithmetic every memory-derived width shares. Each width's function docstring and each constant's comment argue that width, so `FANOUTS` names them and holds no number. `AMS_TOTAL_MEMORY_BYTES` replaces the memory probe under every memory-derived width (`memory_budget.total_memory_bytes`).

`engine/test_fanouts.py` checks that every name here resolves and that the list is whole: every executor or semaphore the Python tree starts at a width other than a literal one, every `xargs -P` in the Makefile, and every `AMS_*_THREADS` or `AMS_*_JOBS` variable the code names is listed here, and every module-level `*_BYTES` constant is listed here or in `OTHER_BYTES_CONSTANTS`.

Inside a cycle some overlaps are not budgeted. Each below is a brief overuse of cores or memory that no width subtracts:

- Inside the build step, the table-only branch (the string replay, the witness stage, and the shipped-order walks) runs beside the glyph chain. The witness stage is one spawned process (`run_build._spawn_rule_witnesses`), handed one configuration's decision table at a time, plus the `settle-cases` crate it spawns one wave at a time, and the walks run one per configuration up to the cores (`run_build._core_bound_threads`). The witness stage is one serial walk, in a process of its own so that it does not hold run_build's interpreter lock while the glyph chain runs; a process per configuration would need a width of its own. What either holds is far below the replay's memory estimate (`kernel_exec.REPLAY_PEAK_BYTES` at the replay's width); the witness stage's process reports its own peak as the `rss_gb=` on `[t] rule_witnesses`.
- The window payloads' readers run beside the crate's write phase, one per configuration whatever the cores or the kernel's width, so on a machine with fewer cores than configurations, or at a width below the configuration count, the compressors and the crate's writers keep more threads busy than either. Each reader holds a small working set that does not grow, and the crate's writer for a configuration waits on its reader, so this overlap is on the run's critical path, inside `[t] kernel_build_tables`.
- The packing tasks run beside the string replay crate, the witness stage, the walks, and the glyph chain, and the walkers run beside the replay crate and the witness stage. On a machine whose memory-derived width is below the configuration count, these two phases keep more threads busy than the kernel's width. Every task in either pool holds a small working set that does not grow, and both phases are off the run's critical path, which runs through the kernel and the longer of the replay and the glyph chain.
- Where the cores the corpus build and gate:make-test's pool leave fall short of the acceptance-configuration count, the conformance sweep's cap is that count (`artifact_cycle._conform_core_cap`), so the sweep's processes run beside those pools and oversubscribe the cores for as long as they overlap. Under the queue policy the build's one process leaves more than that count on every fleet machine. Under the overlap policy, on a pass that runs gate:make-test, that gate's pool holds the gate lane's share as well, so there the floor binds on every one; the Lane conform line of the cycle's plan says which cap bound. The floor keeps the sweep at one process per configuration, so a cycle never runs it narrower than the configuration count.
- The contracts pool runs on every full pass, beside the corpus build and the rest of the build lane, at the process count `artifact_cycle.contracts_pool_width` computes, and its pytest controller is one more process, which no width subtracts.
- Under the default overlap policy, on a pass that runs gate:conform, gate:conform's sweep and gate:engine-contracts' pool both start when the build gate passes, unless the pass also runs gate:make-test and neither run_build nor the corpus build, where the heavy gates run one at a time (`artifact_cycle.gates_queue`). Where the two start together, the suite's width and the sweep's core cap are both the cores the corpus build and, on a pass that runs it, gate:make-test's pool leave, each with its own floor (`artifact_cycle.contracts_pool_width`, `artifact_cycle._conform_core_cap`); neither subtracts the other. On a pass that runs both, the two pools oversubscribe those cores while they overlap, and where the sweep's floor binds, its processes run beside the suite's as well as the build's. Each pool runs longer than it would alone.
- A hand `make test-engine` whose pyright closure has changed runs pyright beside the full-width pool (`engine/tools/pyright_gate.py`, joined by the root `conftest.py` at session end). That is one process using about one core while it runs beside the pool (about a core and a half on an idle machine), which no constant accounts for, since nothing accounts for an engine-suite worker either. The cycle's contracts spawn sets no `AMS_RUN_PYRIGHT`, so a cycle pass never runs pyright there.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass

KERNEL = "engine/pipeline/kernel_exec.py"
RUN_BUILD = "engine/pipeline/run_build.py"
GATES = "engine/pipeline/run_build_gates.py"
CONFORM = "engine/pipeline/conform.py"
CYCLE = "engine/tools/artifact_cycle.py"
DEEP_REPLAY = "engine/tools/deep_replay.py"
DEEP_SWEEP = "engine/tools/deep_sweep.py"
SWEEP_RUNNER = "engine/tools/sweep_runner.py"
ACCEPT_SWEEP = "engine/review/accept_sweep.py"
ROOT_CONFTEST = "conftest.py"


@dataclass(frozen=True)
class Fanout:
    """One fan-out. A site is `<path>:<qualified name>`, a function, method, class or module constant in that file, or `Makefile:<target>`; a flag is `<path> <flag>`, the file whose argument parser defines it.

    `width` names what computes or caps the width, a bare run's function first. `pools` names the functions that start the executor, the semaphore or the `xargs -P` that runs the units at that width, and is empty when each unit gets a thread of its own. `constants` names the `*_BYTES` terms the width is divided or booked by. `overrides` and `flags` state the width; `moves` names the variables that move a derived width without stating it.
    """

    name: str
    width: tuple[str, ...]
    pools: tuple[str, ...] = ()
    constants: tuple[str, ...] = ()
    overrides: tuple[str, ...] = ()
    flags: tuple[str, ...] = ()
    moves: tuple[str, ...] = ()


FANOUTS: tuple[Fanout, ...] = (
    Fanout(
        name="the table build's delta wave: a slot per settlement configuration in one `build-tables` process",
        width=(
            f"{KERNEL}:kernel_threads_default",
            f"{CYCLE}:kernel_threads_budget",
            f"{RUN_BUILD}:_table_build_threads",
            f"{KERNEL}:table_build_booking_bytes",
            f"{KERNEL}:deltas_from_scratch",
            f"{CYCLE}:scratch_beside_default_budget",
        ),
        pools=(f"{RUN_BUILD}:build_tables",),
        constants=(
            f"{KERNEL}:DELTA_SLOT_BYTES",
            f"{KERNEL}:FOLD_PREPARATION_BYTES",
            f"{KERNEL}:SCRATCH_PEAK_BYTES",
            f"{KERNEL}:UNCAPPED_SCRATCH_PEAK_BYTES",
            f"{KERNEL}:DEFAULT_MEMO_BYTES",
            f"{KERNEL}:PARKED_FOLD_BYTES",
            f"{KERNEL}:RENDEZVOUS_FOLD_BYTES",
            f"{KERNEL}:TABLE_BUILD_PEAK_BYTES",
        ),
        overrides=("AMS_KERNEL_THREADS",),
        flags=(f"{GATES} --kernel-threads",),
    ),
    Fanout(
        name="the string replay: a walk per settlement configuration, on a full replay each a crate process beside its absorb worker",
        width=(
            f"{KERNEL}:replay_threads_default",
            f"{CYCLE}:replay_threads_budget",
            f"{RUN_BUILD}:_replay_threads",
        ),
        pools=(f"{RUN_BUILD}:_spawn_pool", f"{RUN_BUILD}:replay_and_absorb"),
        constants=(f"{KERNEL}:REPLAY_PEAK_BYTES",),
        overrides=("AMS_REPLAY_THREADS",),
        flags=(f"{GATES} --replay-threads",),
    ),
    Fanout(
        name="the deep replay (`make replay-deep`): a crate process per unit, one settlement configuration over the texts that end in one symbol",
        width=(f"{DEEP_REPLAY}:replay_threads",),
        pools=(f"{DEEP_REPLAY}:run_units",),
        constants=(f"{DEEP_REPLAY}:DEEP_REPLAY_PEAK_BYTES",),
        overrides=("AMS_DEEP_REPLAY_THREADS",),
        flags=(f"{DEEP_REPLAY} --threads",),
    ),
    Fanout(
        name="the deep sweep (`make conform-deep`): an `ams-sweep` process per unit",
        width=(
            f"{DEEP_SWEEP}:sweep_width",
            f"{DEEP_SWEEP}:settlement_unit_bytes",
            f"{DEEP_SWEEP}:stated_jobs",
        ),
        pools=(f"{SWEEP_RUNNER}:run_units",),
        constants=(
            f"{DEEP_SWEEP}:DEEP_SWEEP_WINDOW_BYTES",
            f"{DEEP_SWEEP}:DEEP_SWEEP_UNIT_BYTES",
            f"{DEEP_SWEEP}:DEEP_SWEEP_WHOLE_UNIT_BYTES",
        ),
        overrides=("AMS_DEEP_SWEEP_JOBS",),
        flags=(f"{DEEP_SWEEP} --jobs",),
        moves=("AMS_DEEP_SWEEP_MEMO_WINDOWS",),
    ),
    Fanout(
        name="gate:conform's conformance sweep: an `ams-sweep` process per unit, beside the review-corpus build and the land",
        width=(
            f"{CYCLE}:conform_job_budget",
            f"{CYCLE}:_conform_core_cap",
            f"{CYCLE}:_conform_build_lane",
            f"{GATES}:run_font_conformance",
        ),
        pools=(f"{SWEEP_RUNNER}:run_units",),
        constants=(f"{CYCLE}:CONFORM_SWEEP_UNIT_BYTES", f"{CYCLE}:CORPUS_BUILD_BYTES", f"{CYCLE}:LAND_BYTES"),
        flags=(f"{GATES} --jobs",),
    ),
    Fanout(
        name="the accept's window diffs: a spawn process per settlement configuration whose rules changed",
        width=(f"{ACCEPT_SWEEP}:diff_width",),
        pools=(f"{ACCEPT_SWEEP}:run_diffs",),
        constants=(f"{ACCEPT_SWEEP}:WINDOW_DIFF_BYTES",),
    ),
    Fanout(
        name="the accept's sweep tasks: a spawn process per settlement configuration and letter whose rules changed there",
        width=(f"{ACCEPT_SWEEP}:sweep_width",),
        pools=(f"{ACCEPT_SWEEP}:run_pool",),
        constants=(f"{ACCEPT_SWEEP}:SWEEP_TASK_BYTES",),
    ),
    Fanout(
        name="a pytest `-n auto` pool, the font suite's or the engine suite's",
        width=(f"{ROOT_CONFTEST}:pytest_xdist_auto_num_workers",),
        constants=(f"{ROOT_CONFTEST}:FONT_SUITE_WORKER_BYTES",),
        overrides=("PYTEST_XDIST_AUTO_NUM_WORKERS",),
    ),
    Fanout(
        name="gate:make-test's pytest pool under a cycle",
        width=(f"{CYCLE}:make_test_pool_width",),
        constants=(f"{ROOT_CONFTEST}:FONT_SUITE_WORKER_BYTES",),
        overrides=("PYTEST_XDIST_AUTO_NUM_WORKERS",),
    ),
    Fanout(
        name="gate:engine-contracts' pytest pool under a cycle",
        width=(f"{CYCLE}:contracts_pool_width",),
        overrides=("PYTEST_XDIST_AUTO_NUM_WORKERS",),
    ),
    Fanout(
        name="the packing behind the table build and the shipped-order walks: a task per settlement configuration",
        width=(f"{RUN_BUILD}:_core_bound_threads",),
        pools=(f"{RUN_BUILD}:Packing.__init__", f"{RUN_BUILD}:run_emitted_order"),
    ),
    Fanout(
        name="the window payloads' readers: a thread per configuration the build names, for the crate's whole run",
        width=(f"{RUN_BUILD}:_take_windows", f"{KERNEL}:PayloadPipes.__init__"),
    ),
    Fanout(
        name="the threads that write a crate's inherited pipes: a feeder per previous windows part, and for each shipped-order walk its order and context writers and a decompressor per part",
        width=(
            f"{KERNEL}:_InheritedPipes.start",
            f"{RUN_BUILD}:WindowsRoute.prior_parts",
            f"{RUN_BUILD}:run_emitted_order",
        ),
    ),
    Fanout(
        name="the windows plan: a thread per configuration the build names",
        width=(f"{RUN_BUILD}:_plan_windows",),
        pools=(f"{RUN_BUILD}:_plan_windows",),
    ),
    Fanout(
        name="the settle memo plan: a thread per configuration whose settle memo a writer step writes",
        width=(f"{CONFORM}:plan_settle_memos",),
        pools=(f"{CONFORM}:plan_settle_memos",),
    ),
    Fanout(
        name="the artifact cycle's gate lane: the steps a pass runs beside its build lane",
        width=(f"{CYCLE}:_GATE_POOL_WORKERS",),
        pools=(f"{CYCLE}:_run_cycle",),
    ),
    Fanout(
        name="`make lint`: a thread per rule",
        width=("engine/tools/repo_lint.py:lint",),
        pools=("engine/tools/repo_lint.py:lint",),
    ),
    Fanout(
        name="`make woff2`: a `woff2_compress` process per built OTF",
        width=("engine/tools/memory_budget.py:usable_cores",),
        pools=("Makefile:woff2",),
    ),
)

# The module-level `*_BYTES` constants no fan-out's width is divided or booked by, each with what it bounds instead.
OTHER_BYTES_CONSTANTS: dict[str, str] = {
    "engine/pipeline/geometry.py:MAX_GLYPH_NAME_BYTES": "the length of a glyph name",
    f"{KERNEL}:FEED_CHUNK_BYTES": "the buffer each pipe writer copies through",
    "engine/tools/cycle_timings.py:PASS_WRITE_CEILING_BYTES": "what a cycle pass writes to the SSD",
    "engine/tools/fault_kit.py:WRITE_CAP_BYTES": "what a fault-kit run writes to the SSD",
    "engine/tools/fault_kit.py:WRITE_WATERMARK_BYTES": "what a fault-kit run writes to the SSD",
    "engine/tools/job_launch.py:READ_CHUNK_BYTES": "a read buffer",
    "engine/tools/memory_budget.py:RESERVE_FLOOR_BYTES": "the reserve every memory-derived width leaves the machine",
    "engine/tools/memory_series.py:READ_CHUNK_BYTES": "a read buffer",
}


def render() -> list[str]:
    """Return the printed list: each fan-out's name, then one indented line for each of its fields that names anything."""
    lines: list[str] = []
    for fanout in FANOUTS:
        lines.append(fanout.name)
        fields = (
            ("width", fanout.width),
            ("pools", fanout.pools),
            ("constants", fanout.constants),
            ("set by", fanout.overrides + fanout.flags),
            ("moved by", fanout.moves),
        )
        lines.extend(f"  {label:<10}{', '.join(names)}" for label, names in fields if names)
    lines.append("AMS_TOTAL_MEMORY_BYTES replaces the memory probe under every memory-derived width.")
    return lines


def main() -> int:
    sys.stdout.write("\n".join(render()) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
