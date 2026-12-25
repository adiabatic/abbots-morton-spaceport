"""The kernel interface: the Python side of `ams-kernel`, the Blood package `engine/kernel-blood`. It builds the binary, runs the table build, reads the late-formation guard's verdicts, settles batched windows for the tests, resolves the kern stage's records, runs the kernel's kern inventory for the tests, runs the string replay for the deep replay, and returns single-configuration tables to the tests. A whole build starts the kernel from `ams-build` instead (`run_build_exec`), which this module gives its widths, its limits and its mode flags. It lives in the pipeline because the pipeline calls it.

The semantics defaults live here beside the flags that pass them to the kernel. `SIMULATED_PROSPECT_DEFAULT` and `FOLLOWER_PREFER_SLOTS_DEFAULT` control settlement, and `DEEP_CLASSES_DEFAULT` controls enumeration. Each is a module attribute read at call time, so a process sets them through the environment and a test can monkeypatch them. A caller that wants a different mode set builds a `SettlementModes` and passes it to `settle_cases` or `settle_sequences`.

The build is a release build of the package, through `blood_build.build`, which takes no source's modification time for its content. Release is the only profile anything in the repository runs: the pipeline and the spec-echo test in `engine/test_kernel_io.py` both run the release binary, and a debug binary is too slow to substitute for it. A machine without the compiler gets a `KernelBuildError` that says how to install it. `ensure_built` builds once per process, and every caller in the process shares that build. `make kernel-build` runs the same build by hand through `main`. `binary_sha256` hashes the binary that build left, for the table-reuse record's key (`run_build.table_reuse_lines`).

`build_table_files` runs `build-tables` for this module's `build_tables` and the tests; a build's own is `ams-build`'s (`engine/build-blood/kernel_run.blood`). It hands the kernel the spec dump (`kernel_io.spec_bytes`) through a pipe the kernel inherits (`_InheritedPipes`), which the kernel reads once, front to back, before it opens any payload, so the dump never reaches the disk. One `build-tables` process enumerates every settlement configuration and folds each in place. It writes each configuration's settlement TSV, join TSV and plain window payload, and returns the table digest of each configuration's pair of tables with the kernel's `[t]` lines and the process's own resident peak and peak footprint (`TableBuild`). The Blood kernel enumerates each configuration by itself, as many at once as the build's width, and takes no window from another's memo (`engine/kernel-blood/table_build.blood`). A memo lives only inside the process: every build enumerates cold, and none reads or writes a memo file. Before any table is written, the configurations exchange windows (`engine/kernel-blood/exchange.blood`): each configuration's table takes in the windows another configuration keeps live where its own rules would answer them wrongly ahead of every right answer in the order a font of the configurations' tables alone ships, so a configuration's tables depend on the whole set it was built with. The windows head lists what each table took in (`table.DecisionTable.imports`), and a guard rule that only such a window reaches carries a certificate the witness stage settles under the configuration the window is live in (`witness.GUARD_MARKER`).

The table build's width is limited by memory, because a live configuration holds its whole working set until it has emitted. A configuration that has been enumerated and folded from its own rows waits until every configuration has been, so every product is resident beside the last enumeration; from there the cross-configuration exchange and each configuration's finish read those products. `table_build_booking_bytes` is the memory a build at a given width is booked at: `TABLE_BUILD_BASE_BYTES`, `TABLE_BUILD_SLOT_BYTES` for each configuration in flight, and `EVERY_SET_BYTES` in a build that makes the table `every-set`. `kernel_threads_default` is the widest width, up to the configuration count, whose booking fits the machine's memory less the reserve that policy states, floored at one. A larger machine, or a container limited by its cgroup, gets its own width without editing a constant. `AMS_KERNEL_THREADS` overrides the arithmetic in either direction. The artifacts are byte-identical at any width, so the override changes only memory use. Callers cap the width, a stated one included, at the number of settlement configurations (`conform.SETTLEMENT_CONFIGS`; the overlay configuration is never enumerated) and at the usable cores. The string replay after a build has its own divisor, `REPLAY_PEAK_BYTES`, what one configuration's walk holds. `replay_threads_default` divides by it with nothing subtracted first, because the replay's engines are built after the build process has exited, and its answer is how many walks run at once. `AMS_REPLAY_THREADS` overrides it.

`build_tables` is the single-configuration form, and it writes nothing that outlives the call. A single configuration has no other configuration to take windows from, so `build_tables` gives the same windows and joins as a build of the whole set but can give a different settlement table. It hands `build-tables` its spec through a pipe, as `build_table_files` does, runs it into a scratch directory, and reads the two tables back through `table.read_windows` and `table.read_join_tsv`. Only tests call it.

`guard_sweep` runs `guard-sweep` once and returns the complete mapping from `(ligature, first raw slot, second raw slot)` to the configuration-independent formation verdict. It is memoized per spec identity, so a process sweeps a spec once however many tests ask. Only tests read it, to form the ligatures of the texts they settle (`settle.form_ligatures`): what ships asks the guard in the kernel's own code. `guard_sweep_under` returns the same mapping for one named configuration instead of quantifying over the powerset. It is not memoized, and tests alone read it too, to compare each configuration's verdicts with the quantified ones.

`resolve_kern` is the kern stage's resolution (`kern.resolve`): one `resolve-kern` process reads the spec dump, the kern request (`kernel_io.kern_request_json`) and every configuration's join rows, each on a pipe of its own, and answers every break with the configurations that reach it, then the sides and the facing pairs, or the authoring errors, or the message of an invariant of the stage that fails. It returns plain data (`ResolvedKern`), since this module imports neither `kern` nor `kern_inventory`. Its caller says whether it may build the kernel first: with `build` false it runs the binary already built and no compiler, and a missing binary raises `KernelRunError`, which is how the review server's kern routes call it.

`kern_inventory` runs the kernel's own `kern-inventory` subcommand, which only the tests call; a build writes the inventory in `ams-build`'s after-tables process (`engine/build-blood/kern_inventory.blood`). One `kern-inventory` process reads what `resolve-kern` reads and the request's inventory section, resolves the records again, finds every witness, settling each candidate text through one settled-window walk per configuration that it keeps for the run, and answers a summary line and then the document's bytes, which `KernInventory` carries beside the process's resident peak. A test hands it a stand-in settler's answers in place of the kernel (`kernel_io.settle_answers_json`).

The settlement and replay functions share the memoized spec dump. `replay_strings` is the enumeration-completeness check, which every build runs from `ams-build` at its own length (`engine/build-blood/table_gates.blood`) and `engine/tools/deep_replay.py` runs here at a greater one. A `replay-strings` process reads the settlement TSVs the build wrote and walks every text up to the maximum length, or only the texts naming the families the caller says changed, checking each window against the kernel's own settlement, every named configuration in one process. A disagreement raises `ReplayDisagreement` with the kernel's message, which names the configuration, the window and the text. The settlement functions are the tests' way to the kernel's settlement; what ships settles in the kernel's own code. `settle_cases` is the raw form. It writes one tab-separated case line per independent window (`case_line` writes one) and returns the kernel's full trace for each. It checks the case result count and that each output line starts with its case line verbatim, and decodes each distinct result once however many windows returned it. `settle_sequences` settles whole texts for the tests; the explain and probe command lines settle in `ams-build` (`engine/pipeline/build_exec.py`). The subcommand takes independent windows, but a sequence's next left context is the previous window's result, so a batch of sequences advances in waves: every sequence's first position, then every second position using the first wave's results. Boundary positions are settled locally because their results are model constants. `settle_codepoints` settles one text. The CLI writes boundary tokens as `edge`, `space`, `zwnj`, `namer-dot` and `unknown`. The guard parser converts them to the `RightToken` constants in `settle`, so consumers never confuse these model tokens with glyph names such as `uni200C` or `periodcentered`.

The codecs between the transport lines and the pipeline's model types live here too, because every settlement caller needs them: `case_line` for case lines, and `trace_of` for case results. A window the kernel refuses returns `{raise, message}`. That becomes a `settle.SettleError` carrying the kernel's error code as its bucket and its message verbatim, so a caller can sort refusals without parsing text. Any other malformed case result means the kernel interface itself is wrong and raises `KernelRunError`.

Every invocation is waited for up to a limit, and one that has not answered by then is killed and raises `KernelRunError` (`_run_kernel`'s `timeout`). The verbs that answer in seconds or minutes at any alphabet size wait `TIMEOUT`. `build-tables` and `replay-strings` grow with the alphabet, so each derives its limit at the call from the size of the spec's alphabet (`build_tables_timeout`, `replay_timeout`), and neither waits less than `TIMEOUT`.

Every invocation's result is checked strictly against the CLI contract. Exit 2 is a usage error, which for a well-formed invocation means the subcommand is missing or the flag sets on the two sides have diverged. Any other nonzero exit is the kernel rejecting its inputs. Output on stderr after a clean exit is a failure unless timings were requested. In that case every `[t]` line is copied to this process's stderr verbatim, so the cycle journal records the kernel's per-configuration wall-clock times the same way it records Python's, and any other stderr line is still a failure. `build-tables` writes files and reports its digests on stdout, one JSON object per line, and the configurations they name are checked against the ones requested. `guard-sweep` writes every verdict to stdout as TSV, which is parsed strictly.
"""

from __future__ import annotations

import contextlib
import fcntl
import functools
import hashlib
import io
import json
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from concurrent.futures import Future
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, Any

from engine.pipeline import conform, every_set, kernel_io, labels, settle, table
from engine.pipeline.model import (
    CellId,
    GlyphRecord,
    Provenance,
    ResolvedSpec,
    Settled,
    feature_config_token,
    kern_glyph_cell,
)
from engine.pipeline.table import DecisionTable, JoinTable
from engine.tools import blood_build, build_record, memory_budget
from engine.tools.peak_rss import ReapedPeaks, reap_peaks_bytes

REPO_ROOT = Path(__file__).resolve().parents[2]
PACKAGE = "ams-kernel"
BINARY = blood_build.binary(PACKAGE)
# What `build_table_files` and `replay_strings` add to the environment of the `build-tables` and `replay-strings` processes they spawn on macOS (`_allocator_environment`), the pipeline's two kernel verbs whose memos grow through doublings into tables of gigabytes. The string replay and each deep replay unit (`engine/tools/deep_replay.py`) run through `replay_strings`. `MallocLargeCache=0` turns off the allocator's cache of freed large allocations, so a table that a memo, the enumeration's base index or its item table outgrows goes back to the system when it is freed, rather than staying resident and in the footprint until the kernel reclaims it at a time of its own choosing. The tables and a walk's counts are the same either way. The readings behind the table build's terms below, REPLAY_PEAK_BYTES and `deep_replay.DEEP_REPLAY_PEAK_BYTES` are taken with it set.
KERNEL_ALLOCATOR_ENVIRONMENT = {"MallocLargeCache": "0"}
# What the one `build-tables` process of a table build is booked at whatever its width: the first term of `table_build_booking_bytes`, to which each configuration in flight adds a TABLE_BUILD_SLOT_BYTES. The two are set together, so that the booking lies above every reading of the build's peak, the higher of its resident and footprint lines. The readings, over the whole alphabet with the Blood 0.0.22 kernel on the 18-core M5 Pro 48 GiB MacBook Pro, are of the six configurations without the table `every-set` (`engine/tools/memory_series.py` with `--kernel-threads`), 5.66 GB one wide, 6.18 GB two wide and 7.36 GB six wide, and of whole builds, which make that table too, 8.35 GB six wide at the most (the kernel-build row of `make job-costs`). Three to five wide have no reading of their own. Between two readings the peak rises by at most 0.52 GB a configuration, and the slot is that rounded up to the tenth. The base is the one-wide reading less a slot, 5.06 GB, with a twentieth of that reading for the spread between runs, rounded up to the tenth. Both err high, because a term that errs low can put the machine into swap while one that errs high only narrows a build. Take the readings again when the alphabet grows or a change to the kernel moves the kernel-build row.
TABLE_BUILD_BASE_BYTES = 5_400_000_000
# What each configuration in flight adds to a table build's booking: the divisor of `kernel_threads_default`. TABLE_BUILD_BASE_BYTES's comment has the readings and the rule.
TABLE_BUILD_SLOT_BYTES = 600_000_000
# What `table_build_booking_bytes` books for a build of the whole settlement set at the configuration count, the width of a bare run_build and of a cycle's on the 48 GiB machines; `engine/test_memory_budget.py` checks that the two agree, so it moves with either term and with EVERY_SET_BYTES. `make job-costs` compares every build step since its commit with it, and an overrun means a build outgrew what its width books, so the terms need re-measuring. The reading it compares is the higher of the build step's resident peak and the table build's peak footprint, which run_build writes on its `[t] kernel_build_tables` line; the resident line leaves out what the memory compressor holds of the build. A record without a footprint, which includes every build on Linux, where an exited process's footprint cannot be read, reads its resident line alone.
TABLE_BUILD_PEAK_BYTES = 10_400_000_000
# What one configuration's length-4 string replay holds: one walk of the `replay-strings` process that walks every configuration as a thread (`engine/build-blood/table_gates.blood` starts it in a whole build). `run_build_exec.replay_threads` divides the machine's memory by it for the replay's width, the number of walks that run at once. The walk takes its texts a last symbol at a time (`engine/kernel-blood/replay.blood`), so it holds one unit's walk memo and engine memos, released after each unit, beside the side memo of the windows that cross units; its engine keeps its prospect and candidate memos unbounded within the unit, because only a table build's enumeration sets a ceiling on them. The walks share the parsed spec, and each loads one settlement TSV and builds its own engine. Nothing is subtracted before the division: the replay starts after the `build-tables` process has exited, so no configuration's memo is alive. The readings are the replay-walk row of `make job-costs`, the kernel process's resident peak divided by the walks it ran at once (`run_build._record_pools`): at most 0.05 GB a walk on the 18-core M5 Pro 48 GiB MacBook Pro. A re-measured value is the highest reading plus a quarter, rounded up to the tenth of a gigabyte. This one lies above what that rule gives, and the difference narrows no replay on the fleet machines. It errs high because a per-unit cost that errs low can put the machine into swap while one that errs high only narrows a pool, and the headroom also covers neighbors no term subtracts: the replay shares the build's process tree with the shipped-order walks, one kernel process each with a small, flat working set (`run_build_exec.core_bound_threads` sizes them; the largest reads 0.11 GB), with this Python process, and with `ams-build run` (`engine/build-blood/run_build.blood`), which reads the tables' answer, packs the window rows and makes the fonts: it mints, kerns and gates the glyphs, emits, compiles Senior Regular and Bold, reads both back and keeps or builds the kern inventory. It is spawned with KERNEL_ALLOCATOR_ENVIRONMENT set, so the pages one phase frees go back to the system before the next allocates. Over the live build's tables, reused, on the 18-core M5 Pro 48 GiB MacBook Pro in Low Power Mode, its peaks read 0.57 GB resident and 0.26 GB of footprint. The build-driver row of `make job-costs` keeps the footprint of every build's. The gates that follow it run one process at a time, and the kern inventory's position check among them, one `ams-sweep check-inventory` process, holds about 0.12 GB for a tenth of a second on the same machine (measured under `/usr/bin/time -l`). What the estimate leaves over the readings at six walks, 2.1 GB, holds that process's peaks. The criterion is that both fleet machines replay every settlement configuration in one round, alone and in a gated cycle with gate:make-test's pytest pool running; `engine/test_memory_budget.py` and `engine/test_artifact_cycle.py` check it. Re-measure it whenever the alphabet grows, `run_build_exec.REPLAY_MAX_LENGTH` changes, or what a unit holds changes shape.
REPLAY_PEAK_BYTES = 400_000_000


# What the table `every-set` adds to a build that makes it (`every_set.ASKED`), at any width: its enumeration, its fold and its replay, on a thread of its own in no worker slot, from before the first configuration starts to after the last one is written (`build_all` in `engine/kernel-blood/table_build.blood`). It is enumerated over its own derived alphabet with no memo shared, and takes no part in the exchange, so nothing it holds is in another term. The readings, with TABLE_BUILD_BASE_BYTES's kernel, alphabet and machine, are of `default` alone one wide, 1.44 GB resident, and of `default` with this table beside it, 2.55 GB, so the table adds 1.11 GB; six wide the whole build reads 0.99 GB more with it than without. The value is the higher of the two plus a quarter, rounded up to the tenth. It is a part of TABLE_BUILD_PEAK_BYTES, since a build of the whole settlement set asks for the table, and engine/test_memory_budget.py checks that the two agree.
EVERY_SET_BYTES = 1_400_000_000


def every_set_bytes(configs: int) -> int:
    """What a table build of `configs` configurations books for the table `every-set`: `EVERY_SET_BYTES` for the whole settlement set once builds ask for the table (`every_set.asked`), and nothing otherwise."""
    return EVERY_SET_BYTES if every_set.asked(conform.SETTLEMENT_CONFIGS[:configs]) else 0


def table_build_booking_bytes(width: int, *, configs: int) -> int:
    """The memory a table build of `configs` configurations at `width` worker slots is booked at, which `kernel_threads_default` fits to the machine and `TABLE_BUILD_PEAK_BYTES` states for the whole settlement set at the configuration count: `TABLE_BUILD_BASE_BYTES`, a `TABLE_BUILD_SLOT_BYTES` for each configuration in flight, at most `configs` of them, and what the table `every-set` adds in a build that makes it (`every_set_bytes`)."""
    return TABLE_BUILD_BASE_BYTES + min(width, configs) * TABLE_BUILD_SLOT_BYTES + every_set_bytes(configs)


def kernel_threads_default(*, configs: int, total_bytes: int | None = None) -> int:
    """The number of table-build worker slots this machine has memory for, for a build of `configs` configurations: the widest width up to `configs` whose `table_build_booking_bytes` fits the machine's memory, less the reserve `memory_budget` states, floored at one. It is `memory_budget.how_many_fit` over `TABLE_BUILD_SLOT_BYTES`, with `TABLE_BUILD_BASE_BYTES` and what `every-set` books (`every_set_bytes`) taken off first. `AMS_KERNEL_THREADS` overrides the arithmetic whenever it is set.

    A stated width is floored at one and not capped here, because the configuration count and the usable cores are not memory facts. `table_build_exec.table_build_threads` and the cycle's `artifact_cycle.kernel_threads_budget` apply those caps, since this module names no configuration. A value that is not a bare count (a typo, a `GB` suffix, an empty variable) raises instead of falling back to the arithmetic. `AMS_TOTAL_MEMORY_BYTES` ignores such a value, because it only reproduces another machine. This variable is what someone sets to keep a build out of swap, and a width they did not ask for defeats that. `total_bytes` is a keyword so a test can compute the width for an invented machine. The alternative, `importlib.reload`, re-runs module scope, resets `_BUILT` and deletes the live `_SPEC_DUMPS` directories under a caller still holding a `spec_path`. `configs` comes from the caller for the same reason, so no width is computed at import.

    Nothing runs beside the fan-out, a cycle's table build included, since gate:make-test starts only once the build gate has passed. Callers use this function instead of calling `how_many_fit` themselves, which would duplicate the override branch.
    """
    stated = os.environ.get("AMS_KERNEL_THREADS")
    if stated is not None:
        try:
            return max(1, int(stated))
        except ValueError:
            raise RuntimeError(
                f"AMS_KERNEL_THREADS={stated!r} is not a width: it takes a bare decimal count of configurations to hold in flight, and leaving it unset is what asks for the width this machine's own memory derives."
            ) from None
    return memory_budget.how_many_fit(
        TABLE_BUILD_SLOT_BYTES,
        coresident_bytes=TABLE_BUILD_BASE_BYTES + every_set_bytes(configs),
        cap=configs,
        total_bytes=total_bytes,
    )


def describe_kernel_threads(*, configs: int, total_bytes: int | None = None) -> str:
    """`kernel_threads_default`'s arithmetic for a build of `configs` configurations, with nothing beside it, as one clause for `run_build --help`, so a reader can check where the derived width comes from. `AMS_KERNEL_THREADS` is left out, because the help names it beside the clause."""
    return memory_budget.describe_fit(
        TABLE_BUILD_SLOT_BYTES,
        coresident_bytes=TABLE_BUILD_BASE_BYTES + every_set_bytes(configs),
        cap=configs,
        total_bytes=total_bytes,
    )


def replay_threads_default(*, total_bytes: int | None = None) -> int:
    """The number of settlement configurations the string replay walks at once, as far as memory decides: how many walks its one kernel process runs. `AMS_REPLAY_THREADS` overrides the arithmetic whenever it is set. Otherwise `memory_budget.how_many_fit` divides the machine's memory, less the reserve that policy states, by `REPLAY_PEAK_BYTES`, floored at one. Nothing else is subtracted: a replay loads one settlement TSV and builds its own engine after the `build-tables` process has exited. The configuration-count and usable-core caps are applied by `run_build_exec.replay_threads` and the cycle's `artifact_cycle.replay_threads_budget`, since this module names no configuration. A stated width is floored at one and not capped here, and a value that is not a bare count raises, for the same reason as with `AMS_KERNEL_THREADS`.

    `total_bytes` is a keyword so a test can compute the width for an invented machine. On every fleet machine the configuration count is smaller than the memory answer, so the memory term only matters on a smaller machine.
    """
    stated = os.environ.get("AMS_REPLAY_THREADS")
    if stated is not None:
        try:
            return max(1, int(stated))
        except ValueError:
            raise RuntimeError(
                f"AMS_REPLAY_THREADS={stated!r} is not a width: it takes a bare decimal count of settlement configurations to replay at once, and leaving it unset is what asks for the width this machine's own memory derives."
            ) from None
    return memory_budget.how_many_fit(REPLAY_PEAK_BYTES, total_bytes=total_bytes)


# How long a kernel call that answers in seconds or minutes at any alphabet size is waited for before `_run_kernel` kills it: `settle-cases`, `guard-sweep`, a whole build's `witness-rules`, `replay-emitted` and `ligature-outgoing` (`run_build_exec.request_document`), a build, and the first run after it. A limit is there to stop a kernel that has hung, not to bound a slow one, and a call it kills records nothing. So `build-tables` and `replay-strings`, whose time grows with the alphabet, derive their limits from it at the call (`build_tables_timeout`, `replay_timeout`), and neither waits less than this.
TIMEOUT = 1800
# The factor between the duration `build_tables_timeout` or `replay_timeout` scales from a measurement and the limit it returns. It covers what the scaling leaves out: the 12-core M4 Pro Mac mini, which has no measured duration; a call that shares its cores with another pool; and for the replay, the growth in what a text costs as the tables grow, which the full-alphabet projection puts at up to 1.3 times. A limit set too low kills a healthy call and loses its whole work, while one set too high only delays the error a hung kernel gets, so the margin errs high.
KERNEL_TIMEOUT_MARGIN = 3
# The alphabet the two measured durations below were taken over: the 44-rune alphabet's 34 letters and three boundary tokens (`labels.spec_alphabet`).
MEASURED_SYMBOLS = 37
# An upper bound on the whole-set table build at MEASURED_SYMBOLS, measured on another kernel: one `build-tables` over every settlement configuration one wide took 432.2 s on the 18-core M5 Pro 48 GiB MacBook Pro (#511). Every wider build of the same alphabet took less.
BUILD_TABLES_SECONDS = 432.2
# How the table build's time grows with the alphabet: as the symbol count to this power, the number of slots in a window (its input, its left and four rights). It gives the 35th, 36th and 37th symbols 19.0%, 18.4% and 17.9% more time, against the 16.4%, 15.5–16.3% and 18.8% that fresh builds of the same code grew by when ·Jay, ·Ye and ·Way were added, and from 37 symbols to the full alphabet's 47 it gives 4.2 times, above the 3.6 to 3.8 times that is the pessimistic projection of that growth.
BUILD_TABLES_GROWTH = 6
# What one text costs the replay at MEASURED_SYMBOLS: the slowest of five walks over every text at maximum length 5, one configuration each, run at once in one `replay-strings` process at a memo ceiling of 7,340,032 windows on the 18-core M5 Pro 48 GiB MacBook Pro, 71,270,177 texts in 542.3 s (#495). The build's own replay at maximum length 4 costs less a text: 11.3 s for 2,141,490 texts at most, in REPLAY_PEAK_BYTES's wide run with ·He in the alphabet.
REPLAY_TEXT_SECONDS = 542.3 / 71_270_177
# A build replaces the binary whenever it compiles. So a build in one process can make another process's exec miss the file for an instant, and can end the first-exec scan of the file it removes: syspolicyd holds a new file's first run until its scan ends, and a scan that finds the path gone ends in a Gatekeeper termination of every process waiting on it, each an exit of -9 with empty stderr. This lock orders them: a build holds it exclusively for the whole compile and the new binary's first run (`_finish_first_exec_scan`), so no scan is in flight when the next build starts, and an invocation holds it shared for the spawn only, never for the run. `build_binary` is how every build in the repository takes it, `make kernel-build` included; a `blood build` typed by hand takes no lock.
LOCK_PATH = blood_build.relink_lock(PACKAGE)
# How many lines of a failed build's stderr the exception includes: the compiler reports the error in its last few lines.
BUILD_TAIL_LINES = 20
# On by default: the third join-count term is scored by the follower's simulated transition instead of junction-bearing candidacy. `AMS_SIMULATED_PROSPECT=0` turns it off for a comparison run. It is read at call time, so a test may monkeypatch it; a caller that wants one named mode set regardless passes `SettlementModes`.
SIMULATED_PROSPECT_DEFAULT = os.environ.get("AMS_SIMULATED_PROSPECT", "1") != "0"
# On by default: follower prefers are evaluated over the settled position's real shifted slots (follower prefer right1 = position right2, right2 = position right3, right3 = position right4) instead of pinning every slot past the follower prefer's own right1 to UNKNOWN, so a chained follower prefer resolves inside the window instead of firing optimistically wherever its then: hop read the pin. `AMS_FOLLOWER_PREFER_SLOTS=0` is the comparison state. It is a module attribute read at call time, like SIMULATED_PROSPECT_DEFAULT.
FOLLOWER_PREFER_SLOTS_DEFAULT = os.environ.get("AMS_FOLLOWER_PREFER_SLOTS", "1") != "0"
# On by default: deep window slots are enumerated at class grain, one row per outcome fiber, expanded back to labels for every fold-side consumer. It is a kernel invocation flag passed by `mode_flags` like the two defaults above, read at call time, with `AMS_DEEP_CLASSES=0` the label-grain comparison state. `class_grain` states the grain rule the kernel applies.
DEEP_CLASSES_DEFAULT = os.environ.get("AMS_DEEP_CLASSES", "1") != "0"
# The semantics flags a fixpoint's shape depends on, each as (the kernel flag that turns it off, the module holding the default, the attribute name). The module is named instead of closed over so a later call reads a monkeypatched attribute. Only a flag that is off appears on the command line, so the default modes invoke the subcommand with none.
SETTLEMENT_FLAGS = (
    ("--candidacy-prospect", sys.modules[__name__], "SIMULATED_PROSPECT_DEFAULT"),
    ("--follower-prefer-slots-off", sys.modules[__name__], "FOLLOWER_PREFER_SLOTS_DEFAULT"),
)
MODE_FLAGS = (
    *SETTLEMENT_FLAGS,
    ("--deep-classes-off", sys.modules[__name__], "DEEP_CLASSES_DEFAULT"),
)
GUARD_TAIL_TOKENS = {
    token.kind: token for token in (settle.EDGE, settle.SPACE, settle.ZWNJ, settle.NAMER_DOT, settle.UNKNOWN)
}
FormationGuard = settle.FormationGuard
# How many windows one `settle-cases` invocation takes on the sequence path, where every case result is a whole decoded trace. A spawn with its spec load costs about nine milliseconds and a case about fifteen microseconds to settle and serialize, so at this size the spawn is under a quarter of a batch's kernel time, while the decoded traces, each under a kilobyte of text, stay bounded.
SETTLE_CASE_BATCH_SIZE = 2048

_BUILT = False
# The stamp for a window enumeration that is not kept. `build-tables` always writes the windows payload, whose head is where a caller reads the rules and cells back from, and always requires a stamp for that head. A caller with no fingerprint over the rune files has no stamp to give, so it passes this word and keeps no payload: this module's `build_tables` reads a payload file in a scratch directory it deletes, so the word never reaches an artifact.
UNSTAMPED_WINDOWS = "unstamped"

# One scratch dump per live spec, keyed on identity. Each entry holds the spec itself so its id cannot be reused while the entry exists. A dump costs about ten milliseconds and a couple of hundred kilobytes, which the settlement functions would otherwise pay on every invocation. The cap is small because the callers that matter hold one spec, and eviction deletes the dump's directory.
_SPEC_DUMPS: OrderedDict[int, tuple[ResolvedSpec, tempfile.TemporaryDirectory | None, Path]] = OrderedDict()
_SPEC_DUMPS_CAP = 4
_SPEC_DUMPS_LOCK = threading.Lock()

# The same structure for the guard verdicts, which cost a kernel invocation instead of a file write.
_GUARD_SWEEPS: OrderedDict[int, tuple[ResolvedSpec, FormationGuard]] = OrderedDict()
_GUARD_SWEEPS_CAP = 4
_GUARD_SWEEPS_LOCK = threading.Lock()


def build_tables_timeout(symbols: int) -> float:
    """How long one `build-tables` call over an alphabet of `symbols` symbols is waited for: `KERNEL_TIMEOUT_MARGIN` times `BUILD_TABLES_SECONDS` scaled by `symbols` over `MEASURED_SYMBOLS` to the `BUILD_TABLES_GROWTH` power, and at least `TIMEOUT`. It takes no width or configuration count, because the duration it scales is the whole set one wide, the slowest form the build runs in."""
    scaled = BUILD_TABLES_SECONDS * (symbols / MEASURED_SYMBOLS) ** BUILD_TABLES_GROWTH
    return max(float(TIMEOUT), KERNEL_TIMEOUT_MARGIN * scaled)


def replay_timeout(*, symbols: int, max_length: int, configs: int, threads: int, last: bool) -> float:
    """How long one `replay-strings` call is waited for: `KERNEL_TIMEOUT_MARGIN` times what its walks take at `REPLAY_TEXT_SECONDS` a text, and at least `TIMEOUT`. A walk covers every text of length 1 to `max_length` over `symbols` symbols, or with `last` the texts ending in one of them; a family list only narrows that, so the limit counts every text. A call's workers each walk their configurations one after another, so it takes as many walks' time as the most configurations one worker walks: `configs` over the width, rounded up, where the width is the smallest of `threads`, `configs` and the usable cores, as the kernel caps it."""
    texts = sum(symbols ** (length - 1 if last else length) for length in range(1, max_length + 1))
    width = max(1, min(threads, configs, memory_budget.usable_cores()))
    rounds = -(-configs // width)
    return max(float(TIMEOUT), KERNEL_TIMEOUT_MARGIN * REPLAY_TEXT_SECONDS * texts * rounds)


class KernelBuildError(RuntimeError):
    """The compiler is absent or the kernel did not build. Distinct from a run failure, which is a binary that exists and answered badly."""


class KernelRunError(RuntimeError):
    """The binary refused the invocation, exited nonzero, reported an error on a clean exit, or left a stream unwritten."""


def _source_paths() -> list[Path]:
    return blood_build.source_paths(REPO_ROOT, PACKAGE)


def sources_digest() -> str:
    """The digest of what the binary is built from (`blood_build.sources_digest`)."""
    return blood_build.sources_digest(REPO_ROOT, PACKAGE)


def code_digest() -> str:
    """`sources_digest` without the sources' whole-line comments, which the build keys leave out."""
    return blood_build.code_digest(REPO_ROOT, PACKAGE)


def runs_other_code() -> bool:
    """Whether the binary is missing, or was built from sources that differ from the ones on disk in more than comments (`build_record.same_code`): what a caller that builds nothing refuses. An edit to comments alone moves no build key, so a pass over it builds no binary."""
    record = build_record.record_path(BINARY)
    return not (
        build_record.current(BINARY, record, sources_digest())
        or build_record.same_code(BINARY, record, code_digest())
    )


def build_binary(*, capture: bool = True) -> None:
    """Build the kernel in release mode, through `blood_build.build`, holding the binary relink lock exclusively through the build and the new binary's first run. Checking that the binary exists is not enough, because a stale binary sits at the same path as a fresh one; building makes sure the sources on disk are what runs. A build of a current binary takes a fraction of a second; `ensure_built` runs it once per process. With `capture` false, the compiler writes to this process's stdout and stderr as it runs, and a failure's exception quotes none of it."""
    try:
        with _relink_lock(fcntl.LOCK_EX):
            finished = blood_build.build(
                binary=BINARY,
                record=build_record.record_path(BINARY),
                package=PACKAGE,
                sources=sources_digest,
                paths=_source_paths,
                first_run=_finish_first_exec_scan,
                capture=capture,
                timeout=TIMEOUT,
                code=code_digest,
            )
    except (
        blood_build.BloodError,
        build_record.SourcesMovedError,
        build_record.NoBinaryError,
        FileNotFoundError,
        PermissionError,
    ) as error:
        raise KernelBuildError(f"the kernel did not build: {error}") from None
    except subprocess.TimeoutExpired as error:
        raise KernelBuildError(
            f"blood gave no answer within {TIMEOUT} seconds on {' '.join(error.cmd)}"
        ) from None
    if finished.returncode != 0:
        if not capture:
            raise KernelBuildError(f"the kernel did not build (blood exited {finished.returncode})")
        errors = finished.stderr.decode(errors="replace").strip().split("\n")
        tail = "\n".join(errors[-BUILD_TAIL_LINES:])
        raise KernelBuildError(f"the kernel did not build (blood exited {finished.returncode}):\n{tail}")


def _finish_first_exec_scan() -> None:
    """Run the new binary with no arguments, to which the kernel answers with its usage and exit 2, and wait for it to exit. The process cannot exit before the file's first-exec scan ends, so the caller, which holds the relink lock exclusively, keeps every other build from replacing the file during the scan (`LOCK_PATH`). Raises `KernelRunError` for a missing binary, a run that has not answered within `TIMEOUT`, or any other exit."""
    arguments = [str(BINARY)]
    try:
        finished = subprocess.run(arguments, capture_output=True, timeout=TIMEOUT)
    except FileNotFoundError:
        raise _no_binary() from None
    except subprocess.TimeoutExpired:
        raise _no_answer(arguments, "its first run", TIMEOUT) from None
    if finished.returncode != 2:
        errors = finished.stderr.decode(errors="replace").strip()
        raise KernelRunError(f"the kernel exited {finished.returncode} on its first run: {errors}")


class _RelinkLock:
    def __init__(self, mode: int) -> None:
        self._mode = mode
        self._handle = None

    def __enter__(self):
        LOCK_PATH.parent.mkdir(parents=True, exist_ok=True)
        self._handle = LOCK_PATH.open("w")
        fcntl.flock(self._handle, self._mode)
        return self

    def __exit__(self, *_exc) -> None:
        assert self._handle is not None
        fcntl.flock(self._handle, fcntl.LOCK_UN)
        self._handle.close()


def _relink_lock(mode: int) -> _RelinkLock:
    return _RelinkLock(mode)


def _spawn_kernel(
    arguments: list[str],
    *,
    stdin: int | None,
    env: Mapping[str, str] | None = None,
    pass_fds: Sequence[int] = (),
) -> subprocess.Popen:
    """Spawn the binary with the relink lock held shared for the spawn only, the moment a concurrent build could make the path disappear, so the caller waits without the lock and a long enumeration never blocks a build elsewhere. `stdin` is the child's standard input as `subprocess.Popen` takes it: `subprocess.PIPE` for a pipe the caller writes through `communicate`, a descriptor the child reads, or None for this process's own. With `env`, the child runs with that environment instead of this process's. `pass_fds` are the descriptors the child inherits at their own numbers (`_InheritedPipes`); `subprocess` closes every other descriptor in the child, so a child spawned beside another call's never holds that call's pipes. Raises `KernelRunError` for a missing binary."""
    try:
        with _relink_lock(fcntl.LOCK_SH):
            return subprocess.Popen(
                arguments,
                stdin=stdin,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=env,
                pass_fds=pass_fds,
            )
    except FileNotFoundError:
        raise _no_binary() from None


def _no_binary() -> KernelRunError:
    return KernelRunError(
        f"no kernel binary at {BINARY} — run `make kernel-build` first, or let the caller's build_binary() build it"
    )


def _no_answer(arguments: list[str], verb: str, timeout: float) -> KernelRunError:
    return KernelRunError(
        f"the kernel gave no answer within {timeout:.0f} seconds on {verb} ({' '.join(arguments)})"
    )


def _run_kernel(
    arguments: list[str], verb: str, stdin: bytes | None = None, *, timeout: float
) -> subprocess.CompletedProcess:
    """Run the binary to completion (`_spawn_kernel`) and return its exit code and output, waiting at most `timeout` seconds, the limit the caller states for its verb. With `stdin`, the child's stdin carries those bytes and is then closed. Raises `KernelRunError` for a missing binary or a call that has not answered within `timeout`, after killing it."""
    process = _spawn_kernel(arguments, stdin=subprocess.PIPE if stdin is not None else None)
    try:
        stdout, stderr = process.communicate(stdin, timeout=timeout)
    except subprocess.TimeoutExpired:
        process.kill()
        process.communicate()
        raise _no_answer(arguments, verb, timeout) from None
    return subprocess.CompletedProcess(arguments, process.returncode, stdout, stderr)


def _allocator_environment() -> dict[str, str] | None:
    """The environment `build_table_files` and `replay_strings` spawn their kernel process with: on macOS this process's environment and `KERNEL_ALLOCATOR_ENVIRONMENT`, elsewhere None, which leaves the child this process's own."""
    return {**os.environ, **KERNEL_ALLOCATOR_ENVIRONMENT} if sys.platform == "darwin" else None


def _write_all(descriptor: int, view: memoryview) -> None:
    while view:
        view = view[os.write(descriptor, view) :]


def _feed_bytes(data: bytes) -> Callable[[int], None]:
    """An `_InheritedPipes` input that writes `data` whole through a view of it, so however many pipes carry one object, none copies it."""

    def write(descriptor: int) -> None:
        _write_all(descriptor, memoryview(data))

    return write


class _InheritedPipes:
    """The inputs one kernel process reads through pipes it inherits, so none reaches the disk. `inputs` maps each input's label to the function that writes it into a descriptor without closing it (`_feed_bytes`). Each input gets its own `os.pipe()`, whose two descriptors no child inherits unless it is named to the spawn; the read end goes to the child through `pass_fds`, which keeps its number, so the child opens it as `path(label)`, `/dev/fd/<number>`, except the input `stdin` names, which is the child's standard input. Since `subprocess` closes every descriptor outside `pass_fds` in a child, calls spawning at once from several threads never hand one child another call's write end, which would keep that call's pipe from ever ending.

    `_run_kernel_reaped` runs it. This process closes its read ends right after the spawn, and after a failed spawn too (`close_read_ends`): a read end it kept would keep a child that exits early from breaking the pipe, and the writer would block for good. Then one daemon thread a pipe writes its input and closes the write end (`start`), so a writer an interrupted call leaves never holds the interpreter open. Each writer takes its write end from this object under a lock as it begins, so every write end has one owner, the writer that took it or this object, and only its owner closes it. A broken pipe ends a writer quietly, since the child has exited or closed the pipe, as `replay-emitted` does at its disagreement limit, and the child's exit status says why; Python ignores SIGPIPE, so the write raises `BrokenPipeError` instead of ending the process. Once the child is reaped, every writer is joined (`finish`): a writer that failed any other way fails the call, and a child that exited 0 must not have broken any input's pipe, so every writer wrote all of its input into its pipe. That checks what was written, not what the child read: an input that fits in a pipe's buffer is written whole whether or not the child reads it. A wait that ends in an exception kills and reaps the child, then closes every write end no writer has taken and joins every writer that took one (`abort`), so none is left blocked and no writer outlives the call; a writer whose start the exception cut short before it took its write end finds it closed and ends without writing. As a context manager it closes, on exit, every descriptor no writer has taken over, so a call that never spawns leaks none.
    """

    def __init__(self, inputs: Mapping[str, Callable[[int], None]], *, stdin: str | None = None) -> None:
        self._inputs = dict(inputs)
        self._stdin = stdin
        self._read: dict[str, int] = {}
        self._write: dict[str, int] = {}
        self._lock = threading.Lock()
        self._writers: dict[str, threading.Thread] = {}
        self._broken: list[str] = []
        self._failures: list[tuple[str, BaseException]] = []
        try:
            for label in self._inputs:
                self._read[label], self._write[label] = os.pipe()
        except BaseException:
            self.close()
            raise

    def __enter__(self) -> _InheritedPipes:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def path(self, label: str) -> str:
        """The path the child opens one input's pipe at."""
        return f"/dev/fd/{self._read[label]}"

    @property
    def stdin(self) -> int | None:
        """The read end the child takes as its standard input, as `_spawn_kernel` takes `stdin`."""
        return None if self._stdin is None else self._read[self._stdin]

    @property
    def pass_fds(self) -> tuple[int, ...]:
        """The read ends the child inherits at their own numbers."""
        return tuple(descriptor for label, descriptor in self._read.items() if label != self._stdin)

    def close_read_ends(self) -> None:
        while self._read:
            _label, descriptor = self._read.popitem()
            os.close(descriptor)

    def start(self) -> None:
        for label in list(self._write):
            writer = threading.Thread(target=self._run, args=(label,), name=f"input {label}", daemon=True)
            writer.start()
            self._writers[label] = writer

    def _run(self, label: str) -> None:
        with self._lock:
            descriptor = self._write.pop(label, None)
            if descriptor is None:
                return
            self._writers[label] = threading.current_thread()
        try:
            try:
                self._inputs[label](descriptor)
            finally:
                os.close(descriptor)
        except BrokenPipeError:
            self._broken.append(label)
        except BaseException as error:
            self._failures.append((label, error))

    def join(self) -> None:
        for writer in list(self._writers.values()):
            writer.join()

    def abort(self) -> None:
        """Close every write end no writer has taken, then join every writer, for a wait that ended in an exception, which may have cut a writer's start short."""
        self._close_write_ends()
        self.join()

    def finish(self, verb: str, returncode: int) -> None:
        """Join every writer once the child is reaped, then raise `KernelRunError` for a writer that failed other than on a broken pipe, naming its input, or for a broken pipe under a child that exited 0, which ended without taking every byte."""
        self.join()
        if self._failures:
            label, error = self._failures[0]
            raise KernelRunError(f"{label}: {error}") from error
        if returncode == 0 and self._broken:
            raise KernelRunError(
                f"the kernel exited 0 on {verb} without reading all of {', '.join(sorted(self._broken))}"
            )

    def close(self) -> None:
        self.close_read_ends()
        self._close_write_ends()

    def _close_write_ends(self) -> None:
        with self._lock:
            while self._write:
                _label, descriptor = self._write.popitem()
                os.close(descriptor)


def _run_kernel_reaped(
    arguments: list[str],
    verb: str,
    *,
    timeout: float,
    env: Mapping[str, str] | None = None,
    pipes: _InheritedPipes | None = None,
    payloads: PayloadPipes | None = None,
) -> tuple[subprocess.CompletedProcess, ReapedPeaks]:
    """`_run_kernel` with the child's inputs on inherited pipes or none, returning beside the result the child process's own resident peak and peak footprint in bytes (`peak_rss.reap_peaks_bytes`), either None where it cannot be read. `communicate` reaps the child with `waitpid`, which discards its resource usage and its footprint, so this drains each pipe on a thread of its own and, once both are closed, waits for the child's exit, reads its peak footprint and reaps it with `os.wait4`. The kernel starts no process of its own, so both figures are the kernel's. `env` is the child's environment, as `_spawn_kernel` takes it. With `pipes`, the child inherits their read ends and their writers run while it does, and once it is reaped they are joined and checked (`_InheritedPipes`); without them, it inherits this process's standard input. With `payloads`, the child also inherits the write end of each payload's pipe, and this process closes its own copies right after the spawn, and after a failed spawn too, so each payload's reader meets end of file when the child exits (`PayloadPipes`). Raises `KernelRunError` for a missing binary, for a timeout after killing the child, or for an input whose writer failed, or whose pipe broke under a child that exited 0. An interrupt while it waits kills and reaps the child before it propagates, and then closes every write end no writer has taken and joins the writers (`_InheritedPipes.abort`), so no kernel process outlives its caller's cleanup, which for a call with `payloads` includes waiting for each payload's reader (`stream_payloads`), and no writer outlives the call."""
    try:
        process = _spawn_kernel(
            arguments,
            stdin=pipes.stdin if pipes is not None else None,
            env=env,
            pass_fds=(
                *(pipes.pass_fds if pipes is not None else ()),
                *(payloads.pass_fds if payloads is not None else ()),
            ),
        )
    finally:
        if pipes is not None:
            pipes.close_read_ends()
        if payloads is not None:
            payloads.close_write_ends()
    assert process.stdout is not None and process.stderr is not None
    drained: dict[str, bytes] = {}

    def drain(name: str, stream: IO[bytes]) -> None:
        with stream:
            drained[name] = stream.read()

    readers = [
        threading.Thread(target=drain, args=("stdout", process.stdout), daemon=True),
        threading.Thread(target=drain, args=("stderr", process.stderr), daemon=True),
    ]
    deadline = time.monotonic() + timeout
    try:
        if pipes is not None:
            pipes.start()
        for reader in readers:
            reader.start()
        for reader in readers:
            reader.join(max(0.0, deadline - time.monotonic()))
    except BaseException:
        process.kill()
        process.wait()
        if pipes is not None:
            pipes.abort()
        raise
    if any(reader.is_alive() for reader in readers):
        process.kill()
        for reader in readers:
            reader.join()
        process.wait()
        if pipes is not None:
            pipes.join()
        raise _no_answer(arguments, verb, timeout)
    peaks = reap_peaks_bytes(process)
    returncode = process.wait()
    if pipes is not None:
        pipes.finish(verb, returncode)
    return subprocess.CompletedProcess(arguments, returncode, drained["stdout"], drained["stderr"]), peaks


def ensure_built() -> None:
    """Run `build_binary` once per process and do nothing on later calls. A build that finds the binary current still costs a fraction of a second, and a suite or cycle stage that builds a hundred tables would pay it a hundred times for a binary that cannot have changed. A caller that wants the sources looked at again calls `build_binary` directly."""
    global _BUILT
    if _BUILT:
        return
    build_binary()
    _BUILT = True


def binary_sha256() -> str:
    """The sha256 of the built binary's bytes, read with the relink lock held shared, so a build elsewhere cannot replace the file while it is read. `run_build.table_reuse_lines` keys the table-reuse record on it beside the package's sources, because the C compiler that Blood links with is not pinned, so the binary can change while no source file moves. Raises `KernelRunError` for a missing binary."""
    digest = hashlib.sha256()
    try:
        with _relink_lock(fcntl.LOCK_SH), BINARY.open("rb") as handle:
            while chunk := handle.read(1 << 20):
                digest.update(chunk)
    except FileNotFoundError:
        raise _no_binary() from None
    return digest.hexdigest()


def mode_flags() -> list[str]:
    """The mode flags that make the kernel enumerate under this process's mode set: one per default that is off. The defaults are read at call time. `run_build.tables_inputs` stamps the same three settings through `enumeration_tokens`, so an enumeration made with a flag on is never mistaken for one made with it off."""
    return [flag for flag, module, attribute in MODE_FLAGS if not getattr(module, attribute)]


@dataclass(frozen=True)
class SettlementModes:
    """One named settlement mode set, for a caller that wants a mode set other than its process's. `current()` returns the process's own, read from the module defaults at call time. `flags()` returns the command-line flags for the two booleans, written and ordered by `SETTLEMENT_FLAGS`. Passing an explicit pair lets a caller, such as a test, choose a mode set without changing the module defaults every other caller in the process reads."""

    simulated_prospect: bool
    follower_prefer_slots: bool

    @classmethod
    def current(cls) -> SettlementModes:
        return cls(
            simulated_prospect=SIMULATED_PROSPECT_DEFAULT, follower_prefer_slots=FOLLOWER_PREFER_SLOTS_DEFAULT
        )

    def flags(self) -> list[str]:
        on = {
            "SIMULATED_PROSPECT_DEFAULT": self.simulated_prospect,
            "FOLLOWER_PREFER_SLOTS_DEFAULT": self.follower_prefer_slots,
        }
        return [flag for flag, _module, attribute in SETTLEMENT_FLAGS if not on[attribute]]


def settlement_flags(modes: SettlementModes | None = None) -> list[str]:
    """The two mode flags every direct settlement invocation takes, for `modes` or for this process's mode set. Deep-class grain applies only to enumeration, so it is not in this list."""
    if modes is None:
        modes = SettlementModes.current()
    return modes.flags()


def class_grain() -> bool:
    """Whether this process's enumeration splits deep slots into outcome fibers, restating the kernel's grain rule for Python callers. `AMS_DEEP_CLASSES` asks for class grain, but fibers exist only where a deep token can change an outcome. In the pinned mode set, with neither the simulated prospect nor the shifted follower prefer slots, nothing can, and the kernel enumerates at label grain whatever the flag says. `enumeration_tokens` reads this, because the stamp on a serialized enumeration must distinguish the two grains."""
    return DEEP_CLASSES_DEFAULT and (SIMULATED_PROSPECT_DEFAULT or FOLLOWER_PREFER_SLOTS_DEFAULT)


def enumeration_tokens() -> list[str]:
    """The semantics tokens a stamp over this process's enumeration must include, in stamp order: the simulated prospect, the shifted follower prefer slots and the class-grain deep slots, each present only while it is on. Each changes settlement semantics or enumeration grain without changing a hashed source, so a key over the sources alone would treat an enumeration made with a flag on as current in a process with it off, and the reverse. `run_build.tables_inputs` appends these to the tables' stamp, `run_build.memo_structure_stamp` includes them in the table build record's structure stamp, `run_build.locality_lines` in the string replay's stamp, and `artifact_cycle.deep_replay_structure_stamp` in the deep replay's, so all four agree."""
    tokens: list[str] = []
    if SIMULATED_PROSPECT_DEFAULT:
        tokens.append("simulated-prospect")
    if FOLLOWER_PREFER_SLOTS_DEFAULT:
        tokens.append("follower-prefer-slots")
    if class_grain():
        tokens.append("deep-classes")
    return tokens


def _spec_dump(spec: ResolvedSpec) -> Path:
    """The path of this spec's `spec.json`, dumped once per spec identity per process. Every settlement function and the guard sweep read the same file, so a walker that settles a hundred batches of one spec writes it once. The entry holds the spec so its `id` cannot be reused while the dump stands for it, and holds the `TemporaryDirectory` so eviction removes the file instead of garbage collection."""
    key = id(spec)
    with _SPEC_DUMPS_LOCK:
        held = _SPEC_DUMPS.get(key)
        if held is not None and held[0] is spec:
            _SPEC_DUMPS.move_to_end(key)
            return held[2]
        scratch = tempfile.TemporaryDirectory()
        path = Path(scratch.name) / "spec.json"
        kernel_io.write_spec(spec, path)
        _SPEC_DUMPS[key] = (spec, scratch, path)
        _SPEC_DUMPS.move_to_end(key)
        _evict_spec_dumps()
        return path


def _evict_spec_dumps() -> None:
    while len(_SPEC_DUMPS) > _SPEC_DUMPS_CAP:
        _evicted_key, (_evicted_spec, evicted_scratch, _evicted_path) = _SPEC_DUMPS.popitem(last=False)
        if evicted_scratch is not None:
            evicted_scratch.cleanup()


@dataclass(frozen=True)
class TableBuild:
    """What `build_table_files` returns: each configuration's table digest, keyed by configuration, the bytes the kernel wrote of each configuration's window payload (`windows_bytes`), which a caller that read the payload from a pipe checks what it received against, the `[t]` lines the kernel wrote under `--timings`, as `_forward_stderr` copied them to stderr, and the `build-tables` process's own resident peak and peak footprint (`_run_kernel_reaped`)."""

    digests: dict[str, str]
    windows_bytes: dict[str, int]
    timings: tuple[str, ...]
    peaks: ReapedPeaks


def build_table_files(
    spec_bytes: bytes,
    out_dir: Path,
    configs: Sequence[str],
    *,
    inputs: str,
    threads: int,
    symbols: int,
    timings: bool = False,
    timings_tag: str | None = None,
    payloads: PayloadPipes | None = None,
) -> TableBuild:
    """Every named configuration folded in the kernel: its settlement TSV, its join TSV, its plain window payload stamped `inputs`, and the table digest of the pair, returned as `TableBuild.digests` (`{config: digest}`) beside the bytes of each window payload the kernel wrote (`TableBuild.windows_bytes`) and the `[t]` lines `--timings` made the kernel write.

    `spec_bytes` is the spec dump (`kernel_io.spec_bytes`). The kernel reads it as its spec positional, `/dev/fd/<number>`, from a pipe it inherits (`_InheritedPipes`), once, front to back, before it opens any payload, so the dump never reaches the disk.

    The fold runs in the enumerating process, on the product the worklist still holds. The windows payload is written uncompressed, and `ams-build` gzips what a build keeps. `payloads` says where it goes. With it (`stream_payloads` hands one to its `run`), each configuration it names writes its payload into a pipe the kernel inherits, named to the kernel as `--windows=<config>=/dev/fd/<number>`, and the payload's reader takes it as the kernel writes it, so it never reaches the disk and stands at no path another process could open. Without it, the kernel writes the file at `windows_payload`, as this module's `build_tables` and the tests want.

    One process handles every named configuration, at most `threads` at once, because the configurations exchange windows before any table is written. It enumerates each by itself.

    The memo lives only inside the process: the build reads no memo file and writes none, so every build enumerates cold.

    `symbols` is the size of the spec's alphabet (`labels.spec_alphabet`), which sets how long the call is waited for (`build_tables_timeout`).

    The process runs through `_run_kernel_reaped`, which reads its peak footprint after it exits and before it is reaped, so `TableBuild.peaks` carries both its resident peak and its peak footprint. The resident line leaves out what the memory compressor holds of the build, and the kernel-build row of `make job-costs` reads the higher of the two (`TABLE_BUILD_PEAK_BYTES`). On macOS it runs with this process's environment and `KERNEL_ALLOCATOR_ENVIRONMENT` (`_allocator_environment`), so the tables a memo outgrows go back to the system as they are freed.

    The digests are returned on stdout, one JSON object per line in the order the configurations were named, each beside its payload's byte count, because a digest is a value the caller keeps and reports, not a separate artifact. Raises `KernelRunError` for every kind of failure the CLI contract distinguishes, and for a clean exit whose output names a different set of configurations from the one requested.
    """
    with _InheritedPipes({"spec": _feed_bytes(spec_bytes)}) as pipes:
        arguments = [
            str(BINARY),
            "build-tables",
            pipes.path("spec"),
            str(out_dir),
            f"--configs={','.join(configs)}",
            f"--inputs={inputs}",
            f"--threads={threads}",
            *mode_flags(),
        ]
        if payloads is not None:
            arguments.extend(payloads.windows_flags(configs))
        if timings:
            arguments.append("--timings")
        finished, peaks = _run_kernel_reaped(
            arguments,
            "build-tables",
            timeout=build_tables_timeout(symbols),
            env=_allocator_environment(),
            pipes=pipes,
            payloads=payloads,
        )
    errors = finished.stderr.decode(errors="replace").strip()
    if finished.returncode == 2:
        raise KernelRunError(
            f"kernel does not support build-tables yet, or rejected the invocation as a usage error: {errors} ({' '.join(arguments)})"
        )
    if finished.returncode != 0:
        raise KernelRunError(f"the kernel exited {finished.returncode} on build-tables: {errors}")
    forwarded = _forward_stderr(errors, timings, arguments, timings_tag, verb="build-tables")
    try:
        lines = finished.stdout.decode().splitlines()
    except UnicodeDecodeError as error:
        raise KernelRunError(f"the kernel wrote non-UTF-8 build-tables output: {error}") from None
    digests: dict[str, str] = {}
    windows_bytes: dict[str, int] = {}
    for number, line in enumerate(lines, 1):
        try:
            answer = json.loads(line)
        except json.JSONDecodeError as error:
            raise KernelRunError(f"build-tables line {number} is not JSON: {error.msg}") from None
        if (
            not isinstance(answer, dict)
            or set(answer) != TABLE_ANSWER_KEYS
            or type(answer["windows_bytes"]) is not int
        ):
            raise KernelRunError(
                f"build-tables line {number} is not a {{config, digest, windows_bytes}} answer"
            )
        digests[answer["config"]] = answer["digest"]
        windows_bytes[answer["config"]] = answer["windows_bytes"]
    if sorted(digests) != sorted(configs):
        raise KernelRunError(
            f"build-tables answered for {sorted(digests)} where {sorted(configs)} were asked for"
        )
    return TableBuild(digests, windows_bytes, tuple(forwarded), peaks)


# The keys of one configuration's `build-tables` answer line: its token, its table digest, and the bytes its window payload took.
TABLE_ANSWER_KEYS = frozenset({"config", "digest", "windows_bytes"})


def windows_payload(out_dir: Path, config: str) -> Path:
    """Where `build-tables` writes one configuration's plain window payload under `out_dir` when the caller names no other place for it (`build_table_files`), and the name a payload read from a pipe goes by in a refusal (`payload_head`)."""
    return Path(out_dir) / f"windows-{config}.tsv"


def payload_head(head: bytes, path: Path) -> io.StringIO:
    """A payload's head line, as a reader of its pipe kept it, as the open text stream `table.read_windows` reads with `windows=False`, named for the payload's path so that a refusal names it."""
    stream = io.StringIO(head.decode("utf-8"))
    stream.name = str(path)
    return stream


class PayloadPipes[T]:
    """One anonymous pipe a payload that a kernel process writes, and one daemon thread reading each as `read(name, stream)`. The kernel inherits every write end at its own number (`pass_fds`) and opens it as `path(name)`, `/dev/fd/<number>`, so a payload has no name in the file system: only this process, which holds the read end, and the kernel it spawns, which inherits the write end, can reach it, and a reader in another process, such as a `grep` over the artifact directory, cannot take bytes from it. Each pipe's two descriptors are ones no child inherits unless they are named to its spawn.

    A reader meets end of file once every write end of its pipe is closed: the kernel's, at its exit, since the descriptor it inherits stays open beside the one it opens, and this process's, at `close_write_ends`, which the spawner calls right after the spawn (`_run_kernel_reaped`) and `stream_payloads` calls again once `run` has ended. So a kernel that never opens a payload gives its reader an empty stream, and so does a `run` that never spawns. A reader closes its descriptor before it reports, so one that fails breaks the kernel's pipe at the kernel's next write instead of leaving it to fill. The threads are daemons so that a reader an interrupted `finish` leaves waiting never holds the interpreter open.
    """

    def __init__(self, names: Iterable[str], read: Callable[[str, IO[bytes]], T]) -> None:
        self._write: dict[str, int] = {}
        self._results: dict[str, Future[T]] = {}
        try:
            for name in names:
                source, self._write[name] = os.pipe()
                self._results[name] = result = Future()
                try:
                    threading.Thread(
                        target=self._run,
                        args=(source, functools.partial(read, name), result),
                        name=f"payload {name}",
                        daemon=True,
                    ).start()
                except BaseException:
                    os.close(source)
                    raise
        except BaseException:
            self.close_write_ends()
            raise

    @staticmethod
    def _run(descriptor: int, read: Callable[[IO[bytes]], T], result: Future[T]) -> None:
        try:
            with os.fdopen(descriptor, "rb") as source:
                value = read(source)
        except BaseException as error:
            result.set_exception(error)
        else:
            result.set_result(value)

    def path(self, name: str) -> str:
        """The path the kernel opens one payload's pipe at, while this process holds its write end."""
        return f"/dev/fd/{self._write[name]}"

    @property
    def pass_fds(self) -> tuple[int, ...]:
        """The write ends the kernel inherits at their own numbers."""
        return tuple(self._write.values())

    def windows_flags(self, configs: Iterable[str]) -> list[str]:
        """The `build-tables` flags that send each of `configs` this object names to its pipe, `--windows=<config>=<path>`, for pipes named by configuration."""
        return [f"--windows={config}={self.path(config)}" for config in configs if config in self._write]

    def close_write_ends(self) -> None:
        """Close this process's copy of every write end, once the kernel has inherited them or will not be spawned. Calling it again does nothing."""
        while self._write:
            _name, descriptor = self._write.popitem()
            os.close(descriptor)

    def finish(self) -> tuple[dict[str, T], Exception | None]:
        """Wait for every reader, each one even after another has failed, and return what they read beside the first failure among them. Call it once the kernel has exited and `close_write_ends` has run, so that every reader has met end of file."""
        values: dict[str, T] = {}
        failure: Exception | None = None
        for name, result in self._results.items():
            try:
                values[name] = result.result()
            except Exception as error:
                if failure is None:
                    failure = error
        return values, failure


_STOP_SIGNALS = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)


@contextlib.contextmanager
def _stop_signals_interrupt() -> Iterator[None]:
    """Make SIGINT, SIGTERM and SIGHUP raise `KeyboardInterrupt` in the main thread for the length of the block, where each would otherwise end the process at once or raise it there anyway. A kernel that writes payloads needs that: a stop that reaches only this process, such as the SIGTERM the artifact cycle's driver sends a step's `uv run`, which passes it on, would otherwise end it with no cleanup and leave the kernel running, holding its memory until its first write into a pipe no one reads breaks. Only a signal at its default action or at Python's own SIGINT handler is taken over: one that is ignored stays ignored, as under `nohup`, and a handler a caller installed, such as `artifact_cycle.stop_signals`', keeps doing what it does. Only the first of them raises and later ones are dropped until the block ends, because a stop sent to the process group arrives again as `uv run` forwards it and must not cut short the cleanup the first started. Only the main thread can install handlers, so on any other thread this installs none. The previous handlers are restored on exit."""
    if threading.current_thread() is not threading.main_thread():
        yield
        return
    caught: list[int] = []

    def stop(signum: int, _frame: object) -> None:
        if caught:
            return
        caught.append(signum)
        raise KeyboardInterrupt(signal.Signals(signum).name)

    previous = {}
    for signum in _STOP_SIGNALS:
        handler = signal.getsignal(signum)
        if handler in (signal.SIG_DFL, signal.default_int_handler):
            previous[signum] = handler
            signal.signal(signum, stop)
    try:
        yield
    finally:
        for signum, handler in previous.items():
            signal.signal(signum, handler)


def stream_payloads[R, T](
    names: Iterable[str], read: Callable[[str, IO[bytes]], T], run: Callable[[PayloadPipes[T]], R]
) -> tuple[R, dict[str, T]]:
    """Run `run`, which runs a kernel process that writes a payload for each of `names`, with a pipe for each and a thread reading it as `read(name, stream)` (`PayloadPipes`), so each payload goes from the kernel to its reader without reaching the disk or standing at a path, and return what `run` returned beside what each reader returned, keyed as `names` is. `run` takes the pipes: it spawns the kernel with their write ends inherited (`pass_fds`) and names each to the kernel by its path (`path`, or `windows_flags` for a table build), as `build_table_files` does. However `run` ends, this process's write ends are closed and every reader is waited for, so a payload the kernel never opened gives its reader an empty stream. A reader's failure is raised after a clean `run`, and otherwise set as the cause of `run`'s own failure, since a reader that stops early breaks the kernel's pipe; an interrupt is raised as it came. `run` must not end while its kernel still runs, so on an interrupt it kills and reaps the kernel first, as `_run_kernel_reaped` does: a kernel left running holds its write ends, and the wait for the readers would not end.

    Called on the main thread, it makes a SIGTERM or SIGHUP that would end the process at once raise an interrupt instead for its length (`_stop_signals_interrupt`), so a stop that reaches only this process still kills and reaps the kernel. A SIGKILL skips all of this: the kernel it leaves running fails at its first write into a pipe whose reader is gone, and nothing is left on disk.
    """
    with _stop_signals_interrupt():
        pipes = PayloadPipes(names, read)
        try:
            ran = run(pipes)
        except BaseException as error:
            pipes.close_write_ends()
            _values, failure = pipes.finish()
            if failure is not None and isinstance(error, Exception):
                raise error from failure
            raise
        pipes.close_write_ends()
        values, failure = pipes.finish()
        if failure is not None:
            raise failure
        return ran, values


class ReplayDisagreement(KernelRunError):
    """`replay-strings` found a window its rules and its engine settle differently, or one the engine refuses. The message is the kernel's, naming the configuration, the window and the text it was reached in. A separate class lets a build tell this finding, a failed build naming a text, from a kernel interface failure."""


def replay_strings(
    spec: ResolvedSpec,
    out_dir: Path,
    configs: Sequence[str],
    *,
    max_length: int,
    families: Sequence[str] | None,
    threads: int,
    timings: bool = False,
    memo_windows: int | None = None,
    last: str | None = None,
    every_set: bool = False,
    on_peak: Callable[[int], None] | None = None,
) -> dict[str, dict[str, int]]:
    """Replay every named configuration's persisted rules under `out_dir` over every text up to `max_length`, in one `replay-strings` process that runs `threads` walks at once, and return `{config: {texts, windows, skipped}}` on a clean walk. Each walk takes its texts a last symbol at a time and releases its memos after each (`engine/kernel-blood/replay.blood`). With `families`, only the texts naming one of those runes are walked. With `last`, one symbol of the spec's alphabet (`labels.spec_alphabet`), only the texts ending in it are walked, as in the deep replay's units (`deep_replay.walk_units`): the walks over every symbol partition the texts between them, and `skipped` counts only the texts ending in it that `families` leaves out. It reaches the subcommand as `--last=` and the symbol's code point, and a string that is not one character raises `ValueError` before anything is spawned. Rules apply first-match with the settled left fed forward, and each window is checked against the kernel's own settlement. `windows` counts window settles: each distinct window once on a walk with no ceiling, and again each time it is met after a ceiling release. The spec is the same memoized dump the settlement functions and the guard sweep read.

    With `every_set`, each entry of `configs` is any combination of the stylistic sets and is held to the table `every-set` instead of to a table of its own (`--rules=every-set`). Such a walk takes only the texts in which each of its sets changes a letter, since any other text settles as it does under fewer sets, and `skipped` counts the rest.

    A disagreement or a refused window raises `ReplayDisagreement` with the kernel's message. Every other failure the CLI contract distinguishes raises `KernelRunError`, as does a clean exit whose output names a different set of configurations from the one requested. An empty `families` raises `ValueError` before anything is spawned, because the subcommand treats it as a usage error and a caller with nothing to walk has nothing to ask.

    The walk writes no file. The deep walk (`engine/tools/deep_replay.py`) passes `memo_windows`, which reaches the subcommand as `--memo-windows=`: the most windows a walk keeps memoized before it releases its memos and continues. A ceiling below one window raises `ValueError` before anything is spawned.

    `on_peak`, when given, is called with the kernel process's own peak RSS in bytes once a walk has answered cleanly (`_run_kernel_reaped`), before this returns. The walks are threads of that one process, so the figure covers every walk it ran at once. The deep replay (`engine/tools/deep_replay.py`) records it for `make job-costs`. On macOS the process runs with this process's environment and `KERNEL_ALLOCATOR_ENVIRONMENT` (`_allocator_environment`), so the tables the trace memo and the walk memo outgrow go back to the system as they are freed.
    """
    if families is not None and not families:
        raise ValueError("replay_strings takes a non-empty family list or None for every text")
    if last is not None and len(last) != 1:
        raise ValueError(f"replay_strings takes one symbol as the last, not {last!r}")
    if memo_windows is not None and memo_windows < 1:
        raise ValueError(f"replay_strings takes a memo ceiling of at least one window, not {memo_windows}")
    spec_path = _spec_dump(spec)
    ensure_built()
    arguments = [
        str(BINARY),
        "replay-strings",
        str(spec_path),
        str(out_dir),
        f"--configs={','.join(configs)}",
        f"--max-length={max_length}",
        f"--threads={threads}",
        *settlement_flags(),
    ]
    if every_set:
        arguments.append("--rules=every-set")
    if families is not None:
        arguments.append(f"--families={','.join(families)}")
    if last is not None:
        arguments.append(f"--last=U+{ord(last):04X}")
    if memo_windows is not None:
        arguments.append(f"--memo-windows={memo_windows}")
    if timings:
        arguments.append("--timings")
    timeout = replay_timeout(
        symbols=len(labels.spec_alphabet(spec)),
        max_length=max_length,
        configs=len(configs),
        threads=threads,
        last=last is not None,
    )
    finished, peaks = _run_kernel_reaped(
        arguments, "replay-strings", timeout=timeout, env=_allocator_environment()
    )
    answered, lines = _replay_answer(finished, arguments, configs, timings=timings)
    _write_lines(lines)
    if on_peak is not None and peaks.resident:
        on_peak(peaks.resident)
    return answered


def _replay_answer(
    finished: subprocess.CompletedProcess,
    arguments: list[str],
    configs: Sequence[str],
    *,
    timings: bool = True,
) -> tuple[dict[str, dict[str, int]], list[str]]:
    """Hold one `replay-strings` result to the CLI contract and return `{config: {texts, windows, skipped}}` beside its stderr lines (`_stderr_lines`). Exit 2 raises `KernelRunError` as a usage error, a disagreement or a refused window `ReplayDisagreement`, and any other failure, a clean exit whose stderr holds a stray line, or one that answers for another set of configurations `KernelRunError`."""
    errors = finished.stderr.decode(errors="replace").strip()
    if finished.returncode == 2:
        raise KernelRunError(
            f"kernel does not support replay-strings yet, or rejected the invocation as a usage error: {errors} ({' '.join(arguments)})"
        )
    if finished.returncode != 0:
        if "replay disagreement" in errors or "the engine refused the window" in errors:
            raise ReplayDisagreement(errors)
        raise KernelRunError(f"the kernel exited {finished.returncode} on replay-strings: {errors}")
    lines = _stderr_lines(errors, timings, arguments, verb="replay-strings")
    try:
        text = finished.stdout.decode().splitlines()
    except UnicodeDecodeError as error:
        raise KernelRunError(f"the kernel wrote non-UTF-8 replay-strings output: {error}") from None
    answered: dict[str, dict[str, int]] = {}
    for number, line in enumerate(text, 1):
        try:
            answer = json.loads(line)
        except json.JSONDecodeError as error:
            raise KernelRunError(f"replay-strings line {number} is not JSON: {error.msg}") from None
        if not isinstance(answer, dict) or set(answer) != {"config", "texts", "windows", "skipped"}:
            raise KernelRunError(
                f"replay-strings line {number} is not a {{config, texts, windows, skipped}} answer"
            )
        answered[answer["config"]] = {key: int(answer[key]) for key in ("texts", "windows", "skipped")}
    if sorted(answered) != sorted(configs):
        raise KernelRunError(
            f"replay-strings answered for {sorted(answered)} where {sorted(configs)} were asked for"
        )
    return answered, lines


"""The counts the kernel's `replay-emitted` answer line carries beside the configuration, in the order it writes them."""


"""The counts the kernel's `witness-rules` answer line carries beside the configuration and its failures, in the order it writes them."""


def _forward_stderr(
    errors: str,
    timings: bool,
    arguments: list[str],
    tag: str | None = None,
    *,
    verb: str,
) -> list[str]:
    """Copy the kernel's timing lines to this process's stderr, return them as copied, and raise on anything else (`_stderr_lines`). Copying them verbatim puts the kernel's per-configuration wall-clock times in the same journal as the caller's own, since `cycle_timings` reads both from a step's captured output."""
    copied = _stderr_lines(errors, timings, arguments, tag, verb=verb)
    _write_lines(copied)
    return copied


def _stderr_lines(
    errors: str,
    timings: bool,
    arguments: list[str],
    tag: str | None = None,
    *,
    verb: str,
) -> list[str]:
    """The kernel's stderr lines on a clean exit, tagged and checked, raising `KernelRunError` on anything else. Of the flags this module passes, `--timings` is the only one that writes to stderr on a clean exit, and it writes only `[t] <label> <secs>s` lines, buffered and written in `--configs` order. A `tag` in brackets is appended to each `[t]` label that does not already end in one, so a fan-out that runs one process per configuration stays attributable."""
    if not errors:
        return []
    lines = errors.split("\n")
    if not timings:
        raise KernelRunError(
            f"the kernel wrote to stderr on a clean {verb} exit: {errors} ({' '.join(arguments)})"
        )
    stray = [line for line in lines if not line.startswith("[t] ")]
    if stray:
        raise KernelRunError(
            f"the kernel wrote {len(stray)} non-timing lines to stderr on a clean {verb} exit: {stray[0]}"
        )
    return [_tagged(line, tag) if tag and line.startswith("[t] ") else line for line in lines]


def _write_lines(lines: Sequence[str]) -> None:
    """Write `lines` to this process's stderr."""
    for line in lines:
        sys.stderr.write(line + "\n")
    sys.stderr.flush()


def _tagged(line: str, tag: str) -> str:
    marker, _, rest = line.partition(" ")
    label, separator, tail = rest.partition(" ")
    if not separator or label.endswith("]"):
        return line
    return f"{marker} {label}[{tag}] {tail}"


def _json_result(text: str):
    """Parse one case result's text as JSON. This is the trace shape and the default decode for `_settle_cases`, so a caller without its own `decode` gets the parsed result."""
    try:
        return json.loads(text)
    except json.JSONDecodeError as error:
        raise KernelRunError(f"the case result is not JSON: {error.msg}") from None


def _settle_cases(
    spec_path: Path,
    cases: Sequence[str],
    features: frozenset[str],
    modes: SettlementModes | None = None,
    decode=_json_result,
):
    """Run `settle-cases` over the already-dumped spec with the case lines on its stdin, and check that the kernel returned one case result per case line without changing or reordering any. The check is on bytes: the kernel echoes each case line verbatim before its result, so an output line must start with its own case line and a tab, and the case line is never parsed back. A case line the kernel cannot read makes it exit with an error instead of settling. `decode` reads one case result's text (everything after that tab) into whatever the caller keeps, the parsed JSON by default. It runs once per distinct case result text in the batch, since identical case results decode to the same value. That keeps a batch's Python cost proportional to the distinct case results: the review corpus's windows overlap heavily, so much of every batch repeats a trace already decoded."""
    arguments = [str(BINARY), "settle-cases", str(spec_path), "-"]
    if features:
        arguments.append(f"--features={','.join(sorted(features))}")
    arguments.extend(settlement_flags(modes))
    finished = _run_kernel(
        arguments, "settle-cases", "".join(line + "\n" for line in cases).encode(), timeout=TIMEOUT
    )
    errors = finished.stderr.decode(errors="replace").strip()
    if finished.returncode == 2:
        raise KernelRunError(
            f"kernel does not support settle-cases yet, or rejected the invocation as a usage error: {errors} ({' '.join(arguments)})"
        )
    if finished.returncode != 0:
        raise KernelRunError(f"the kernel exited {finished.returncode} on settle-cases: {errors}")
    if errors:
        raise KernelRunError(f"the kernel wrote to stderr on a clean settle-cases exit: {errors}")
    try:
        lines = finished.stdout.decode().splitlines()
    except UnicodeDecodeError as error:
        raise KernelRunError(f"the kernel wrote non-UTF-8 settle-cases output: {error}") from None
    if len(lines) != len(cases):
        raise KernelRunError(f"settle-cases returned {len(lines)} case results for {len(cases)} case lines")
    results = []
    decoded: dict[str, object] = {}
    for line_number, (line, case) in enumerate(zip(lines, cases), 1):
        cut = len(case)
        if not line.startswith(case) or len(line) <= cut or line[cut] != "\t":
            raise KernelRunError(f"settle-cases line {line_number} changed or reordered its case line")
        text = line[cut + 1 :]
        try:
            value = decoded[text]
        except KeyError:
            try:
                value = decoded[text] = decode(text)
            except KernelRunError as error:
                raise KernelRunError(f"settle-cases line {line_number}: {error}") from None
        results.append(value)
    return results


def _settle_batch(
    spec: ResolvedSpec,
    cases: Sequence[str],
    features: frozenset[str],
    modes: SettlementModes | None,
    decode,
) -> list:
    """Settle one batch in one invocation. The spec dump is the memoized one, and the case lines go over a pipe, so a batch writes no file."""
    if not cases:
        return []
    spec_path = _spec_dump(spec)
    ensure_built()
    return _settle_cases(spec_path, cases, frozenset(features), modes, decode)


def settle_cases(
    spec: ResolvedSpec,
    cases: Sequence[str],
    features: frozenset[str],
    modes: SettlementModes | None = None,
    decode=None,
) -> list:
    """Settle a batch of windows through the kernel in one invocation, for the tests. The cases are case lines (`case_line` builds one), and each case result is the kernel's whole trace. Without `decode`, the list holds each window's parsed result, which `trace_of` reads into a `TransitionTrace`. With `decode`, it holds what `decode` returned for each parsed result (`settle_sequences` wants a trace or a refusal), decoded once per distinct result in the batch (`_settle_cases`), so a caller that wants one model value per window never builds a list of result dictionaries. `modes` names the settlement mode set; without it the process's defaults apply."""
    if decode is None:
        return _settle_batch(spec, cases, features, modes, _json_result)
    return _settle_batch(spec, cases, features, modes, lambda text: decode(_json_result(text)))


# The index of the rune being settled among a case line's tab-separated fields: the left's kind and its seven record fields come first, the four right slots after.
CASE_INPUT_FIELD = 8
_NO_RECORD = ("",) * 7


def case_line(left: settle.LeftContext, token: settle.RightToken, rights: Sequence[settle.RightToken]) -> str:
    """One independent window as a `settle-cases` case line, tab-separated: the left's kind and its record (rune, stance, entry, exit, comma-joined adjustments, junction, extension; all seven empty for a left with no record, and a height or junction empty where there is none), then the rune being settled and the four raw slots after it, each a rune name or the kind name of a boundary or unknown slot. The kernel echoes the line verbatim before its result, which is how a batch's case results are matched to its case lines."""
    settled = left.settled
    if settled is None:
        record = _NO_RECORD
    else:
        cell = settled.cell
        record = (
            cell.rune,
            cell.stance,
            cell.entry or "",
            cell.exit or "",
            ",".join(cell.adjustments),
            settled.junction or "",
            str(settled.extension),
        )
    return "\t".join(
        (
            left.kind,
            *record,
            token.letter,
            *(right.letter if right.kind == "letter" else right.kind for right in rights),
        )
    )


def _refusal(result: Mapping) -> None:
    """Raise the kernel's refusal result as `settle.SettleError`. A well-formed refusal is `{raise, message}` and nothing else: the raise identity becomes the error's bucket and the kernel's message becomes the error message verbatim, so nothing downstream has to parse text to tell refusals apart. Anything else with a `raise` key means the kernel interface is wrong, not the window, and raises `KernelRunError`."""
    if "raise" not in result:
        return
    bucket = result.get("raise")
    message = result.get("message")
    if set(result) != {"raise", "message"} or not isinstance(bucket, str) or not isinstance(message, str):
        raise KernelRunError(f"settle-cases returned a malformed refusal: {result!r}")
    raise settle.SettleError(message, bucket)


# The pieces of a trace repeat far more than traces do: a batch of tens of thousands of case results names a few hundred distinct candidates, ranked candidates, eliminations and settled cells, and building a frozen dataclass costs more than looking one up. So each piece is built once per distinct row and shared, keyed on the row's values; sharing is invisible to a reader because every piece is immutable. A table that reaches `_INTERN_CAP` entries is cleared, which bounds each kind at that many objects in a long process.
_INTERN_CAP = 8192
_CANDIDATES: dict[tuple, settle.Candidate] = {}
_RANKED_CANDIDATES: dict[tuple, settle.RankedCandidate] = {}
_ELIMINATIONS: dict[tuple, settle.Elimination] = {}
_SETTLED: dict[tuple, Settled] = {}


def _interned(table: dict, key: tuple, build):
    value = table.get(key)
    if value is None:
        if len(table) >= _INTERN_CAP:
            table.clear()
        value = table[key] = build()
    return value


def _candidate_of(row) -> settle.Candidate:
    if not isinstance(row, list) or len(row) != 5:
        raise KernelRunError(f"settle-cases returned a malformed candidate: {row!r}")
    try:
        return _interned(_CANDIDATES, tuple(row), lambda: settle.Candidate(*row))
    except TypeError:
        raise KernelRunError(f"settle-cases returned a malformed candidate: {row!r}") from None


def _ranked_candidate_of(row) -> settle.RankedCandidate:
    if not isinstance(row, list) or len(row) != 3 or not isinstance(row[0], list):
        raise KernelRunError("settle-cases returned a malformed ranking")
    try:
        return _interned(
            _RANKED_CANDIDATES,
            (tuple(row[0]), row[1], row[2]),
            lambda: settle.RankedCandidate(_candidate_of(row[0]), row[1], row[2]),
        )
    except TypeError:
        raise KernelRunError("settle-cases returned a malformed ranking") from None


def _elimination_of(row) -> settle.Elimination:
    if not isinstance(row, list) or len(row) != 3:
        raise KernelRunError("settle-cases returned malformed eliminations")
    try:
        return _interned(
            _ELIMINATIONS, tuple(row), lambda: settle.Elimination(row[0], row[1], _provenance_of(row[2]))
        )
    except TypeError:
        raise KernelRunError("settle-cases returned malformed eliminations") from None


def settled_of_row(row) -> Settled:
    """Decode one settled record in the kernel's JSON form (`push_settled` in `engine/kernel-blood/say.blood`), `{"cell": [rune, stance, entry, exit, [adjustments]], "junction": …, "extension": …}`, to an interned `Settled`. A `settle-cases` trace carries this shape under `settled`. The interning key is `(rune, stance, entry, exit, adjustments, junction, extension)` with each absent height `None`, so every trace that settles to one record shares one object."""
    if not isinstance(row, Mapping) or set(row) != {"cell", "junction", "extension"}:
        raise KernelRunError(f"the kernel spelled a malformed settled record: {row!r}")
    cell_row = row["cell"]
    if not isinstance(cell_row, list) or len(cell_row) != 5 or not isinstance(cell_row[4], list):
        raise KernelRunError(f"the kernel spelled a malformed cell: {cell_row!r}")
    try:
        return _interned(
            _SETTLED,
            (*cell_row[:4], tuple(cell_row[4]), row["junction"], row["extension"]),
            lambda: Settled(
                CellId(cell_row[0], cell_row[1], cell_row[2], cell_row[3], tuple(cell_row[4])),
                row["junction"],
                row["extension"],
            ),
        )
    except TypeError:
        raise KernelRunError(f"the kernel spelled a malformed cell: {cell_row!r}") from None


def _settled_of(result) -> Settled:
    """The settled cell alone from a trace, for a caller that does not need the ranking that chose it."""
    if not isinstance(result, Mapping):
        raise KernelRunError(f"settle-cases returned a malformed result: {result!r}")
    _refusal(result)
    return settled_of_row(result.get("settled"))


def _provenance_of(pointer) -> Provenance | None:
    if pointer is None:
        return None
    if not isinstance(pointer, str) or ":" not in pointer:
        raise KernelRunError(f"settle-cases returned a malformed provenance pointer: {pointer!r}")
    file, path = pointer.rsplit(":", 1)
    return Provenance(file, path)


def trace_of(result) -> settle.TransitionTrace:
    """Read one case result's parsed `result` into the trace every author-facing consumer renders: the settled cell, the ranked candidates, the eliminations with their YAML provenance, the deciding stage, the runner-up and the notes."""
    if not isinstance(result, Mapping):
        raise KernelRunError(f"settle-cases returned a malformed result: {result!r}")
    _refusal(result)
    expected = {
        "settled",
        "prospect",
        "joint_tiebreak",
        "notes",
        "fired",
        "decided_stage",
        "runner_up",
        "ranked",
        "eliminations",
    }
    if set(result) != expected:
        raise KernelRunError(
            f"settle-cases returned trace fields {sorted(result)}, expected {sorted(expected)}"
        )
    for field_name in ("notes", "fired", "ranked", "eliminations"):
        if not isinstance(result[field_name], list):
            raise KernelRunError(
                f"settle-cases returned a malformed {field_name} field: {result[field_name]!r}"
            )
    ranked = tuple(map(_ranked_candidate_of, result["ranked"]))
    eliminations = tuple(map(_elimination_of, result["eliminations"]))
    runner_up = None if result["runner_up"] is None else _candidate_of(result["runner_up"])
    return settle.TransitionTrace(
        settled=_settled_of(result),
        joint_tiebreak=result["joint_tiebreak"],
        prospect=result["prospect"],
        ranked=ranked,
        eliminations=eliminations,
        decided_stage=result["decided_stage"],
        runner_up=runner_up,
        notes=tuple(result["notes"]),
    )


def _trace_or_refusal(result) -> settle.TransitionTrace | settle.SettleError:
    """`trace_of`, returning a refusal instead of raising it, so `settle_sequences` raises a refusal only after `_settle_cases` has checked every line of the batch. A malformed case result still raises `KernelRunError`."""
    try:
        return trace_of(result)
    except settle.SettleError as error:
        return error


@dataclass
class _SequenceState:
    tokens: tuple[settle.RightToken, ...]
    features: frozenset[str]
    traces: list[settle.TransitionTrace] = field(default_factory=list)
    left: settle.LeftContext = settle.LeftContext("edge")


def settle_sequences(
    spec: ResolvedSpec,
    requests: Sequence[tuple[Sequence[settle.RightToken], frozenset[str]]],
    *,
    modes: SettlementModes | None = None,
) -> list[list[settle.TransitionTrace]]:
    """A trace per position for each already-formed token sequence, in the order the sequences were given, for the tests. `settle-cases` settles independent windows, but a sequence's next left context is the previous window's result, so the batch advances in waves: every sequence's first position, then every sequence's second position using the first wave's results. Each wave costs one invocation per feature configuration per `SETTLE_CASE_BATCH_SIZE` windows instead of one per sequence. Boundary positions are not sent to the kernel: they settle to a model constant and reset the left here.

    The caller does tokenization and formation, since a caller that already has its tokens should not have to pass codepoints to re-derive them; `settle_codepoints` does both. A refusal raises at the wave that met it, with the kernel's message naming the left and the input.
    """
    states = [
        _SequenceState(tokens=tuple(tokens), features=frozenset(features)) for tokens, features in requests
    ]
    max_positions = max((len(state.tokens) for state in states), default=0)
    for position in range(max_positions):
        batches: dict[frozenset[str], list[tuple[_SequenceState, str]]] = {}
        for state in states:
            if position >= len(state.tokens):
                continue
            token = state.tokens[position]
            if token.kind != "letter":
                state.traces.append(
                    settle.TransitionTrace(
                        settle.boundary_settled(token.kind), False, 0, (), (), "boundary", None, ()
                    )
                )
                state.left = settle.LeftContext(token.kind)
                continue
            rights = tuple(
                state.tokens[index] if index < len(state.tokens) else settle.EDGE
                for index in range(position + 1, position + 5)
            )
            batches.setdefault(state.features, []).append((state, case_line(state.left, token, rights)))
        for features, pending in batches.items():
            for start in range(0, len(pending), SETTLE_CASE_BATCH_SIZE):
                chunk = pending[start : start + SETTLE_CASE_BATCH_SIZE]
                results = settle_cases(
                    spec, [case for _state, case in chunk], features, modes=modes, decode=_trace_or_refusal
                )
                for (state, _case), trace in zip(chunk, results):
                    if isinstance(trace, settle.SettleError):
                        raise trace
                    state.traces.append(trace)
                    state.left = settle.LeftContext("letter", trace.settled)
    return [state.traces for state in states]


def settle_codepoints(
    spec: ResolvedSpec,
    codepoints: Sequence[int],
    features: frozenset[str],
    guard_verdicts: FormationGuard | None = None,
) -> list[Settled]:
    """Settle one text end to end, for the tests: tokenize it, form its ligatures against the guard verdicts, settle every position through the kernel, and return the settled cells. A caller that already has a sweep passes it as `guard_verdicts` to skip the memo lookup."""
    if guard_verdicts is None:
        guard_verdicts = guard_sweep(spec)
    tokens = settle.form_ligatures(spec, settle.tokens_from_codepoints(spec, codepoints), guard_verdicts)
    traces = settle_sequences(spec, [(tokens, frozenset(features))])[0]
    return [trace.settled for trace in traces]


KERN_BREAKS_KEYS = frozenset({"configs", "sets", "breaks"})
"""The keys of the breaks that open a `resolve-kern` answer: the configurations, the distinct configuration lists, and the breaks."""

CellPair = tuple[CellId, CellId]


@dataclass(frozen=True)
class KernBreaks:
    """The breaks a `resolve-kern` answer opens with (`ResolvedKern.breaks`): the configurations the breaks name (`configs`, the tables' and then each overlay configuration's), and every break in the kernel's merged order with its configurations in the order they reach it (`merged`)."""

    configs: tuple[str, ...] = ()
    merged: dict[CellPair, tuple[str, ...]] = field(default_factory=dict)


def _require_prebuilt_binary() -> None:
    """Return when the binary at `BINARY` is the one its sources build, comments aside (`runs_other_code`), and raise `KernelRunError` when there is none or it is another, read with the relink lock held shared, so a build elsewhere that is replacing the file is waited for and its moment without the file is not read as no binary. A caller that never builds (`_kern_output` with `build` false) asks this before it spawns."""
    with _relink_lock(fcntl.LOCK_SH):
        if not BINARY.is_file():
            found = f"no kernel binary at {BINARY}"
        elif runs_other_code():
            found = f"the kernel binary at {BINARY} is not the one its sources build"
        else:
            return
    raise KernelRunError(
        f"{found}; this caller runs the binary a build left and never builds one, so run `make kernel-build` or a build"
    )


def _beside(decision: object | None) -> dict[str, frozenset[str] | None] | None:
    """The label sets of a configuration's windows head by key (`table.BESIDE_KEYS`), None for a key the head lacks, or None for a configuration handed a join table alone."""
    if decision is None:
        return None
    return {key: getattr(decision, key, None) for key in table.BESIDE_KEYS}


KernTableInput = tuple[str, Iterable[table.JoinRow], object | None]
"""One configuration as `resolve_kern` takes it: the configuration, its join rows, and its decision table or None."""


def _kern_output(
    verb: str,
    spec: ResolvedSpec,
    cells: Sequence[tuple[CellId, GlyphRecord]],
    realized: Sequence[tuple[CellId, GlyphRecord]],
    tables: Sequence[KernTableInput],
    ss10: Sequence[tuple[str, int]],
    *,
    build: bool,
    inventory: Mapping[str, Any] | None = None,
    answers: bytes | None = None,
    flags: Sequence[str] = (),
) -> tuple[bytes, ReapedPeaks]:
    """Run `verb` over one kern request as `resolve_kern` says, with the inventory section `inventory` (`kernel_io.inventory_section`), the canned-answer document `answers` on a pipe of its own named by `--settle-answers=`, and `flags` after the two positionals, and return its standard output beside the process's peaks (`_run_kernel_reaped`). A failure the CLI contract distinguishes raises `KernelRunError`."""
    if build:
        ensure_built()
    else:
        _require_prebuilt_binary()
    request: list[bytes] = []

    def write_request(descriptor: int) -> None:
        _write_all(descriptor, memoryview(request[0]))

    inputs: dict[str, Callable[[int], None]] = {
        "spec": _feed_bytes(kernel_io.spec_bytes(spec)),
        "request": write_request,
    }
    for config, rows, _decision in tables:
        inputs[f"joins {config}"] = _feed_bytes(table.join_tsv(config, rows).encode())
    if answers is not None:
        inputs["answers"] = _feed_bytes(answers)
    with _InheritedPipes(inputs, stdin="request") as pipes:
        request.append(
            kernel_io.kern_request_bytes(
                spec,
                cells,
                realized,
                [
                    (config, pipes.path(f"joins {config}"), _beside(decision))
                    for config, _rows, decision in tables
                ],
                ss10,
                inventory,
            )
        )
        arguments = [str(BINARY), verb, pipes.path("spec"), "-", *flags]
        if answers is not None:
            arguments.append(f"--settle-answers={pipes.path('answers')}")
        finished, peaks = _run_kernel_reaped(arguments, verb, timeout=TIMEOUT, pipes=pipes)
    errors = finished.stderr.decode(errors="replace").strip()
    if finished.returncode == 2:
        raise KernelRunError(
            f"kernel does not support {verb} yet, or rejected the invocation as a usage error: {errors} ({' '.join(arguments)})"
        )
    if finished.returncode != 0:
        raise KernelRunError(f"the kernel exited {finished.returncode} on {verb}: {errors}")
    if errors:
        raise KernelRunError(f"the kernel wrote to stderr on a clean {verb} exit: {errors}")
    return finished.stdout, peaks


def _kern_cells(
    spec: ResolvedSpec,
    cells: Sequence[tuple[CellId, GlyphRecord]],
    realized: Sequence[tuple[CellId, GlyphRecord]],
) -> list[CellId]:
    """The cells a kern answer's indexes count through: `cells`, `realized`, then the spec's kern glyphs."""
    return [
        *(cell for cell, _record in cells),
        *(cell for cell, _record in realized),
        *(kern_glyph_cell(name) for name in spec.kern_glyphs),
    ]


def _run_kern(
    verb: str,
    spec: ResolvedSpec,
    cells: Sequence[tuple[CellId, GlyphRecord]],
    realized: Sequence[tuple[CellId, GlyphRecord]],
    tables: Sequence[KernTableInput],
    ss10: Sequence[tuple[str, int]],
    *,
    build: bool,
) -> tuple[object, bytes, list[CellId]]:
    """Run `verb` over one kern request as `resolve_kern` says (`_kern_output`), and return its answer parsed, its bytes, and the cells its indexes count through (`_kern_cells`). An answer that is not JSON raises `KernelRunError`."""
    stdout, _peaks = _kern_output(verb, spec, cells, realized, tables, ss10, build=build)
    try:
        answer = json.loads(stdout)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise KernelRunError(f"the kernel's {verb} answer is not JSON: {error}") from None
    return answer, stdout, _kern_cells(spec, cells, realized)


def _issues_of(answer: Mapping[str, Any], verb: str) -> tuple[tuple[str, ...], tuple[tuple[str, str], ...]]:
    """The configurations and the authoring errors of a `{"configs": [...], "issues": [[code, message], ...]}` answer: distinct names, and nonempty `[code, message]` pairs. Anything else raises `KernelRunError`."""
    configs, issues = answer["configs"], answer["issues"]
    if (
        not isinstance(configs, list)
        or not all(isinstance(config, str) for config in configs)
        or len(set(configs)) != len(configs)
    ):
        raise KernelRunError(f"{verb} named its configurations {configs!r:.200}, not distinct names")
    if (
        not isinstance(issues, list)
        or not issues
        or not all(
            isinstance(issue, list) and len(issue) == 2 and all(isinstance(part, str) for part in issue)
            for issue in issues
        )
    ):
        raise KernelRunError(f"{verb} answered issues that are not [code, message] pairs: {issues!r:.200}")
    return tuple(configs), tuple((code, message) for code, message in issues)


def _internal_of(answer: object) -> str | None:
    """The message of an `{"internal": message}` answer, or None for any other answer."""
    if isinstance(answer, dict) and answer.keys() == {"internal"} and isinstance(answer["internal"], str):
        return answer["internal"]
    return None


@dataclass(frozen=True)
class _DecodedBreaks:
    """A decoded `configs`, `sets` and `breaks`: the breaks, each configuration list by its index in `sets`, and each break by its position in `breaks`."""

    breaks: KernBreaks
    sets: list[tuple[str, ...]]
    pairs: list[CellPair]


def _kern_breaks_of(answer: Mapping[str, Any], cells: Sequence[CellId], verb: str) -> _DecodedBreaks:
    """Decode the `configs`, `sets` and `breaks` of a `resolve-kern` answer over the cells its indexes count through: the configurations distinct names, the configuration lists indexes into them with the empty list first, and each break two of the cells and a nonempty one of the lists, no break twice. Anything else raises `KernelRunError`."""
    if not all(isinstance(answer[key], list) for key in KERN_BREAKS_KEYS):
        raise KernelRunError(f"{verb} answered configs, sets and breaks that are not all lists")
    configs = answer["configs"]
    if not all(isinstance(config, str) for config in configs) or len(set(configs)) != len(configs):
        raise KernelRunError(f"{verb} named its configurations {configs[:20]!r}, not distinct names")
    try:
        if answer["sets"][:1] != [[]] or any(min(members, default=0) < 0 for members in answer["sets"]):
            raise IndexError
        sets = [tuple(configs[index] for index in members) for members in answer["sets"]]
    except IndexError, TypeError:
        raise KernelRunError(
            f"{verb} answered configuration lists that are not indexes into its configurations, the empty list first"
        ) from None
    merged: dict[CellPair, tuple[str, ...]] = {}
    row: Any = None
    try:
        for row in answer["breaks"]:
            left, right, through = row
            if min(row) < 0 or not through:
                raise IndexError
            merged[(cells[left], cells[right])] = sets[through]
    except IndexError, TypeError, ValueError:
        raise KernelRunError(
            f"{verb} answered a break that is not two of its {len(cells)} cells and a nonempty one of its {len(sets)} configuration lists: {row!r}"
        ) from None
    if len(merged) != len(answer["breaks"]):
        raise KernelRunError(f"{verb} answered a break twice")
    return _DecodedBreaks(KernBreaks(tuple(configs), merged), sets, list(merged))


RESOLVE_KERN_KEYS = KERN_BREAKS_KEYS | {"sides", "leading", "following", "pairs"}
"""The keys of `resolve-kern`'s answer object: the breaks' three (`KERN_BREAKS_KEYS`), then the sides, each cell's leading and following side, and the facing pairs."""

FACINGS = ("leading", "following")
"""A side's two faces, as `resolve-kern` names them (`kern.LEADING` and `kern.FOLLOWING`)."""

KernSideRow = tuple[str, str, str | None, str | None, str | None, bool]
"""One side as `resolve-kern` answers it: the rune, the face, the stance, the far-side state, the bound drawing and whether it is mixed, `kern.Side`'s fields in their order."""


@dataclass(frozen=True)
class ResolvedKernPair:
    """One facing pair as `resolve-kern` answers it: its leading and following sides as indexes into `ResolvedKern.sides`, its value, its deciders as `(record position, inherited)` with the position counting through `kern._all_records`, its configurations, and its member breaks."""

    leading: int
    following: int
    by: int
    deciders: tuple[tuple[int, bool], ...]
    configs: tuple[str, ...]
    members: tuple[CellPair, ...]


@dataclass(frozen=True)
class ResolvedKern:
    """What `resolve_kern` answers, as plain data for `kern.resolve` to decode: the breaks (`breaks`); every side (`sides`); each cell's leading and following side, as `(cell, index into sides)` in `kern.KernResolution`'s order; and the facing pairs in `kern.tsv` order. For the authoring errors `kern.KernError` carries, `issues` holds them and `breaks` only the configurations, and for an invariant of the kern stage that fails, `internal` holds the message `kern.KernInternalError` carries; the rest is then empty."""

    breaks: KernBreaks = field(default_factory=KernBreaks)
    sides: tuple[KernSideRow, ...] = ()
    leading: tuple[tuple[CellId, int], ...] = ()
    following: tuple[tuple[CellId, int], ...] = ()
    pairs: tuple[ResolvedKernPair, ...] = ()
    issues: tuple[tuple[str, str], ...] | None = None
    internal: str | None = None


def _is_index(value: object, bound: int) -> bool:
    return type(value) is int and 0 <= value < bound


def resolve_kern(
    spec: ResolvedSpec,
    cells: Sequence[tuple[CellId, GlyphRecord]],
    realized: Sequence[tuple[CellId, GlyphRecord]],
    tables: Sequence[KernTableInput],
    ss10: Sequence[tuple[str, int]],
    *,
    build: bool = True,
) -> ResolvedKern:
    """Resolve the spec's kern records with the kernel's `resolve-kern` subcommand (`engine/kernel-blood/kern_pairs.blood`) and return the answer as plain data (`ResolvedKern`), which `kern.resolve` decodes into a `kern.KernResolution`. `cells` are the minted cells with their glyph records, in the order of the stage's glyph mapping; `realized` the overlay source cells the stage realized; `tables` each configuration as `(config, join rows, decision table or None)`; and `ss10` each letter's copy with its source cell's index, counting through `cells` and then `realized`. One process reads the spec dump (`kernel_io.spec_bytes`), the kern request (`kernel_io.kern_request_bytes`, on its standard input) and each configuration's join rows (`table.join_tsv`), each through a pipe it inherits (`_InheritedPipes`), so nothing reaches the disk, and it reads every one to its end before it answers. A cell index in the answer counts through `cells`, `realized` and then the spec's kern glyphs in their order, each standing for its own cell (`model.kern_glyph_cell`).

    With `build` false it runs the binary already built and no compiler, raising `KernelRunError` when there is none. A failure the CLI contract distinguishes, or an answer that is not a resolution of these cells, the authoring errors, or an internal error's message, raises `KernelRunError`.
    """
    answer, stdout, cells_of = _run_kern("resolve-kern", spec, cells, realized, tables, ss10, build=build)
    internal = _internal_of(answer)
    if internal is not None:
        return ResolvedKern(internal=internal)
    if isinstance(answer, dict) and answer.keys() == {"configs", "issues"}:
        configs, issues = _issues_of(answer, "resolve-kern")
        return ResolvedKern(breaks=KernBreaks(configs=configs), issues=issues)
    if not isinstance(answer, dict) or answer.keys() != RESOLVE_KERN_KEYS:
        raise KernelRunError(
            f"resolve-kern answered {stdout[:200]!r} where one resolution, {{configs, issues}} or {{internal}} object was asked for"
        )
    decoded = _kern_breaks_of(answer, cells_of, "resolve-kern")
    sides: list[KernSideRow] = []
    for row in answer["sides"] if isinstance(answer["sides"], list) else [None]:
        if not (
            isinstance(row, list)
            and len(row) == 6
            and isinstance(row[0], str)
            and row[1] in FACINGS
            and all(part is None or isinstance(part, str) for part in row[2:5])
            and isinstance(row[5], bool)
        ):
            raise KernelRunError(
                f"resolve-kern answered a side that is not [rune, facing, stance, state, bitmap, mixed]: {row!r}"
            )
        sides.append((row[0], row[1], row[2], row[3], row[4], row[5]))
    placed: dict[str, tuple[tuple[CellId, int], ...]] = {}
    for facing in FACINGS:
        entries = answer[facing]
        if not isinstance(entries, list) or not all(
            isinstance(entry, list)
            and len(entry) == 2
            and _is_index(entry[0], len(cells_of))
            and _is_index(entry[1], len(sides))
            and sides[entry[1]][1] == facing
            for entry in entries
        ):
            raise KernelRunError(
                f"resolve-kern answered {facing} sides that are not [cell, side] pairs of its cells and its {facing} sides"
            )
        if len({cell for cell, _side in entries}) != len(entries):
            raise KernelRunError(f"resolve-kern answered a cell's {facing} side twice")
        placed[facing] = tuple((cells_of[cell], side) for cell, side in entries)
    records = sum(
        len(block.records)
        for block in (
            *(rune.kern for rune in spec.runes.values()),
            *(glyph.kern for glyph in spec.kern_glyphs.values()),
            *(group.kern for group in spec.kern_groups.values()),
        )
    )
    pairs: list[ResolvedKernPair] = []
    for row in answer["pairs"] if isinstance(answer["pairs"], list) else [None]:
        if not (
            isinstance(row, list)
            and len(row) == 6
            and _is_index(row[0], len(sides))
            and sides[row[0]][1] == "leading"
            and _is_index(row[1], len(sides))
            and sides[row[1]][1] == "following"
            and type(row[2]) is int
            and isinstance(row[3], list)
            and all(
                isinstance(decider, list)
                and len(decider) == 2
                and _is_index(decider[0], records)
                and isinstance(decider[1], bool)
                for decider in row[3]
            )
            and _is_index(row[4], len(decoded.sets))
            and isinstance(row[5], list)
            and row[5]
            and all(_is_index(member, len(decoded.pairs)) for member in row[5])
        ):
            raise KernelRunError(
                f"resolve-kern answered a facing pair that is not [leading side, following side, by, deciders, configs, members] over its sides, its {records} records, its configuration lists and its breaks: {row!r:.200}"
            )
        pairs.append(
            ResolvedKernPair(
                leading=row[0],
                following=row[1],
                by=row[2],
                deciders=tuple((record, inherited) for record, inherited in row[3]),
                configs=decoded.sets[row[4]],
                members=tuple(decoded.pairs[member] for member in row[5]),
            )
        )
    return ResolvedKern(
        breaks=decoded.breaks,
        sides=tuple(sides),
        leading=placed["leading"],
        following=placed["following"],
        pairs=tuple(pairs),
    )


KERN_INVENTORY_SUMMARY_KEYS = frozenset({"texts", "pairs", "settled", "sources"})
"""The keys of the summary line `kern-inventory` answers before the document: the counts a build's inventory stage prints (`InventoryCounts` in `engine/build-blood/kern_inventory.blood`)."""


@dataclass(frozen=True)
class KernInventory:
    """What `kern_inventory` answers, as plain data: the document's bytes as `kern-inventory.json` holds them, its trailing newline included, the counts the build's timing line reports, the texts, the facing pairs, the texts settled and how many facing pairs each step of the ladder witnessed (`sources`, `bare` for those with no witness text), and the process's resident peak in bytes (`resident`, None where it cannot be read). For the authoring errors `kern.KernError` carries, `issues` holds them and `configs` the configurations; for an invariant of the kern stage that fails, `internal` holds the message `kern.KernInternalError` carries; and for what `kern_inventory.KernInventoryError` carries, `refused` holds its message. The rest is then empty."""

    document: bytes = b""
    texts: int = 0
    pairs: int = 0
    settled: int = 0
    sources: Mapping[str, int] = field(default_factory=dict)
    resident: int | None = None
    configs: tuple[str, ...] = ()
    issues: tuple[tuple[str, str], ...] | None = None
    internal: str | None = None
    refused: str | None = None


def kern_inventory(
    spec: ResolvedSpec,
    cells: Sequence[tuple[CellId, GlyphRecord]],
    realized: Sequence[tuple[CellId, GlyphRecord]],
    tables: Sequence[KernTableInput],
    ss10: Sequence[tuple[str, int]],
    *,
    words: Sequence[Sequence[int]],
    marks: Mapping[str, int],
    stamp: Mapping[str, str],
    answers: Iterable[kernel_io.SettleAnswer] | None = None,
    unlisted: str = "refused",
    modes: SettlementModes | None = None,
    build: bool = True,
) -> KernInventory:
    """Build the kern inventory with the kernel's `kern-inventory` subcommand (`engine/kernel-blood/kern_ladder.blood`, `engine/kernel-blood/kern_document.blood`) and return its answer as plain data (`KernInventory`). It takes `resolve_kern`'s inputs, which it hands the kernel the same way, and the inventory section of the request (`kernel_io.inventory_section`): the Manual's words, each kern glyph's code point and the stamp. One process collects the breaks, resolves the records, finds the witnesses, settling each candidate text through one settled-window walk per configuration it keeps for the run, and writes the document; the answer carries the process's resident peak beside it (`_run_kernel_reaped`). With `answers` it settles from those canned answers instead (`kernel_io.settle_answers_json`, on a pipe of its own), answering a text they do not list as `unlisted` says. `modes` names the settlement mode set; without it the process's defaults apply.

    With `build` false it runs the binary already built and no compiler, raising `KernelRunError` when there is none. A failure the CLI contract distinguishes, a formation question the guard cannot answer and a text the canned answers lack among them, or an answer that is not a summary line and one line of document, the authoring errors, an internal error's message or a refusal's, raises `KernelRunError`.
    """
    stdout, peaks = _kern_output(
        "kern-inventory",
        spec,
        cells,
        realized,
        tables,
        ss10,
        build=build,
        inventory=kernel_io.inventory_section(words, marks, stamp),
        answers=(
            None
            if answers is None
            else (kernel_io.settle_answers_json(answers, unlisted=unlisted) + "\n").encode()
        ),
        flags=settlement_flags(modes),
    )
    head, _newline, document = stdout.partition(b"\n")
    try:
        answer = json.loads(head)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise KernelRunError(f"the kernel's kern-inventory answer is not JSON: {error}") from None
    if not isinstance(answer, dict):
        raise KernelRunError(f"kern-inventory answered {head[:200]!r}, which is no JSON object")
    if not document:
        internal = _internal_of(answer)
        if internal is not None:
            return KernInventory(internal=internal)
        if answer.keys() == {"configs", "issues"}:
            configs, issues = _issues_of(answer, "kern-inventory")
            return KernInventory(configs=configs, issues=issues)
        if answer.keys() == {"inventory_error"} and isinstance(answer["inventory_error"], str):
            return KernInventory(refused=answer["inventory_error"])
    if answer.keys() != KERN_INVENTORY_SUMMARY_KEYS:
        raise KernelRunError(
            f"kern-inventory answered {head[:200]!r} where one summary line and the document, or one {{internal}}, {{configs, issues}} or {{inventory_error}} line, was asked for"
        )
    counts = [answer[key] for key in ("texts", "pairs", "settled")]
    sources = answer["sources"]
    if (
        not all(type(count) is int and count >= 0 for count in counts)
        or not isinstance(sources, dict)
        or not all(type(count) is int and count > 0 for count in sources.values())
        or sum(sources.values()) != answer["pairs"]
    ):
        raise KernelRunError(
            f"kern-inventory answered counts that are not the texts, the facing pairs, the texts settled and the facing pairs by step: {head[:200]!r}"
        )
    if not document.endswith(b"\n") or b"\n" in document[:-1] or len(document) < 3:
        raise KernelRunError("kern-inventory answered a document that is not one line with its newline")
    return KernInventory(
        document=document,
        texts=answer["texts"],
        pairs=answer["pairs"],
        settled=answer["settled"],
        sources=sources,
        resident=peaks.resident,
    )


def _guard_verdicts(spec: ResolvedSpec, spec_path: Path, config: str | None = None) -> FormationGuard:
    """Run `guard-sweep` over one already-dumped spec and parse its complete output. Without `config` the verdicts quantify over the powerset; with one they are that configuration's, named as `conform.ACCEPTANCE_CONFIGS` names it so the no-feature configuration can be named. Completeness and uniqueness are checked here instead of left to a consumer's lookup miss, because a clean kernel exit that omitted or duplicated a row is a kernel interface failure. Its callers are `guard_sweep` and `guard_sweep_under`, which only tests call."""
    arguments = [str(BINARY), "guard-sweep", str(spec_path)]
    if config is not None:
        arguments.append(f"--config={config}")
    finished = _run_kernel(arguments, "guard-sweep", timeout=TIMEOUT)
    errors = finished.stderr.decode(errors="replace").strip()
    if finished.returncode == 2:
        raise KernelRunError(
            f"kernel does not support guard-sweep yet, or rejected the invocation as a usage error: {errors} ({' '.join(arguments)})"
        )
    if finished.returncode != 0:
        raise KernelRunError(f"the kernel exited {finished.returncode} on guard-sweep: {errors}")
    if errors:
        raise KernelRunError(f"the kernel wrote to stderr on a clean guard-sweep exit: {errors}")
    try:
        lines = finished.stdout.decode().splitlines()
    except UnicodeDecodeError as error:
        raise KernelRunError(f"the kernel wrote non-UTF-8 guard-sweep output: {error}") from None

    rune_names = frozenset(spec.runes)
    ligature_names = frozenset(name for name, rune in spec.runes.items() if rune.sequence)
    verdicts: FormationGuard = {}
    for line_number, line in enumerate(lines, 1):
        fields = line.split("\t")
        if len(fields) != 4:
            raise KernelRunError(
                f"guard-sweep line {line_number} has {len(fields)} tab-separated fields, expected 4: {line!r}"
            )
        ligature, right1_name, right2_name, verdict = fields
        if ligature not in ligature_names:
            raise KernelRunError(
                f"guard-sweep line {line_number} names non-ligature {ligature!r} as its ligature"
            )
        if right1_name not in rune_names:
            raise KernelRunError(
                f"guard-sweep line {line_number} names unknown first-slot rune {right1_name!r}"
            )
        right1 = settle.RightToken("letter", right1_name)
        if right2_name in rune_names:
            right2 = settle.RightToken("letter", right2_name)
        else:
            right2 = GUARD_TAIL_TOKENS.get(right2_name)
            if right2 is None:
                raise KernelRunError(
                    f"guard-sweep line {line_number} names unknown second-slot token {right2_name!r}"
                )
        if verdict not in ("blocked", "free"):
            raise KernelRunError(
                f"guard-sweep line {line_number} has unknown verdict {verdict!r}, expected 'blocked' or 'free'"
            )
        key = (ligature, right1, right2)
        if key in verdicts:
            raise KernelRunError(f"guard-sweep line {line_number} duplicates {fields[:3]}")
        verdicts[key] = verdict == "blocked"

    letters = tuple(settle.RightToken("letter", name) for name in sorted(rune_names))
    second_slots = (*letters, *GUARD_TAIL_TOKENS.values())
    expected = {
        (ligature, right1, right2)
        for ligature in ligature_names
        for right1 in letters
        for right2 in second_slots
    }
    missing = expected - verdicts.keys()
    extra = verdicts.keys() - expected
    if missing or extra:
        detail = []
        if missing:
            detail.append(f"missing {len(missing)}")
        if extra:
            detail.append(f"carrying {len(extra)} unexpected")
        raise KernelRunError(
            f"guard-sweep returned an incomplete guard verdict map ({', '.join(detail)} verdicts)"
        )
    return verdicts


def guard_sweep(spec: ResolvedSpec) -> FormationGuard:
    """The kernel's complete configuration-independent late-formation guard verdicts for `spec`, parsed into Python model tokens. Tests are its users. One `guard-sweep` invocation runs per spec identity per process, however many tests ask. The first sweep in a process takes about a fifth of a second and a repeat about a twentieth, and the mapping has one entry per ligature, first-slot rune and second-slot token. Formation comes before every other stage, so each text settled over one spec would otherwise spawn for the same result. The returned mapping is the memo's own and is shared; treat it as read-only and copy it before changing it."""
    key = id(spec)
    with _GUARD_SWEEPS_LOCK:
        held = _GUARD_SWEEPS.get(key)
        if held is not None and held[0] is spec:
            _GUARD_SWEEPS.move_to_end(key)
            return held[1]
        spec_path = _spec_dump(spec)
        ensure_built()
        verdicts = _guard_verdicts(spec, spec_path)
        _GUARD_SWEEPS[key] = (spec, verdicts)
        _GUARD_SWEEPS.move_to_end(key)
        while len(_GUARD_SWEEPS) > _GUARD_SWEEPS_CAP:
            _GUARD_SWEEPS.popitem(last=False)
        return verdicts


def guard_sweep_under(spec: ResolvedSpec, features: frozenset[str]) -> FormationGuard:
    """The late-formation guard verdicts as one configuration alone produces them, with the same keys as `guard_sweep`'s. Every call is a kernel invocation, with no memo, because nothing that ships reads per-configuration verdicts. The engine tests call it once per configuration to compare each configuration's verdicts with the quantified ones."""
    spec_path = _spec_dump(spec)
    ensure_built()
    return _guard_verdicts(spec, spec_path, "+".join(sorted(features)) or "default")


def build_tables(spec: ResolvedSpec, features: frozenset[str]) -> tuple[DecisionTable, JoinTable]:
    """One configuration's decision and join tables, in memory, leaving no files: one `build-tables` process (`build_table_files`) into a scratch directory, then the windows payload and the join TSV read back from it. The rows are read in full here, unlike on the build's own path, because a caller of this function wants the table, and the table is fixture-sized; `table_build_exec.build_tables` reads a build's heads. The kernel raises its own errors during enumeration and folding (E-UNACCEPTED-EXIT, and the fold's checks in `engine/kernel-blood/fold.blood`), so a returned table has passed them."""
    with tempfile.TemporaryDirectory() as scratch:
        tables = Path(scratch)
        ensure_built()
        config = feature_config_token(features)
        build_table_files(
            kernel_io.spec_bytes(spec),
            tables,
            [config],
            inputs=UNSTAMPED_WINDOWS,
            threads=1,
            symbols=len(labels.spec_alphabet(spec)),
        )
        with windows_payload(tables, config).open("rt", encoding="utf-8") as handle:
            _stamp, decision = table.read_windows(handle)
        return decision, table.read_join_tsv(tables / f"joins-{config}.tsv")


def main() -> None:
    """`make kernel-build`: build the kernel with the compiler's own output on the terminal, so an author sees every diagnostic, and report a failed build in one line instead of a traceback."""
    try:
        build_binary(capture=False)
    except (KernelBuildError, KernelRunError) as error:
        raise SystemExit(str(error)) from None


if __name__ == "__main__":
    main()
