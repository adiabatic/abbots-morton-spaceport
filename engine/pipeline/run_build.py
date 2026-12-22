"""The integration driver: runs the full pipeline over the real rune files and writes its artifacts under engine/out/build/.

First, `build_tables` builds the decision and join tables for every settlement configuration (`conform.SETTLEMENT_CONFIGS`) in one kernel-crate process. It enumerates and folds `default` first and each other configuration as a delta over `default`'s memo. As it folds each configuration it checks first-match-wins against the rows, writes the TSVs, writes one certificate per rule built from the table's row chains, and writes the window enumeration stamped with the fingerprint of its sources, as the rows that differ from the previous build's where there is one. `--conform-only` takes its glyph inventory from that enumeration's head file and stops with an error when it is stale or missing. Each configuration's windows head is committed on a background pool once its payload is written. A bare run runs the crate only when its input has moved since the last green run: when the table-reuse record a green run leaves under engine/out/build holds the same key (`table_reuse_lines`: the spec dump, the binary, the crate's sources and the roster, the table build's driver in this file, the configurations and the mode flags) and every table file still has the raw digest it records, the build re-stamps each configuration's head file with this run's sources instead, and its tables are byte for byte what the crate would write (`build_tables`). Every later stage below runs over them as over a build's, the string replay and the shipped-order walk included.

Two branches then run over the tables. The table-only branch (`_run_table_gates`, on one background thread) runs the string replay (`run_replay_strings`, recorded in `replay_summary.json`), which walks every configuration's stored rules over every text up to `REPLAY_MAX_LENGTH` against the crate's own settlement, then the witness stage (`run_rule_witnesses`, one `witness-rules` crate process over every configuration, recorded in `witness_summary.json`), which settles every certificate and checks that its rule fires. Beside those two it runs the shipped-order walk (`run_emitted_order`) over the shipped order and the label contexts the glyph chain's emission hands it. The glyph chain (`_run_glyph_chain`, on the calling thread) is one process of the build crate (`ams-build after-tables`, engine/build-rs/src/after_tables.rs, through engine/pipeline/after_tables_exec.py), which starts once each configuration's windows head is committed, since the crate reads the tables from the heads, and runs four phases. It mints the glyphs (settled cells named by their cell labels, the raw cmap glyphs, the marker, locked and ss10 copies, the glyphs the variation sequences select, and the namer dot pair), runs the kern stage, whose table is `kern.tsv`, runs the defect gates under the reviewed allow-list with every kerned break at its kerned offset (engine/build-rs/src/glyph_chain.rs), and emits GSUB and GPOS (engine/build-rs/src/emit.rs): the rune feature text, the kern lookup among it, `behavior_classes.json`, the record key `engine/tools/deep_sweep.py` reads, the shipped order and contexts the walk takes, which it hands over while it goes on, and the plan read-back checks the font against. It compiles the font from what it minted and emitted (engine/build-rs/src/compile.rs): the whole Senior Regular, as `make all` ships it (the rune glyphs with the Latin, Shavian, punctuation and symbol glyphs, the metadata, the variation sequences and the Latin `kern`, `ccmp` and `mark` features of glyph_data/), and Bold beside it as `BOLD_FONT`, which shares Regular's layout tables, so every gate below runs on the bytes that ship. It computes the build's intent for the font from the glyph files (engine/build-rs/src/readback_intent/senior.rs) and reads both written fonts back from their files (engine/build-rs/src/readback.rs): against the emission's plan, against that intent for its glyphs, advances, cmap and GDEF glyph classes, and the glyph-facts sidecar against its glyph order, with the GSUB's uint16 subtable-offset headroom held to its floor and the settlement lookup's largest packed group to its ceiling in the same parse. Once read-back passes it writes `kern-classes.json`, the kern lookup's classes the conformance sweep checks shaped breaks against, and the sidecar, and then keeps or builds `kern-inventory.json`, the review app's kerning view's data (engine/pipeline/kern_inventory.py). Its `[t] readback` line ends with HEAD's short commit id, the settlement lookup's size figures and the process's resident peak so far, so the timings journal keeps them for every build and `make cycle-timings ARGS='--by-commit'` lists them.

`full_run` then runs the Manual-pin gate (engine/pipeline/run_build_gates.py) and joins the table-only branch before it decides the build gate. The join raises the first failure in serial order (the packing, the replay, the witnesses, the shipped order), and any of those is raised in place of a glyph-chain failure, so a failing build reports what a serial build would.

Settlement-lookup outcomes are `settle.cell_label` names, so the decision-table rules and the compiled glyph set use the same names. The raw cmap glyph for each rune is the bare rune name, drawn as the isolated cell with no curs anchors. Marker, locked, and ss10 copies reuse that drawing. Under ss10 the ss10 input substitution replaces every letter's cmap glyph with its anchor-free `.ss10` copy before formation, so no ligature forms, nothing settles, each letter keeps its own cluster, and every junction is a break. That is why the overlay configuration (`conform.OVERLAY_CONFIGS`) has no table: read-back checks that the ss10 input substitution covers every letter cmap glyph and that the copies appear in no other stage, and the conformance sweep (gate:conform's exhaustive HarfBuzz sweep) sweeps the overlay at `conform.OVERLAY_MAX_LENGTH`.

The split-buffer check runs inside gate:conform's sweep, at maximum length 4 on every build and at maximum length 5 or more through `make conform-deep`. Read-back's boundary-glyphs stage checks the ZWNJ glyph's zero advance and empty outline on the written font bytes, so the conformance sweep does not check them at every shaped slot.

Run as `uv run python -m engine.pipeline.run_build`. The entry (`cli`) refuses while the alphabet switch (`spec_load.RUNES_ENV`) is set outside the fault kit, and otherwise hands the command line to `run_build_gates.main`, which parses it and calls `full_run` for a bare run. A bare run by hand reuses the tables on disk as the artifact cycle's build step does whenever the table-reuse record allows it; `--fresh-tables` runs the crate whatever the record says, and the cycle passes it under its own `--fresh`. `--conform-only` runs only the conformance sweep against the Senior-Regular.otf on disk. `--gates-only` re-runs the defect gate and the Manual-pin gate over the tables and font already on disk, without rebuilding anything. It is the fast way to re-check an edit to a gate-side input: the contact allow-list the defect gate reads, or the gate-side code (`fingerprint.gate_side_paths`: the modules `fingerprint.GATE_SIDE_CODE_MODULES` names and the pin checker's files in the sweep crate). The tables' stamp leaves all of these out (`fingerprint.table_code_paths`; engine/test_build_code_closure.py checks that the build never reaches that code). A `--gates-only` pass records run_build's green when a prior green exists and everything that changed since is gate-side, so the artifact cycle plans this gates-only rerun itself and the pass after it skips run_build.
"""

from __future__ import annotations

import ast
import copy
import fcntl
import filecmp
import functools
import gc
import glob
import gzip
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import zlib
from concurrent.futures import Future, ThreadPoolExecutor, as_completed
from contextlib import ExitStack, contextmanager, suppress
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Callable, Iterable, Iterator, Mapping, NoReturn, Protocol, Sequence


from engine.pipeline import (
    after_tables_exec,
    build_exec,
    compile_exec,
    conform,
    defects,
    fingerprint,
    glyph_chain_exec,
    kern_inventory,
    kernel_exec,
    kernel_io,
    output_sink,
    readback_exec,
    row_delta,
    run_build_exec,
    spec_load,
    table_build_exec,
)
from engine.pipeline import table as table_module
from engine.pipeline.after_tables_exec import BOLD_FONT, REGULAR_FONT, ShippedOrder
from engine.pipeline.model import (
    ResolvedSpec,
)
from engine.pipeline.spec_load import load_default_spec
from engine.pipeline.table import DecisionTable
from engine.tools import console
from engine.tools.cycle_timings import record_pool
from engine.tools.memory_budget import usable_cores
from engine.tools.peak_rss import (
    ReapedPeaks,
    footprint_token,
    peak_rss_self_bytes,
    process_peak_rss_bytes,
    rss_token,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
OUT_DIR = REPO_ROOT / "engine" / "out" / "build"
CONTACT_ALLOW_YAML = REPO_ROOT / "engine" / "contact-allow.yaml"


def memo_structure_stamp(spec: ResolvedSpec, root: Path = REPO_ROOT) -> str:
    """Return the table build's structure stamp, the `structure` its `TableBuildRecord` carries: what the crate reads apart from each rune's content and each predicate class's membership. The crate reads nothing but the spec dump and its command line (`kernel_exec.build_table_files`). The lines are the code `table_build_code_paths` names (the crate, and the module-grain import closure of `kernel_exec` and `kernel_io` outside engine/test_review_code_closure.py's `WIDTH_AND_TELEMETRY_MODULES`, so the width and telemetry helpers that closure stops at are not hashed), the dumped registry with each class reduced to its name (`_registry_digest`), the rune order, the semantics tokens, the alphabet with its ligature sequences and the resolved rune-local groups, and the capability features. The rest of `fingerprint.table_code_paths` and the data files reach the crate, if at all, only through the dump, or through command-line values that change no table: the width, which the crate's unit test `a_table_fan_out_files_the_same_bytes_at_every_width` (engine/kernel-rs/src/fanout.rs) shows changes no table; the schedule flags, which the identity tests in engine/kernel-rs/tests/cli.rs and engine/test_kernel_exec.py show change no table; and `--inputs` and `--timings`, which only label or time what the crate writes. So an edit to the spec loader, to an emitter, to read-back or to run_build.py moves none of these code lines, and it moves the stamp only where it changes the dump or what the stamp's own code in run_build.py and `spec_load.capability_features` compute from it; `replay_structure_stamp` hashes that code instead. The table-reuse record's key holds it beside the dump's own digest and the driver's (`table_reuse_lines`)."""
    from engine.pipeline import spec_load

    lines = [
        *fingerprint.path_lines(root, table_build_code_paths(root)),
        f"registry\t{_registry_digest(spec)}",
        "rune_order\t" + ",".join(spec.runes),
        "semantics\t" + "+".join(kernel_exec.enumeration_tokens()),
        f"structure\t{_classless_structure_digest(spec)}",
        "capabilities\t" + ",".join(spec_load.capability_features(spec)),
    ]
    return hashlib.sha256("\n".join(lines).encode()).hexdigest()


def _registry_digest(spec: ResolvedSpec) -> str:
    """The SHA-256 of the registry's part of the spec dump (`kernel_io.registry_payload`) with each predicate class reduced to its name, in dump order. Membership stays out, so a rune joining a class leaves the structure stamp where it was. The keys keep the dump's order, because the crate stores every mapping in that order (engine/kernel-rs/src/model.rs)."""
    registry = kernel_io.registry_payload(spec.registry)
    payload = {**registry, "predicate_classes": list(registry["predicate_classes"])}
    return hashlib.sha256(json.dumps(payload, separators=(",", ":")).encode()).hexdigest()


def _classless_structure_digest(spec: ResolvedSpec) -> str:
    """`spec_load.spec_structure_digest` less the predicate classes: the alphabet with its ligature sequences and the resolved rune-local groups."""
    payload = {
        "runes": {name: list(rune.sequence) if rune.sequence else None for name, rune in spec.runes.items()},
        "groups": {
            name: {group: sorted(members) for group, members in rune.policy.groups.items()}
            for name, rune in spec.runes.items()
            if rune.policy.groups
        },
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


TABLE_BUILD_CODE_MODULES = frozenset(
    {
        "engine/pipeline/kernel_exec.py",
        "engine/pipeline/kernel_io.py",
        "engine/pipeline/labels.py",
        "engine/pipeline/model.py",
        "engine/pipeline/output_sink.py",
        "engine/pipeline/row_delta.py",
        "engine/pipeline/settle.py",
        "engine/pipeline/table.py",
    }
)


def table_build_code_paths(root: Path = REPO_ROOT) -> list[Path]:
    """Return the code that `memo_structure_stamp` and a `TableBuildRecord`'s `code` digest both hash: the crate's manifest, lock and sources, and the modules `TABLE_BUILD_CODE_MODULES` names, as repo-relative paths. That roster is the module-grain import closure of the crate driver (`kernel_exec`, whose `build_table_files` runs the crate and is the whole timed `kernel_build_tables` span) and of the spec dump's writer (`kernel_io`), outside engine/test_review_code_closure.py's `WIDTH_AND_TELEMETRY_MODULES`. Being an import closure, it also holds modules the two import for work other than running the crate and writing the dump, and hashing those only moves the stamp and `code` more often. engine/test_build_code_closure.py checks the roster against that closure in both directions. The rest of `fingerprint.table_code_paths` reaches the crate, if at all, only through the dump, or through command-line values that change no table (`memo_structure_stamp` names them). So an edit there moves the structure stamp only where it changes the dump or the code that computes the stamp: the stamp's own code in run_build.py, `spec_load.capability_features`, and the file digests `fingerprint.path_lines` takes. An `alphabet.ALPHABET` edit and a gate edit such as one to `conform` keep `code`, so a build before an alphabet change can be paired with the first build after it."""
    kernel = root / "engine" / "kernel-rs"
    named = {root / relative for relative in TABLE_BUILD_CODE_MODULES}
    return [path for path in fingerprint.table_code_paths(root) if kernel in path.parents or path in named]


@dataclass(frozen=True)
class TableBuildRecord:
    """What the timings journal records of a table build into an `out_dir`, so that two builds with the same code and a different alphabet can be paired across an alphabet change: the structure stamp (`memo_structure_stamp`, which hashes the code `code` covers beside the dumped registry, the rune order, the semantics tokens, the alphabet and the capability features, so under one `code` it moves with the spec, with the mode set, or with an edit to its own code in run_build.py or to `spec_load.capability_features`, which `code` does not cover), the digest of the code the table build runs (`table_build_code_paths`, through `fingerprint.code_file_digest`, which drops its Python files' docstrings and its Rust files' whole-line comments and hashes the crate's manifest and lock as raw bytes), the table build's width, and the number of runes in the alphabet. Every build enumerates cold, since none reads a memo an earlier build wrote. `tokens` writes the record as the `key=value` tail of the `[t] kernel_build_tables` line, and `cycle_timings.parse_inner_timings` reads each token back under its key. A pass that reuses the tables runs no build and carries no record (`build_tables`)."""

    structure: str
    code: str
    width: int
    runes: int

    def tokens(self) -> str:
        return " ".join(
            [
                f"structure={self.structure}",
                f"code={self.code}",
                f"width={self.width}",
                f"runes={self.runes}",
            ]
        )


def table_build_record(spec: ResolvedSpec, width: int, root: Path = REPO_ROOT) -> TableBuildRecord:
    """Return the `TableBuildRecord` of a build of `spec` at `width`. `build_tables` takes the record before the crate starts, so an edit made while the crate runs cannot give `structure` or `code` a tree the build did not run."""
    return TableBuildRecord(
        structure=memo_structure_stamp(spec, root),
        code=fingerprint.hash_paths(root, table_build_code_paths(root)),
        width=width,
        runes=len(spec.runes),
    )


def _table_build_tail(record: TableBuildRecord | None, peaks: ReapedPeaks) -> str | None:
    """Return the tail of the `[t] kernel_build_tables` line: the build's `TableBuildRecord` tokens when it has one, then the `build-tables` process's own resident peak and peak footprint (`rss_token`, `footprint_token`), each where it was read. The kernel-build row of `make job-costs` reads the footprint beside the build step's peak."""
    tokens = [record.tokens()] if record is not None else []
    if peaks.resident is not None:
        tokens.append(rss_token(peaks.resident))
    if peaks.footprint is not None:
        tokens.append(footprint_token(peaks.footprint))
    return " ".join(tokens) or None


# The phase lines of the build this invocation ran, for its check line: the crate's `[t]` lines, the `kernel_build_tables` line with its `TableBuildRecord` tokens and the `build-tables` process's resident peak and peak footprint, then the `readback` line with the settlement lookup's figures and the commit. A cycle's build step parses the same lines from the output it captured, but a standalone check line has none, so `build_tables` and the glyph chain keep them here, `run_build_gates.main` empties the list when an invocation starts, and `run_build_gates._record_cli_check` parses it.
_build_phase_lines: list[str] = []


def head_commit(root: Path = REPO_ROOT) -> str | None:
    """Return HEAD's short commit id, or None when git cannot name one. It names the commit the working tree was at, not the tree itself: a build of uncommitted edits, such as the pass made before a commit, records the commit those edits sit on."""
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"], cwd=root, capture_output=True, text=True, check=True
        )
    except OSError, subprocess.CalledProcessError:
        return None
    return result.stdout.strip() or None


def _table_build_threads(
    kernel_threads: int | None, configs: int = len(conform.SETTLEMENT_CONFIGS), from_scratch: bool = False
) -> int:
    """Return the table build's width for a build of `configs` configurations: `kernel_threads`, or the memory-derived `kernel_exec.kernel_threads_default`, which parks one fold product per configuration and books each slot from scratch when `from_scratch` says no configuration shares `default`'s memo, capped at the settlement configuration count and the cores this process may run on. The string replay uses `_replay_threads` instead."""
    return max(
        1,
        min(
            kernel_threads or kernel_exec.kernel_threads_default(configs=configs, from_scratch=from_scratch),
            len(conform.SETTLEMENT_CONFIGS),
            usable_cores(),
        ),
    )


def _replay_threads(replay_threads: int | None) -> int:
    """Return the string replay's width, the number of walks that run at once: `replay_threads`, or `kernel_exec.replay_threads_default()` (the machine's memory divided by `REPLAY_PEAK_BYTES`, one walk, with nothing co-resident subtracted), capped at the settlement configuration count and the cores this process may run on, the same three terms as `_table_build_threads`. The replay runs this many walks at once in its one crate process. The replay does not reuse the table build's width because the two stages have different memory costs. The build's width subtracts `default`'s live memo and divides by a delta's peak during enumeration, while each replay walk holds a fraction of a delta and starts after the build process has exited. Where the build's width is below the configuration count, reusing it would split the replay into two rounds. `AMS_REPLAY_THREADS` and `--replay-threads` set this width; `AMS_KERNEL_THREADS` and `--kernel-threads` do not affect it. The caps only narrow a width and never widen one."""
    return max(
        1,
        min(
            replay_threads or kernel_exec.replay_threads_default(),
            len(conform.SETTLEMENT_CONFIGS),
            usable_cores(),
        ),
    )


def _core_bound_threads(count: int) -> int:
    """Return the width of a per-configuration pool whose tasks are CPU-bound and hold nothing the memory-derived widths account for: one task per settlement configuration, capped at the cores this process may run on, and at least one. It sizes the packing, whose tasks each commit one configuration's windows head over its staged head file and the part its payload's reader wrote (`_pack_config`), on a pass that reuses the tables first gzipping the configuration's re-stamped head line, megabytes, into that head file (`_restamp_config`), and the shipped-order walks. The window payloads' readers (`_take_windows`) run outside this pool, one a configuration for the crate's whole run (`build_tables`), because each must read its pipe for as long as the crate writes it; each holds a zlib stream and a copy buffer, and `_pack_windows` over the plain `default` enumeration from a `ThreadPoolExecutor` measured 1.26s, 1.22s and 1.30s per task at widths 1, 3 and 5, with maxrss 0.044, 0.054 and 0.062 GB, so it scales flat. A shipped-order walk is one single-threaded crate process that holds the rules and labels and streams the rows, 0.105 GB of child RSS, a small fraction of the table build's peak. `AMS_KERNEL_THREADS` and `--kernel-threads` do not affect these pools: that setting exists to keep the table build out of swap, so a build set to width one narrows the crate's delta round while the packing and the walks still run every configuration at once. The string replay's setting (`_replay_threads`) affects neither pool."""
    return max(1, min(count, usable_cores()))


class Packing:
    """One table build's packing once its crate has exited cleanly, on a thread pool that can outlive `build_tables`: each configuration's staged head file renamed into place and its windows head committed over the part its payload's reader wrote (`_pack_config`), or, on a pass that reuses the tables, each configuration's re-stamped head line staged as its head file and its windows head committed over it the same way (`_restamp_config`). Each configuration's pack is a future keyed by the configuration's name, so a stage that reads a configuration's rows (`run_emitted_order`'s walks) waits for its own configuration's commit through `wait` instead of for the whole build. `build_tables` opens and closes its own `Packing` when the caller passes none, which blocks until packing finishes. `run` passes one, and the table-only branch closes it after the last walk that reads a committed head. `close` waits for every pack, shuts the pool down, reports `[t] pack_windows_total` (from the first submit to the last pack's completion, since the pool stays open across the kernel run and the walks), and raises the first pack failure."""

    def __init__(self, threads: int) -> None:
        self._pool = ThreadPoolExecutor(max_workers=threads, thread_name_prefix="pack-windows")
        self._futures: dict[str, Future[None]] = {}
        self._lock = threading.Lock()
        self._done = 0
        self._started: float | None = None
        self._finished: float | None = None
        self._closed = False

    def submit(self, config: str, task: Callable[[], None], total: int) -> None:
        def packed() -> None:
            task()
            with self._lock:
                self._done += 1
                done = self._done
                self._finished = time.perf_counter()
            console.progress(done, total, "packed configurations")

        if self._started is None:
            self._started = time.perf_counter()
        self._futures[config] = self._pool.submit(packed)

    def wait(self, config: str) -> None:
        future = self._futures.get(config)
        if future is not None:
            future.result()

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        failure: BaseException | None = None
        for future in self._futures.values():
            try:
                future.result()
            except BaseException as error:
                if failure is None:
                    failure = error
        self._pool.shutdown(wait=True)
        if self._started is not None and self._finished is not None:
            console.timing("pack_windows_total", self._finished - self._started)
        if failure is not None:
            raise failure


SEGMENT_ROUTE = "segment"
BASE_ROUTE = "base"


@dataclass
class WindowsRoute:
    """How one configuration's windows rows are written this build, decided from its head before the crate starts (`_plan_windows`), as #618's decisions 74 and 75 settle it, with no size test and no stamp clause:

    - `segment`: the rows that differ from `prior`'s, whose parts stay `opened` so that a thread a part can feed them to the crate (`prior_parts`). A build whose rows all come out the same writes the head file and the head alone.
    - `base`: the whole payload as the next generation's base, with its `reason`: `first`, no head; `unusable`, a head or a part that does not read, which the cycle reports as `rewritten whole` (`output_sink.note_rewritten`); or `fold`, `prior`'s fold is due and this configuration holds the pass's fold (`row_delta.claim_fold`), or holds `row_delta.FOLD_OVERRUN` segments past its cap (`forced`), so it folds whatever another output did.

    The payload's reader (`_take_windows`) stages the head file at `staged` and writes the base or the segment under its final name, kept in `part`; `_pack_config` commits them. A build that fails deletes them (`discard`).
    """

    config: str
    tables_dir: Path
    route: str
    reason: str = ""
    prior: row_delta.Head | None = None
    opened: row_delta.OpenParts | None = None
    forced: bool = False
    staged: Path | None = None
    part: row_delta.Part | None = None

    @property
    def output(self) -> str:
        return table_module.windows_output(self.config)

    def part_name(self) -> str:
        """The name the payload's reader writes this build's part under: the next segment of `prior`'s generation, or the next generation's base."""
        if self.route == SEGMENT_ROUTE:
            assert self.prior is not None
            return row_delta.segment_name(self.output, self.prior.generation, len(self.prior.segments) + 1)
        return row_delta.base_name(self.output, 0 if self.prior is None else self.prior.generation + 1)

    def prior_parts(self) -> list[kernel_exec.PriorPart]:
        """The parts the crate merges this configuration's rows against, base first, each fed from its open handle with its header lines dropped by the same check the plan ran on it (`_header_checks`); none off the segment route.

        Each part gets a feeder thread of its own for the crate's whole run (`kernel_exec._InheritedPipes`). Blocked feeders over six bases with an 8.7 MB head line each add 0.006 GB to their process's footprint, 0.060 GB with sixteen segments a configuration and 0.073 GB at the widest, twenty, about 0.6 MB a feeder, and the freed blocks stay in the footprint once the feeders end. No constant books them, as decision 45 and comment 07 of #618 have it: they sit in run_build's own process beside the payloads' readers, which the build-parent row of `make job-costs` reports.
        """
        if self.route != SEGMENT_ROUTE:
            return []
        assert self.prior is not None and self.opened is not None
        return [
            kernel_exec.PriorPart.gunzipped(part.name, part.rows, handle, check)
            for part, handle, check in zip(
                self.prior.parts, self.opened.handles, _header_checks(self.prior), strict=True
            )
        ]

    def head(self, stamps: dict) -> row_delta.Head:
        """The head this build commits: `prior` with the new segment, `prior` alone under this build's stamps when no row differed, or the new base."""
        if self.route == SEGMENT_ROUTE:
            assert self.prior is not None
            if self.part is None:
                return replace(self.prior, stamps=stamps)
            return row_delta.with_segment(self.prior, self.part, stamps)
        assert self.part is not None
        generation = 0 if self.prior is None else self.prior.generation + 1
        content = 0 if self.prior is None else self.prior.content + 1
        return row_delta.Head(self.output, generation, content, stamps, self.part, (), row_delta.MERGE_KEY)

    def note(self, committed: row_delta.Head) -> str:
        """The tail of `[t] pack_windows[<config>]`: what the build wrote (`wrote=head|segment|base`), a base's reason, whether a fold came at its overrun, the part's rows, their plain bytes (`rows_bytes`) and the part's packed bytes on disk (`packed_bytes`), the head file's packed bytes, which every stamped build writes, and the head's segments after the commit."""
        wrote = "head" if self.route == SEGMENT_ROUTE and self.part is None else self.route
        tokens = [f"wrote={wrote}"]
        if self.route == BASE_ROUTE:
            tokens.append(f"reason={self.reason}")
        if self.forced:
            tokens.append("overrun=true")
        if self.part is not None:
            tokens.append(
                f"rows_written={self.part.rows} rows_bytes={self.part.rows_bytes} packed_bytes={self.part.size}"
            )
        tokens.append(f"head_file_bytes={committed.stamps[table_module.HEAD_FILE_STAMP]['size']}")
        tokens.append(f"segments={len(committed.segments)}")
        return " ".join(tokens)

    def close(self) -> None:
        if self.opened is not None:
            self.opened.close()
            self.opened = None

    def discard(self) -> None:
        """Delete what this build staged or wrote under a name no head lists, for a build that failed: the staged head file and the part."""
        self.close()
        if self.staged is not None:
            self.staged.unlink(missing_ok=True)
        (self.tables_dir / self.part_name()).unlink(missing_ok=True)


def _route_of(tables_dir: Path, config: str) -> WindowsRoute:
    """One configuration's route before any fold is claimed: `segment` over a head whose every part opens, hashes to what the head records and passes its header check; otherwise a base, `first` with no head or `unusable`. Every header check a part's feeder makes runs here first (`_header_checks`, `_parts_read`), so a part an earlier format wrote, which still hashes to its head, routes to a new base instead of failing the build and every build after it. The parts no head lists and the staging files a killed writer left are deleted first (`row_delta.remove_unlisted`, `row_delta.remove_staging`)."""
    output = table_module.windows_output(config)
    row_delta.remove_staging(tables_dir, output)
    try:
        head = row_delta.read_head(tables_dir, output)
    except row_delta.HeadError:
        row_delta.remove_unlisted(tables_dir, output, None)
        return WindowsRoute(config, tables_dir, BASE_ROUTE, "unusable")
    row_delta.remove_unlisted(tables_dir, output, head)
    if head is None:
        return WindowsRoute(config, tables_dir, BASE_ROUTE, "first")
    if head.merge != row_delta.MERGE_KEY:
        return WindowsRoute(config, tables_dir, BASE_ROUTE, "unusable", prior=head)
    try:
        opened = row_delta.open_parts(tables_dir, head, sha256=True)
    except row_delta.HeadError:
        return WindowsRoute(config, tables_dir, BASE_ROUTE, "unusable", prior=head)
    if not _parts_read(opened, _header_checks(head)):
        opened.close()
        return WindowsRoute(config, tables_dir, BASE_ROUTE, "unusable", prior=head)
    return WindowsRoute(config, tables_dir, SEGMENT_ROUTE, prior=head, opened=opened)


def _header_checks(head: row_delta.Head) -> list[Callable[[gzip.GzipFile], object]]:
    """Each part's header check, base first: a callable that reads the lines before a part's rows from its decompressed stream and raises unless they are what `head` expects, the base's head line's marker and column line (`table.check_windows_header`) and each segment's header line (`row_delta.check_segment_header`). The plan runs every one before it fixes the route (`_parts_read`), and each part's feeder runs its own again to drop those lines (`WindowsRoute.prior_parts`), so the one list holds every check a feeder makes and no feeder refuses a part the plan let through."""

    def base(stream: gzip.GzipFile) -> None:
        table_module.check_windows_header(stream, head.base.name)

    def segment(number: int, stream: gzip.GzipFile) -> None:
        row_delta.check_segment_header(stream.readline(), head.output, head.generation, number, head.merge)

    return [base, *(functools.partial(segment, number) for number in range(1, len(head.segments) + 1))]


def _parts_read(opened: row_delta.OpenParts, checks: Sequence[Callable[[gzip.GzipFile], object]]) -> bool:
    """Whether every open part passes its header check (`_header_checks`), each decompressing only the lines before its rows; every handle is left at its start for its feeder."""
    for handle, check in zip(opened.handles, checks, strict=True):
        try:
            with gzip.GzipFile(fileobj=handle, mode="rb") as stream:
                check(stream)
        except OSError, EOFError, ValueError, zlib.error:
            return False
        finally:
            handle.seek(0)
    return True


def _plan_windows(tables_dir: Path, configs: Sequence[str]) -> dict[str, WindowsRoute]:
    """Decide every configuration's windows route before the crate starts (`WindowsRoute`), and print `[t] windows_plan` with how many take each route (`segment_routes=`, `base_routes=`). Each configuration's head is read and its parts hashed on a thread of its own, since zlib and the hashes release the interpreter lock. Then the pass's fold is claimed (`row_delta.claim_fold`) among the configurations whose fold is due, the one with the most segments first and then in configuration order: the one that holds it folds, and so does any at its overrun (`row_delta.fold_forced`), and the rest write a segment and wait."""
    started = time.perf_counter()
    with ThreadPoolExecutor(max_workers=max(1, len(configs)), thread_name_prefix="windows-plan") as pool:
        routes = dict(zip(configs, pool.map(functools.partial(_route_of, tables_dir), configs)))
    order = {config: position for position, config in enumerate(configs)}
    due = sorted(
        (
            route
            for route in routes.values()
            if route.route == SEGMENT_ROUTE and route.prior is not None and row_delta.fold_due(route.prior)
        ),
        key=lambda route: (-len(route.prior.segments) if route.prior is not None else 0, order[route.config]),
    )
    for route in due:
        assert route.prior is not None
        holds = row_delta.claim_fold(route.output)
        if holds or row_delta.fold_forced(route.prior):
            route.close()
            route.route, route.reason, route.forced = BASE_ROUTE, "fold", not holds
    counts = {
        kind: sum(route.route == kind for route in routes.values()) for kind in (SEGMENT_ROUTE, BASE_ROUTE)
    }
    console.timing(
        "windows_plan",
        time.perf_counter() - started,
        f"segment_routes={counts[SEGMENT_ROUTE]} base_routes={counts[BASE_ROUTE]}",
    )
    return routes


def _pack_config(
    tables_dir: Path, config: str, route: WindowsRoute | None, inputs: str | None, digest: str
) -> None:
    """Finish one configuration's packing after the crate's clean exit, once its reader's byte count has matched the crate's and its head line has parsed (`build_tables`), when the build is stamped (`route`): rename the head file its payload's reader staged (`_take_windows`) into place, and commit the windows head over it and the part the reader wrote (`row_delta.commit`, which deletes the generation a fold superseded). The head's stamps are the build's `inputs`, the crate's `digest` over the table's own rows and the head file's name, size and sha256. A base written because a head or a part did not read is counted as `rewritten whole` (`output_sink.note_rewritten`). Prints `[t] pack_windows[<config>]` with what it wrote (`WindowsRoute.note`)."""
    started = time.perf_counter()
    if route is None:
        console.timing(f"pack_windows[{config}]", time.perf_counter() - started)
        return
    assert route.staged is not None, f"{config}: the crate exited cleanly without writing its payload"
    head_file = table_module.windows_head_file(tables_dir, config)
    os.replace(route.staged, head_file)
    stamps = {
        table_module.INPUTS_STAMP: inputs,
        table_module.TABLE_DIGEST_STAMP: digest,
        table_module.HEAD_FILE_STAMP: {
            "name": head_file.name,
            "size": head_file.stat().st_size,
            "sha256": row_delta.file_sha256(head_file),
        },
    }
    committed = route.head(stamps)
    if route.reason == "unusable":
        output_sink.note_rewritten(route.output)
    row_delta.commit(tables_dir, committed)
    console.timing(f"pack_windows[{config}]", time.perf_counter() - started, route.note(committed))


class PayloadSource(Protocol):
    """What a payload's packer reads its stream through: a line, or at most so many bytes."""

    def readline(self) -> bytes: ...

    def read(self, size: int, /) -> bytes: ...


class _Counted:
    """A payload's stream beside the count of the bytes read from it, which `build_tables` checks against the count the crate wrote."""

    def __init__(self, source: PayloadSource) -> None:
        self._source = source
        self.received = 0

    def readline(self) -> bytes:
        line = self._source.readline()
        self.received += len(line)
        return line

    def read(self, size: int, /) -> bytes:
        chunk = self._source.read(size)
        self.received += len(chunk)
        return chunk


@dataclass(frozen=True)
class TakenWindows:
    """What a payload's reader kept of it (`_take_windows`): its head line, and how many bytes the reader received in all."""

    head: bytes
    received: int


def _copy_counting(source: PayloadSource, sink: row_delta.Sink, first: bytes = b"") -> tuple[int, int]:
    """Copy `first` and then the rest of `source` into `sink` a megabyte at a time, and return the lines and bytes copied."""
    rows, size = first.count(b"\n"), len(first)
    sink.write(first)
    while chunk := source.read(1 << 20):
        sink.write(chunk)
        rows += chunk.count(b"\n")
        size += len(chunk)
    return rows, size


def _take_windows(stream: PayloadSource, route: WindowsRoute | None) -> TakenWindows:
    """Read one configuration's window payload from its pipe to the end and return its head line, the one line `table.read_windows` reads with `windows=False`, beside the bytes received in all (`TakenWindows`), which `build_tables` checks against the count the crate wrote before anything is committed. With `route`, the build is stamped: the head line is staged as the head file, gzipped as a base is (`_stage_head_file`), and the rest is written as the route says, a segment of the rows that differ, under its header (`row_delta.segment_header`) and only when some row differs, or a base, the whole payload through `_pack_windows`, each under its final name, which no head lists until `_pack_config` commits it. Without it, the rest is read and dropped. An empty stream, from a crate that never opened the pipe, writes nothing."""
    source = _Counted(stream)
    head = source.readline()
    if route is None or not head:
        while source.read(1 << 20):
            pass
        return TakenWindows(head, source.received)
    route.staged = _stage_head_file(route.tables_dir, route.config, head)
    if route.route == BASE_ROUTE:
        route.part = _pack_windows(source, route.tables_dir, route.part_name(), head)
        return TakenWindows(head, source.received)
    first = source.read(1 << 20)
    if first:
        prior = route.prior
        assert prior is not None

        def fill(stream: row_delta.Sink) -> tuple[int, int]:
            stream.write(
                row_delta.segment_header(
                    prior.output, prior.generation, len(prior.segments) + 1, row_delta.MERGE_KEY
                )
            )
            return _copy_counting(source, stream, first)

        route.part = row_delta.write_part(route.tables_dir, route.part_name(), fill)
    return TakenWindows(head, source.received)


def _head_file_staging(tables_dir: Path, config: str) -> Path:
    """The name one configuration's head file is staged under, the head file's with `.tmp` added: every stamped build of the configuration writes it again, and `config_table_files` names it, so neither a killed build nor a configuration that leaves the set leaves it behind."""
    path = table_module.windows_head_file(tables_dir, config)
    return path.with_name(path.name + ".tmp")


def _stage_head_file(tables_dir: Path, config: str, head: bytes) -> Path:
    """Write one configuration's head file, its payload's head line gzipped as `_pack_windows` packs a base, under a staging name `_pack_config` renames into place, and return that name (`_head_file_staging`)."""
    staged = _head_file_staging(tables_dir, config)
    with (
        staged.open("wb") as raw,
        gzip.GzipFile(filename="", fileobj=raw, mode="wb", mtime=0, compresslevel=1) as packed,
    ):
        packed.write(head)
    return staged


def _restamp_config(
    tables_dir: Path, config: str, route: WindowsRoute, line: bytes, inputs: str | None, digest: str
) -> None:
    """Re-stamp one configuration's tables on a pass that reuses them (`build_tables`): stage `line`, its head file's line re-stamped with this build's `inputs` (`table.restamped_head_line`), as the head file, and commit its windows head over it through `_pack_config`, which a crate build whose rows all came out the same also takes, so the head file and the head are byte for byte what that build commits."""
    route.staged = _stage_head_file(tables_dir, config, line)
    _pack_config(tables_dir, config, route, inputs, digest)


TABLE_REUSE_FILENAME = "table-reuse.json"
TABLE_REUSE_FORMAT = "ams-table-reuse/1"
# The definitions in this file whose code the table-reuse key hashes beside the roster (`table_driver_digest`), with every definition here they name: the table build, which runs the crate, packs and commits its tables or re-stamps the ones on disk, and the write of the record.
TABLE_DRIVER_ENTRIES = ("build_tables", "settle_table_reuse")


@dataclass
class TableReuse:
    """One bare run's dealings with the table-reuse record under its `out_dir` (`table_reuse_lines`): `force`, run_build's `--fresh-tables`, says to run the crate whatever the record says, and `build_tables` leaves what `settle_table_reuse` writes once the whole run has gone green: the record's key as it stood before the crate would start (`lines`), the configurations built (`configs`), each one's table digest (`digests`), and whether the build reused the tables on disk (`reused`). `lines` stays None for a build that keeps no windows, which writes no record."""

    force: bool = False
    lines: dict[str, str] | None = None
    configs: tuple[str, ...] = ()
    digests: dict[str, str] = field(default_factory=dict)
    reused: bool = False


def _without_docstrings(node: ast.AST) -> ast.AST:
    """A copy of `node` with the docstring of every function, class and method in it removed, so a prose edit moves no key."""
    stripped = copy.deepcopy(node)
    for inner in ast.walk(stripped):
        if isinstance(inner, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and inner.body:
            first = inner.body[0]
            if (
                isinstance(first, ast.Expr)
                and isinstance(first.value, ast.Constant)
                and isinstance(first.value.value, str)
            ):
                inner.body = inner.body[1:] or [ast.Pass()]
    return stripped


def table_driver_digest(root: Path = REPO_ROOT) -> str:
    """The digest of the table build's driver in this file at function grain: every module-level definition `TABLE_DRIVER_ENTRIES` names, and every one those name, transitively (functions, classes and assignments, a class with its methods), each as `ast.unparse` writes it without docstrings, so comments, docstrings, layout and the order of the definitions move nothing and any edit to the code does. The driver sits outside the roster `memo_structure_stamp` hashes, and hashing the whole file would move the key on every edit to the glyph chain or the gates here, so this hashes what the build runs here and nothing else. The modules the driver calls are hashed elsewhere or change no table file: the roster's, beside the crate, by `memo_structure_stamp`; `conform`'s configuration set as the key's `configs`; the widths, which change no table; and the console and the timings journal."""
    tree = ast.parse((root / "engine" / "pipeline" / "run_build.py").read_text(encoding="utf-8"))
    defined: dict[str, list[ast.stmt]] = {}
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            defined.setdefault(node.name, []).append(node)
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for name in (inner for target in targets for inner in ast.walk(target)):
                if isinstance(name, ast.Name):
                    defined.setdefault(name.id, []).append(node)
    reached: set[str] = set()
    queue: list[str] = list(TABLE_DRIVER_ENTRIES)
    while queue:
        name = queue.pop()
        if name in reached or name not in defined:
            continue
        reached.add(name)
        for node in defined[name]:
            queue.extend(inner.id for inner in ast.walk(node) if isinstance(inner, ast.Name))
    sources = sorted({ast.unparse(_without_docstrings(node)) for name in reached for node in defined[name]})
    return hashlib.sha256("\n\n".join(sources).encode()).hexdigest()


def table_reuse_lines(
    spec_digest: str, configs: Sequence[str], structure: str, root: Path = REPO_ROOT
) -> dict[str, str]:
    """The table-reuse record's key, one line a component, over everything the crate reads and everything that decides what a build writes under its `out_dir`: the record's format; the sha256 of the spec dump's bytes (`kernel_io.spec_bytes`), which the crate reads beside its command line and nothing else (`memo_structure_stamp`); the built binary (`kernel_exec.binary_sha256`), since the repository pins no toolchain; the structure stamp (`memo_structure_stamp`), which hashes the crate's sources, manifest and lock and the roster `table_build_code_paths` names, so a width, a `*_BYTES` constant or a roster edit runs the crate; the table build's driver in this file (`table_driver_digest`), so an edit to `build_tables`, `_pack_config` or anything they call here runs the crate before any pass reuses what it writes; the configurations; and the mode flags. It leaves out the width, the schedule flags and `--inputs`, which change no table (`memo_structure_stamp` names the tests that show it), and the prior parts the crate merges against, which change only how the rows that differ are written, never the materialized table."""
    return {
        "format": TABLE_REUSE_FORMAT,
        "spec": spec_digest,
        "binary": kernel_exec.binary_sha256(),
        "structure": structure,
        "driver": table_driver_digest(root),
        "configs": ",".join(configs),
        "modes": ",".join(kernel_exec.mode_flags()),
    }


def retract_table_reuse(out_dir: Path) -> None:
    """Delete the table-reuse record under `out_dir`. `build_tables` calls it before it writes a table file, the crate's or a re-stamp's, as `run_build_gates._retract_stage_a` deletes the Stage A record before a run's first write, so a build that goes red, is killed, or tears its table set leaves no record, and the next build runs the crate whatever its key."""
    (Path(out_dir) / TABLE_REUSE_FILENAME).unlink(missing_ok=True)


def _reuse_files(tables_dir: Path, configs: Sequence[str]) -> list[Path]:
    """Every table file the configurations have on disk under `tables_dir` (`config_table_files`): each one's settlement and join tables, its windows head and head file, and every part the head lists, which is all a committed build leaves."""
    return [path for config in configs for path in config_table_files(tables_dir, config) if path.is_file()]


def _reusable_tables(
    tables_dir: Path, lines: Mapping[str, str], configs: Sequence[str]
) -> tuple[dict[str, str] | None, str]:
    """Return each configuration's table digest from the table-reuse record under `tables_dir` when its key is `lines`, the table files on disk are the ones it names, each still holds the raw sha256 it records, and each windows head records the digest it holds; otherwise None, beside the reason the crate runs."""
    path = tables_dir / TABLE_REUSE_FILENAME
    try:
        record = json.loads(path.read_bytes())
    except FileNotFoundError:
        return None, "no green build recorded the tables on disk"
    except OSError, ValueError:
        return None, f"{path.name} does not read"
    if not isinstance(record, dict) or record.get("format") != TABLE_REUSE_FORMAT:
        return None, f"{path.name} is not an {TABLE_REUSE_FORMAT} record"
    recorded, digests, files = record.get("lines"), record.get("digests"), record.get("files")
    if not isinstance(recorded, dict) or not isinstance(digests, dict) or not isinstance(files, dict):
        return None, f"{path.name} does not hold a key, digests and files"
    moved = sorted(name for name in {*lines, *recorded} if recorded.get(name) != lines.get(name))
    if moved:
        return None, f"the key moved since the last green build: {', '.join(moved)}"
    if set(digests) != set(configs) or not all(isinstance(value, str) for value in digests.values()):
        return None, f"{path.name} records the digests of other configurations"
    if {table.name for table in _reuse_files(tables_dir, configs)} != set(files):
        return None, "the table files on disk are not the ones the last green build left"
    for name, sha256 in files.items():
        try:
            if row_delta.file_sha256(tables_dir / name) != sha256:
                return None, f"{name} is not the file the last green build left"
        except OSError:
            return None, f"{name} does not read"
    for config in configs:
        try:
            head = table_module.windows_head(tables_dir, config)
        except OSError, ValueError:
            return None, f"{config}'s windows head does not read"
        if head.stamps.get(table_module.TABLE_DIGEST_STAMP) != digests[config]:
            return None, f"{config}'s windows head records another table digest"
    return {config: digests[config] for config in configs}, ""


def _restamped_heads(
    tables_dir: Path, configs: Sequence[str], inputs: str
) -> dict[str, tuple[row_delta.Head, bytes]]:
    """Each configuration's windows head beside its head file's line re-stamped with `inputs`, read through the head (`table.read_head_line`) and re-stamped where the crate writes the stamp (`table.restamped_head_line`), before a pass that reuses the tables writes anything, so a line that does not re-stamp runs the crate instead of failing the build. Raises what those two raise, and `ValueError` for a head that records no stamp."""
    restamped: dict[str, tuple[row_delta.Head, bytes]] = {}
    for config in configs:
        head, line = table_module.read_head_line(tables_dir, config)
        stamped = head.stamps.get(table_module.INPUTS_STAMP)
        if not isinstance(stamped, str):
            raise ValueError(f"{config}'s windows head records no stamp")
        restamped[config] = head, table_module.restamped_head_line(line, config, stamped, inputs)
    return restamped


def settle_table_reuse(out_dir: Path, reuse: TableReuse, spec: ResolvedSpec, root: Path = REPO_ROOT) -> None:
    """Write the table-reuse record under `out_dir` once a bare run has gone green (`full_run`), after the table-only branch, the packing included, has been joined: the key the build computed before the crate would start (`reuse.lines`), each configuration's table digest, and the raw sha256 of every table file on disk (`_reuse_files`). A build that keeps no windows wrote no key and gets no record. As `run_build_gates._settle_stage_a` declines a record whose inputs moved while the run ran, this recomputes every line of the key but the spec dump's, which the build hashed from the bytes the crate read, and writes nothing, with a warning, when one has moved. The check catches an edit still on disk at the settle, not one made and reverted while the run was going, and not an edit to the driver between its import and the build's key, the limits `table_build_record`'s stamps share. The record is written through a staging file renamed into place (`output_sink.replace_output`), so a reader finds the whole record or none. A table file or a write that fails leaves no record either, with a warning, and never turns the green run red: a missing record costs only a crate run."""
    if reuse.lines is None:
        return
    current = table_reuse_lines(reuse.lines["spec"], reuse.configs, memo_structure_stamp(spec, root), root)
    if current != reuse.lines:
        console.warn(
            "run_build: green, but the table build's code moved while it ran — table-reuse record not written"
        )
        return
    try:
        record = {
            "format": TABLE_REUSE_FORMAT,
            "lines": reuse.lines,
            "digests": reuse.digests,
            "files": {
                path.name: row_delta.file_sha256(path) for path in _reuse_files(out_dir, reuse.configs)
            },
        }
        output_sink.replace_output(Path(out_dir) / TABLE_REUSE_FILENAME, json.dumps(record, indent=1) + "\n")
    except OSError as error:
        console.warn(
            f"run_build: green, but the table files did not read — table-reuse record not written: {error}"
        )


def build_tables(
    spec: ResolvedSpec,
    out_dir: Path | None = None,
    inputs: str | None = None,
    kernel_threads: int | None = None,
    packing: Packing | None = None,
    configs: Sequence[str] = conform.SETTLEMENT_CONFIGS,
    scratch_beside_default: int | None = None,
    reuse: TableReuse | None = None,
) -> tuple[dict[str, tuple], dict[str, str]]:
    """Build the decision and join tables for the named settlement configurations, all of them unless `configs` narrows the set, or, given `reuse`, reuse the ones on disk when their input has not moved (the paragraph on `reuse` below). The resolved spec is dumped once, into a pipe one crate `build-tables` process inherits and reads it from (`kernel_exec.build_table_files`), so the dump never reaches the disk. That process enumerates `default`'s fixpoint and folds it, then enumerates each other configuration as a delta over `default`'s finished memo, or from scratch beside `default` (`scratch_beside_default`), prepares its fold as it finishes, and, once every configuration has exchanged the windows the others keep live (`engine/kernel-rs/src/crossconfig.rs`), finishes each fold. The crate writes the settlement TSV, the join TSV and the window payload itself; nothing is folded on the Python side.

    A narrowed set is for `engine/tools/scratch_build.py`, which searches for a record to change. The crate writes only the configurations it is asked for and deletes nothing, so a narrowed build into a directory another build wrote leaves that build's files for the other settlement configurations in place. `scratch_build.scratch_out_dir` keeps such builds out of `engine/out/build`. A narrowed set writes the same windows and join tables as the whole set, but its settlement tables can differ, since it has fewer configurations to import windows from. A set that does not include `default` enumerates each member from scratch, since there is no finished memo to build a delta over, so its width is derived from the from-scratch bound. The build and the artifact cycle ask for the whole set. Overlay configurations get no tables. Any table files named for a configuration outside `conform.SETTLEMENT_CONFIGS`, an overlay configuration's or one that has left the set, are removed first (`stale_table_files`), so a whole-set build leaves only its own tables in the directory.

    Each configuration's windows rows are an output in the segment format, beside a head file (`table`'s module docstring), and a stamped build writes each configuration's rows as its route says (`WindowsRoute`), decided before the crate starts (`_plan_windows`): with no size test and no stamp clause, so an alphabet change and a structure-stamp move write a segment like any other pass (#618's decisions 74 and 75). On the segment route the parts the head lists are opened with their sha256 checked before the crate starts, and a thread a part decompresses each into a pipe the crate inherits, for the crate's whole run, outside the `Packing` pool (`kernel_exec.PriorPart`), so the crate merges the configuration's rows against them at its finish and writes only the rows that differ. The plan raises the descriptor limit first (`kernel_exec.raise_descriptor_limit`), since at six configurations each at a base and twenty segments it holds a part handle, a pipe's write end and, until the crate is spawned, its read end, for each of 126 parts.

    The window payload never reaches the disk as plain text. Each configuration's payload goes through a pipe the crate inherits (`kernel_exec.stream_payloads`), which has no path, so no other process can open it and take bytes from it, and one thread a configuration, outside the `Packing` pool and whatever the crate's width, reads it for the crate's whole run (`_take_windows`): it keeps the head line, stages it as the head file and, when the build is stamped, gzips the rest into the configuration's next segment or base as the crate writes it, at compressor speed, since a packer holds only a zlib stream and a copy buffer and the compressor releases the interpreter lock. A part is written under its final name, which no head lists until the commit, and a part no head lists is deleted by the next build. Each payload's end of file comes with the crate's exit, and a payload the crate never opened is an empty stream, which packs nothing. Nothing is committed that the readers cannot vouch for. Every reader counts the bytes it received, and the crate answers the bytes it wrote of each payload beside its digest (`kernel_exec.TableBuild.windows_bytes`); a configuration whose two counts differ fails the build, naming both. Per configuration, Python then parses the kept head for the rules, the reachable cells and the fired provenance every downstream stage needs, checks its stamp, and parses the join TSV back for the defect gates, on a thread pool at the table build's width, and this call waits for them. Only after the crate's clean exit, with every reader finished, every count matched and every head parsed, is each staged head file renamed into place and each windows head committed over it (`_pack_config`), so a build whose crate or any reader fails, whose payload lost bytes, whose head does not parse, or that is interrupted before then, deletes what it staged and wrote and leaves the previous build's head file, head and parts in place. A reader's failure fails the build, as the cause of the crate's broken pipe when the reader stopped early. The commit (`_pack_config`) runs on a `Packing` pool at `_core_bound_threads` width, one task per configuration up to the cores. When `packing` is passed, the tables are returned as soon as the heads are parsed and the commits submitted, and the caller waits on each commit through `Packing.wait` and closes the pool. Without it, packing finishes before the return.

    No build reads or writes a memo file: `default`'s memo lives only inside the crate's process, so every build that runs the crate enumerates cold. A build with an `out_dir` ends its `[t] kernel_build_tables` line with its `TableBuildRecord`; a caller with no `out_dir` carries no record. Every build's line then carries the `build-tables` process's own resident peak and peak footprint (`_table_build_tail`). Either way the crate's phase lines and that line are kept in `_build_phase_lines` for run_build's check line.

    `reuse`, which only `full_run` passes, lets a stamped build into `out_dir` run no crate when nothing the crate reads, and nothing that decides what this function writes, has moved since the last green run, as the table-reuse record under `out_dir` (`TABLE_REUSE_FILENAME`) says. Before anything is written it computes the record's key (`table_reuse_lines`). When the record holds the same key, the table files on disk are the ones it names, each still has the raw sha256 it records, and each windows head records the table digest the record holds (`_reusable_tables`), the build reads each configuration's head file through its head and re-stamps the line with this build's `inputs` (`_restamped_heads`), and has the `Packing` pool stage it as the head file and commit the head over it (`_restamp_config`), as a crate build whose rows all came out the same commits them, so every table file is byte for byte what the crate would leave; the digests are the record's. A miss of any kind, a head line that does not re-stamp among them, or `reuse.force`, runs the crate, and a console line says why. Every build with an `out_dir` deletes the record (`retract_table_reuse`) after that check and before it writes anything, `stale_table_files`' deletions included, so a build that goes red, is killed, or leaves a torn table set leaves no record, and only a run that goes green writes one again (`settle_table_reuse`). A build that reused the tables ends its `[t] kernel_build_tables` line with `reused=true` in place of its record and the crate's peaks, and the line times the record's check and the head files' reads; it keeps no crate phase lines.

    `out_dir`, when given, receives each configuration's settlement and join tables (`settlement-<config>.tsv`, `joins-<config>.tsv`). The second returned mapping is each configuration's `table.table_digest` as the crate reported it, computed while the window rows are still in memory, which avoids recomputing the fixpoint, and recorded in each windows head. The crate also prints it on stdout, where `engine/tools/memory_series.py` reads it. Both returned mappings are built in `configs` order however the configurations finish, so completion order cannot affect an artifact.

    `inputs` is `tables_inputs` over the sources this spec was loaded from. Passing it with `out_dir` keeps each configuration's window rows and head file beside the TSVs under the stamp that names those sources, where `run_build_gates.run_font_conformance` reads it instead of rebuilding anything. Without it, each reader keeps the head and drops the rest of the payload, and the crate writes every payload whole. A caller building its own spec must omit it, because the fingerprint names the repository's rune files and does not describe tables built from other runes.

    `kernel_threads` is how many worker slots the build runs at once, each enumerating a delta configuration or running `default`'s fold preparation, capped at the configuration count and the cores this process may run on, neither of which is a memory limit. The default it falls back to is the memory limit: `kernel_exec.kernel_threads_default` is the widest width whose `kernel_exec.table_build_booking_bytes` fits this machine's memory, which books what `default`'s finished memo holds, one parked fold product per configuration this build names, and what each slot holds beyond its own parked product. So the cap only narrows a memory-derived width and never widens one.

    `scratch_beside_default` says at most how many of the heaviest deltas the crate enumerates from scratch beside `default` instead of over its memo, so they need not wait for it; the crate takes them in whole tiers of equal unlocking-rune count. The artifact cycle passes the count it derives beside gate:make-test's pytest pool; when it is `None`, `kernel_exec.deltas_from_scratch` derives it at the width the build takes with nothing beside it: as many as fit the memory with each booked at `kernel_exec.SCRATCH_PEAK_BYTES`.
    """
    configs = tuple(configs)
    from_scratch = "default" not in configs
    threads = _table_build_threads(kernel_threads, len(configs), from_scratch=from_scratch)
    if scratch_beside_default is None:
        scratch_beside_default = kernel_exec.deltas_from_scratch(
            threads, configs=len(configs), from_scratch=from_scratch
        )
    kernel_exec.ensure_built()
    built: dict[str, tuple] = {}
    digests: dict[str, str] = {}
    deferred = packing is not None
    packers = packing if packing is not None else Packing(_core_bound_threads(len(configs)))
    keep_windows = out_dir is not None and inputs is not None
    spec_bytes = kernel_io.spec_bytes(spec)
    with ExitStack() as scratch:
        tables_dir = (
            out_dir if out_dir is not None else Path(scratch.enter_context(tempfile.TemporaryDirectory()))
        )
        tables_dir.mkdir(parents=True, exist_ok=True)
        record = table_build_record(spec, threads) if out_dir is not None else None
        start = time.perf_counter()
        held: dict[str, str] | None = None
        restamped: dict[str, tuple[row_delta.Head, bytes]] = {}
        if reuse is not None and inputs is not None and record is not None:
            reuse.lines = table_reuse_lines(hashlib.sha256(spec_bytes).hexdigest(), configs, record.structure)
            reuse.configs = configs
            held, why = (
                (None, "--fresh-tables asks for it")
                if reuse.force
                else _reusable_tables(tables_dir, reuse.lines, configs)
            )
            if held is not None:
                try:
                    restamped = _restamped_heads(tables_dir, configs, inputs)
                except (OSError, ValueError) as error:
                    held, why = None, f"a head line does not re-stamp: {error}"
            if held is None:
                console.say(f"kernel_build_tables: running the crate: {why}")
        if out_dir is not None:
            retract_table_reuse(tables_dir)
        for path in stale_table_files(tables_dir):
            path.unlink(missing_ok=True)

        routes: dict[str, WindowsRoute] = {}
        try:
            if held is not None:
                kept = {config: TakenWindows(line, len(line)) for config, (_head, line) in restamped.items()}
                routes = {
                    config: WindowsRoute(config, tables_dir, SEGMENT_ROUTE, prior=head)
                    for config, (head, _line) in restamped.items()
                }
                digests, timings, tail = held, (), "reused=true"
            else:
                if keep_windows:
                    kernel_exec.raise_descriptor_limit()
                    routes = _plan_windows(tables_dir, configs)
                start = time.perf_counter()
                crate, kept = kernel_exec.stream_payloads(
                    configs,
                    lambda config, source: _take_windows(source, routes.get(config)),
                    lambda payloads: kernel_exec.build_table_files(
                        spec_bytes,
                        tables_dir,
                        list(configs),
                        inputs=inputs if inputs is not None else kernel_exec.UNSTAMPED_WINDOWS,
                        threads=threads,
                        symbols=len(conform.spec_alphabet(spec)),
                        timings=True,
                        scratch_beside_default=scratch_beside_default,
                        previous={config: route.prior_parts() for config, route in routes.items()},
                        payloads=payloads,
                    ),
                )
                for config in configs:
                    received, written = kept[config].received, crate.windows_bytes[config]
                    if received != written:
                        raise kernel_exec.KernelRunError(
                            f"{config}: the window payload's reader received {received} bytes where the crate wrote {written}"
                        )
                digests, timings, tail = crate.digests, crate.timings, _table_build_tail(record, crate.peaks)
        except BaseException:
            for route in routes.values():
                route.discard()
            raise
        finally:
            for route in routes.values():
                route.close()
        line = console.timing("kernel_build_tables", time.perf_counter() - start, tail)
        _build_phase_lines[:] = [*timings, line]

        def read_one(config: str) -> tuple[str, tuple]:
            head = kernel_exec.payload_head(
                kept[config].head, kernel_exec.windows_payload(tables_dir, config)
            )
            stamp, decision = table_module.read_windows(head, windows=False)
            if keep_windows and stamp != inputs:
                raise ValueError(
                    f"{config}'s head line is stamped {stamp!r} where the build is stamped {inputs!r}"
                )
            joins = table_module.read_join_tsv(tables_dir / f"joins-{config}.tsv")
            return config, (decision, joins)

        try:
            try:
                with ThreadPoolExecutor(max_workers=threads) as heads:
                    for finished in as_completed([heads.submit(read_one, config) for config in configs]):
                        config, tables = finished.result()
                        built[config] = tables
                        console.progress(len(built), len(configs), "configurations")
            except BaseException:
                if held is None:
                    for route in routes.values():
                        route.discard()
                raise
            if out_dir is not None:
                for config in configs:
                    packers.submit(
                        config,
                        (
                            functools.partial(
                                _restamp_config,
                                tables_dir,
                                config,
                                routes[config],
                                kept[config].head,
                                inputs,
                                digests[config],
                            )
                            if held is not None
                            else functools.partial(
                                _pack_config, tables_dir, config, routes.get(config), inputs, digests[config]
                            )
                        ),
                        len(configs),
                    )
        except BaseException:
            if not deferred:
                with suppress(Exception):
                    packers.close()
            raise
        if not deferred:
            packers.close()
    if reuse is not None:
        reuse.digests = {config: digests[config] for config in configs}
        reuse.reused = held is not None
    return {config: built[config] for config in configs}, {config: digests[config] for config in configs}


_TABLE_FILE = re.compile(
    r"(?:settlement|joins)-(?P<table>.+)\.tsv"
    r"|windows-(?P<head_file>.+)\.head\.json\.gz(?:\.tmp)?"
    r"|windows-(?P<rows>.+)\.tsv\.gz\.(?:head|\d+\.base|\d+\.\d+\.delta)"
    rf"(?:{re.escape(output_sink.STAGING_SUFFIX)})?"
)


def config_table_files(tables_dir: Path, config: str) -> tuple[Path, ...]:
    """Return the table files a settlement configuration has under `tables_dir`, named for `config`: its settlement and join tables, its windows head and head file, the head file's staging name, every part a readable head lists, every other part named for it (`row_delta.remove_unlisted` deletes the unlisted ones too) and the staging file a killed writer left of a part or the head (`row_delta.remove_staging` deletes those too)."""
    tables_dir = Path(tables_dir)
    output = table_module.windows_output(config)
    named = [
        tables_dir / f"settlement-{config}.tsv",
        tables_dir / f"joins-{config}.tsv",
        table_module.windows_head_path(tables_dir, config),
        table_module.windows_head_file(tables_dir, config),
        _head_file_staging(tables_dir, config),
    ]
    try:
        head = row_delta.read_head(tables_dir, output)
    except row_delta.HeadError:
        head = None
    listed = [tables_dir / part.name for part in head.parts] if head is not None else []
    stray = sorted(
        path
        for path in tables_dir.glob(f"{glob.escape(output)}.*")
        if _TABLE_FILE.fullmatch(path.name) and path not in named and path not in listed
    )
    return (*named, *listed, *stray)


def stale_table_files(tables_dir: Path) -> list[Path]:
    """Return the table files under `tables_dir` named for a configuration outside `conform.SETTLEMENT_CONFIGS`: an overlay configuration, which settles nothing, or one that has left the set since an earlier build wrote its tables, every file `config_table_files` names for it. `build_tables` deletes them, so neither a table nor any part of its windows output outlives the configuration that produced it or stands in for one that settles nothing."""
    tables_dir = Path(tables_dir)
    configs = set()
    for path in tables_dir.iterdir():
        match = _TABLE_FILE.fullmatch(path.name)
        if match is not None:
            configs.add(next(name for name in match.groups() if name is not None))
    return [
        path
        for config in sorted(configs - set(conform.SETTLEMENT_CONFIGS))
        for path in config_table_files(tables_dir, config)
        if path.exists()
    ]


def _pack_windows(source: PayloadSource, directory: Path, name: str, head: bytes) -> row_delta.Part:
    """Gzip a whole payload the kernel writes into a windows base, `name` under `directory` (`row_delta.write_part`), and return its `Part`: `head`, what a reader has already taken from `source`, then the column line, checked, and the rest of `source`, whose lines are the base's rows. The gzip timestamp is zeroed and the header names no file, so two builds of one table are byte-identical whatever the part's name, and so is a payload however its reads are cut. Level 1 is used because the payload is gigabytes of plain TSV per build, written once and read back a few times, and compression time is spent on every build that writes an `out_dir`. The level affects only time, since table identity is taken over the decompressed bytes. `engine/kernel-rs/src/artifacts.rs` also states that the decompressed bytes are the artifact's identity."""

    def fill(stream: row_delta.Sink) -> tuple[int, int]:
        stream.write(head)
        columns = source.readline()
        if columns != table_module.WINDOWS_COLUMN_LINE:
            raise ValueError(f"{name}: the payload's second line is not the window column line")
        stream.write(columns)
        return _copy_counting(source, stream)

    return row_delta.write_part(directory, name, fill, gzip_name="")


def crate_glyph_chain(
    spec: ResolvedSpec, tables_dir: Path, configs: Sequence[str], inputs: str
) -> glyph_chain_exec.Ran:
    """Run the glyph chain alone in the build crate (`ams-build glyph-chain`, through `glyph_chain_exec.run`) over `configs`' tables under `tables_dir`, whose windows heads carry the stamp `inputs`, as a `--gates-only` pass runs it for its defect gates: the glyph minting, the kern stage and the defect gates under the reviewed allow-list (`CONTACT_ALLOW_YAML`, read here, so an allow-list that does not read fails before the crate runs) with every kerned break at its kerned offset, with the namer dot's drawings (`glyph_chain_exec.namer_dot_glyphs`). It writes no file. A build and a `--kern-only` pass run the same chain inside the after-tables run (`_run_glyph_chain`). The allow-list is in no stamp and no fingerprint component, so blessing a signature re-runs the gates without a rebuild."""
    request = glyph_chain_exec.request_document(
        spec,
        tables_dir,
        configs,
        inputs,
        namer_dots=glyph_chain_exec.namer_dot_glyphs(),
        allow=defects.read_allow(CONTACT_ALLOW_YAML),
    )
    return glyph_chain_exec.run(spec, request)


@dataclass
class _TableGateState:
    """What the table-only branch leaves for `TableGates`: the exception each stage would have raised in a serial run. The summaries reach their readers as the JSON files each stage writes."""

    pack_red: BaseException | None = None
    chain_red: BaseException | None = None
    emitted_red: BaseException | None = None


class ShippedHandoff:
    """Hands the shipped order from the glyph chain, whose emission makes it, to the shipped-order walks on the table-only branch. `give` takes the order, or None when the chain stopped before its emission gave one, and only its first call counts; `take` waits for it and returns it, after which the handoff holds no reference to it, so the order is freed once the walks are done with it."""

    def __init__(self) -> None:
        self._given = threading.Event()
        self._lock = threading.Lock()
        self._order: ShippedOrder | None = None

    def give(self, order: ShippedOrder | None) -> None:
        with self._lock:
            if self._given.is_set():
                return
            self._order = order
            self._given.set()

    def take(self) -> ShippedOrder | None:
        self._given.wait()
        with self._lock:
            order, self._order = self._order, None
        return order


def _emitted_order_stage(out_dir: Path, packing: Packing, shipped: ShippedHandoff) -> None:
    """Walk the shipped order once the glyph chain hands it over, and nothing when the chain stopped before its emission gave one: the chain's own failure is then the build's, or the branch's first failure in its place."""
    order = shipped.take()
    if order is None:
        return
    console.phase("emitted_order")
    start = time.perf_counter()
    emitted = run_emitted_order(order, out_dir, ready=packing.wait)
    del order
    console.timing("emitted_order", time.perf_counter() - start)
    if not emitted["pass"]:
        raise SystemExit(
            f"the shipped settlement order answers a row differently from its table: {emitted['error']}"
        )


def _run_table_gates(
    spec: ResolvedSpec,
    tables: Mapping[str, tuple],
    out_dir: Path,
    inputs: str | None,
    packing: Packing,
    replay_threads: int | None,
    state: _TableGateState,
    shipped: ShippedHandoff,
) -> None:
    """Run the table-only branch on one background thread beside the glyph chain. The string replay runs first, at its own width (`replay_threads`, or the width `_replay_threads` derives from `kernel_exec.REPLAY_PEAK_BYTES`), and the witness stage runs after it, in one crate process this thread waits on (`run_rule_witnesses`), so a table the replay finds incomplete fails on that finding. The `[t] replay_strings` line names the walk's scope, `scope=full` when it walked every text and `scope=narrowed` when `replay_families` narrowed it to the texts of the changed runes (or to none, when nothing changed), before the process's peak (`rss_token`); the timings journal keeps it (`cycle_timings.REPLAY_TOKENS`).

    The witness stage is the crate's (`kernel_exec.witness_rules`): one `witness-rules` process reads every configuration's settlement table from `out_dir` and its certificates from a pipe, and checks the configurations on threads of its own, up to the cores (`_core_bound_threads`), each with its own engine. It writes nothing, and this thread writes `witness_summary.json` once it has answered. Its `[t] rule_witnesses[<config>]` lines are copied to this process's stderr, and the `[t] rule_witnesses` line this thread prints carries the rules it checked, how many fired and how many of those are guard rules, with the process's peak memory (`rss_token`).

    When `inputs` is given, the shipped-order walks run on a thread of their own beside that sequence, once the glyph chain hands them the shipped order (`shipped`), one walk per configuration up to the cores (`_core_bound_threads`, from the configuration count and the cores, not from the build's width), each waiting for its own configuration's pack (`Packing.wait`), which the chain has already waited for. The packing is closed here after the last walk. Nothing is raised from this thread: each stage's exception is stored in `state`, and `TableGates` raises the first one in serial order.
    """
    with ThreadPoolExecutor(max_workers=1, thread_name_prefix="emitted-order") as walks:
        emitted = (
            walks.submit(_emitted_order_stage, out_dir, packing, shipped) if inputs is not None else None
        )
        try:
            console.phase("replay_strings")
            start = time.perf_counter()
            replay = run_replay_strings(
                spec,
                out_dir,
                inputs,
                replay_threads=replay_threads,
                imports=imports_digest(tables),
            )
            walked = "every text" if replay["families"] is None else f"{len(replay['families'])} families"
            scope = "full" if replay["families"] is None else "narrowed"
            console.timing(
                "replay_strings",
                time.perf_counter() - start,
                f"scope={scope} {rss_token(process_peak_rss_bytes())}",
            )
            console.say(f"replay_strings: maximum length {replay['max_length']}, {walked}")
            if not replay["pass"]:
                raise SystemExit(f"the string replay found the tables incomplete: {replay['error']}")

            console.phase("rule_witnesses")
            start = time.perf_counter()
            witness_summary, witness_peak = run_rule_witnesses(spec, tables, out_dir)
            checked = witness_summary["configs"].values()
            console.timing(
                "rule_witnesses",
                time.perf_counter() - start,
                " ".join(
                    [
                        *(
                            f"{count}={sum(record[count] for record in checked)}"
                            for count in kernel_exec.WITNESS_COUNTS
                        ),
                        *([rss_token(witness_peak)] if witness_peak is not None else []),
                    ]
                ),
            )
            if not witness_summary["pass"]:
                raise conform.WitnessError(
                    f"{len(witness_summary['failures'])} rule(s) whose certificate does not fire them; see {out_dir / 'witness_summary.json'}"
                )
        except BaseException as error:
            state.chain_red = error
        if emitted is not None:
            try:
                emitted.result()
            except BaseException as error:
                state.emitted_red = error
    try:
        packing.close()
    except BaseException as error:
        state.pack_red = error


class TableGates:
    """The handle `run` returns for its table-only branch. `join` waits for the whole branch and raises the first failure in serial order (the packing, the replay, the witnesses, the shipped order). `first_red` returns that failure instead, for the paths where the glyph chain has also failed and the branch's failure is raised in its place. Call `close` in a `finally`, so no thread, pool or process outlives the run on an interrupt. It waits for the branch, which shuts the witness stage's pool down before it ends. A Ctrl-C reaches the witness stage's process as well, since that process stays in run_build's process group, so on an interrupt the wait ends as soon as that process does."""

    def __init__(
        self, packing: Packing, state: _TableGateState, pool: ThreadPoolExecutor, future: Future[None]
    ) -> None:
        self._packing = packing
        self._state = state
        self._pool = pool
        self._future = future

    def first_red(self) -> BaseException | None:
        try:
            self._future.result()
        except BaseException as error:
            return error
        state = self._state
        return next(
            (red for red in (state.pack_red, state.chain_red, state.emitted_red) if red is not None), None
        )

    def join(self) -> None:
        red = self.first_red()
        if red is not None:
            raise red

    def close(self) -> None:
        with suppress(Exception):
            self._future.result()
        self._pool.shutdown(wait=True)
        with suppress(Exception):
            self._packing.close()


def run_ligature_outgoing(spec: ResolvedSpec) -> None:
    """Verify authored outgoing mappings over the loaded spec in the crate's `ligature-outgoing` (`ligature_outgoing_check.validate_ligature_outgoing`), and log the number of mappings and settled windows on the `[t] ligature_outgoing` line, so the build log shows how large a domain the check covered, followed by the crate process's resident peak (`rss_token`) where it was read. Each ligature stance's `outgoing:` declaration is read as its rune file writes it, through the loader's own YAML reader (`spec_load.read_yaml`), since the spec carries the inheritance's result and not the declaration."""
    from engine.pipeline.ligature_outgoing_check import validate_ligature_outgoing

    console.phase("ligature_outgoing")
    start = time.perf_counter()
    paths = sorted(spec_load.DEFAULT_RUNES_DIR.glob("*.yaml"))
    values = spec_load.yaml_values([path.read_text() for path in paths])
    rune_raws = {path.stem: value for path, value in zip(paths, values)}
    summary = validate_ligature_outgoing(spec, rune_raws)
    console.timing("ligature_outgoing", time.perf_counter() - start, summary.tokens())


def run(
    out_dir: Path = OUT_DIR,
    spec: ResolvedSpec | None = None,
    *,
    inputs: str,
    kernel_threads: int | None = None,
    replay_threads: int | None = None,
    scratch_beside_default: int | None = None,
    reuse: TableReuse | None = None,
) -> tuple[dict, TableGates]:
    """Build the tables, then run two branches over them. The table-only branch (`_run_table_gates`, on one background thread) runs the string replay, the witness stage and the shipped-order walks. The glyph chain (`_run_glyph_chain`: the build crate's one process for the minting, the kern stage, the defect gates, the emission, the compile, read-back and the kern inventory) runs on the calling thread, once each configuration's windows head is committed (`Packing.wait`), since the crate reads the tables from them, hands the walks the shipped order its emission made (`ShippedHandoff`, which is given None once the chain has raised without handing one over, so the walks do not run), and writes `pipeline_summary.json`. Once it has returned, `run` records its process's peak (`_record_after_tables`) and returns its summary with the branch's `TableGates` handle without joining the branch. The caller joins it: `full_run` calls `join` after the Manual-pin gate so the gate covers both branches, and calls `close` in a `finally`. When the glyph chain raises, the branch's first failure is raised in its place if there is one, so a failed replay is reported as incomplete tables and not as whatever the glyph chain made of them.

    `inputs` is `tables_inputs` over the sources `spec` was loaded from, computed before the load so it can only name content the tables are at least as new as. It keeps the window enumeration under `out_dir` for the conformance sweep, the shipped-order walk and the glyph chain, which reads the tables through the windows heads it stamps. `kernel_threads` applies only to the table build, whose per-configuration memory cost that width was derived from, and so does `scratch_beside_default` (`build_tables`). `reuse` reaches the table build too, which reuses the tables on disk instead of running the crate when the table-reuse record allows it, and leaves in it what `full_run` records once the run goes green (`TableReuse`). `replay_threads` applies only to the string replay, whose memory cost is `kernel_exec.REPLAY_PEAK_BYTES` and which derives its own width (`_replay_threads`) when none is given. The packing and the shipped-order walks run one task per configuration up to the cores (`_core_bound_threads`) regardless of either width.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    commit = head_commit()
    console.phase("spec_load")
    start = time.perf_counter()
    if spec is None:
        spec = load_default_spec()
    console.timing("spec_load", time.perf_counter() - start)

    console.phase("build_tables_total")
    start = time.perf_counter()
    packing = Packing(_core_bound_threads(len(conform.SETTLEMENT_CONFIGS)))
    try:
        tables, _digests = build_tables(
            spec,
            out_dir,
            inputs=inputs,
            kernel_threads=kernel_threads,
            packing=packing,
            scratch_beside_default=scratch_beside_default,
            reuse=reuse,
        )
    except BaseException:
        with suppress(Exception):
            packing.close()
        raise
    console.timing("build_tables_total", time.perf_counter() - start, rss_token(process_peak_rss_bytes()))

    state = _TableGateState()
    shipped = ShippedHandoff()
    pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="table-gates")
    gates = TableGates(
        packing,
        state,
        pool,
        pool.submit(
            _run_table_gates,
            spec,
            tables,
            out_dir,
            inputs,
            packing,
            replay_threads,
            state,
            shipped,
        ),
    )
    try:
        answer = _run_glyph_chain(
            spec, tables, out_dir, commit, inputs, inventory=True, ready=packing.wait, ship=shipped.give
        )
    except BaseException as error:
        shipped.give(None)
        red = gates.first_red() if isinstance(error, (Exception, SystemExit)) else None
        gates.close()
        if red is not None:
            raise red
        raise
    _record_after_tables(answer.peaks)
    return answer.summary, gates


def _record_after_tables(peaks: ReapedPeaks) -> None:
    """Record a build's after-tables process as one observation of the `after-tables` pool (`cycle_timings.record_pool`): its resident peak, which the string replay's headroom is argued to hold (`kernel_exec.REPLAY_PEAK_BYTES`), or nothing where it could not be read."""
    if peaks.resident is not None:
        record_pool(
            AFTER_TABLES_POOL_UNIT,
            width=1,
            worker_peaks={"process": peaks.resident},
            controller_peak_bytes=peak_rss_self_bytes(),
        )


def _run_glyph_chain(
    spec: ResolvedSpec,
    configs: Iterable[str],
    out_dir: Path,
    commit: str | None,
    inputs: str,
    *,
    tables_dir: Path | None = None,
    inventory: bool = False,
    ready: Callable[[str], None] | None = None,
    ship: Callable[[ShippedOrder | None], None] | None = None,
) -> after_tables_exec.Answer:
    """Run everything a build does once its tables are written, over those of `configs` under `tables_dir` (`out_dir` when None), whose windows heads carry the stamp `inputs`, writing what it makes under `out_dir`: one process of the build crate (`ams-build after-tables`, through `after_tables_exec.run`; engine/build-rs/src/after_tables.rs specifies each phase, the order of the writes and which of them each refusal comes before), started once `ready` has returned for each configuration, so a build waits for each configuration's windows head to be committed (`Packing.wait`). It is handed the namer dot's drawings (`glyph_chain_exec.namer_dot_glyphs`) and the reviewed contact allow-list (`CONTACT_ALLOW_YAML`, read here, so an allow-list that does not read fails before the crate runs). Its phases are the glyph chain with its emission and its compile of Regular and Bold; read-back of the two fonts against the emission's plan and the build's intent, which gives `readback_summary.json`, `kern-classes.json` and the glyph-facts sidecar; and, with `inventory`, the kern inventory, kept or built (engine/pipeline/kern_inventory.py). `ship` is called with the shipped order once the compile has ended, while read-back goes on, for the shipped-order walks, or with None by a run that hands none over (`after_tables_exec`).

    The process's `[phase]`, `[t]` and `[warn]` lines are printed as it writes them, and its `[t] readback` line is kept for run_build's check line (`_build_phase_lines`): it carries `commit`, the commit `run` took before the build read its inputs, and the settlement lookup's figures, and comes before a failed read-back raises, so a build that falls through the headroom floor still records its figures. It reads the spec and the tables and writes nothing the table-only branch reads; `kern_only_run` runs it alone over the tables on disk into a directory of its own, with no `ship`. Raises the exception of each class the crate refuses with (`after_tables_exec.REFUSED`), and `after_tables_exec.AfterTablesRunError` for a run that gives no answer.
    """
    configs = list(configs)
    allow = defects.read_allow(CONTACT_ALLOW_YAML)
    if ready is not None:
        for config in configs:
            ready(config)

    def say(line: str) -> None:
        console.say(line)
        if line.startswith(f"{console.TIMING}readback "):
            _build_phase_lines.append(line)

    return after_tables_exec.run(
        spec,
        out_dir if tables_dir is None else tables_dir,
        configs,
        inputs,
        out_dir,
        namer_dots=glyph_chain_exec.namer_dot_glyphs(),
        allow=allow,
        commit=commit,
        inventory=inventory,
        ship=ship,
        say=say,
    )


# The conformance sweep's maximum length (`conform.SWEEP_MAX_LENGTH`), not one more. The walk's cost is its count of distinct raw windows, and every first-position window of a length-N text is distinct: the alphabet size to the Nth per configuration, each a full settlement, since the engine's trace memo is keyed on the raw slots. So each extra letter of depth multiplies the walk by the alphabet size. Over the whole alphabet, a full replay at maximum length 5 costs every configuration minutes even under the deep replay's memo ceiling (`make cycle-timings ARGS='--by-step'` reports it under `replay-deep`), and even narrowed to one family it would cost more than the conformance sweep run it lets the cycle skip. Checking past this depth is the job of the periodic deep sweep (`make conform-deep`), which settles every text it shapes.
REPLAY_MAX_LENGTH = conform.SWEEP_MAX_LENGTH
REPLAY_FORMAT = "ams-replay/1"
REPLAY_SUMMARY = "replay_summary.json"
# The pool unit a replay that walked any text records its walks' peaks under: its one crate process's peak over the walks it ran at once (`_record_replay_walk`). The replay-walk row of `make job-costs` holds them against `kernel_exec.REPLAY_PEAK_BYTES`.
REPLAY_POOL_UNIT = "replay-walk"
# The pool unit a bare run records its own process's peak footprint under (`full_run`), which the build-parent row of `make job-costs` reports without a constant.
PARENT_POOL_UNIT = "build-parent"
# The pool unit a bare run records its `ams-build run` process's peak footprint under (`_record_pools`), which the build-driver row of `make job-costs` reports without a constant.
DRIVER_POOL_UNIT = "build-driver"
# The pool unit a bare run records its after-tables process's resident peak under (`_record_after_tables`), which the after-tables row of `make job-costs` reports without a constant.
AFTER_TABLES_POOL_UNIT = "after-tables"
RUNE_LABEL_PREFIX = "glyph_data/runes/"


def locality_lines(spec: ResolvedSpec, root: Path = REPO_ROOT) -> list[str]:
    """Return the whole-store half of the window-locality key as lines: the non-rune data the tables' stamp covers (the script registry, the schemas, the punctuation), the build side of the pipeline code and the crate, the engine's semantics tokens, the cross-rune structure `spec_load.spec_structure_digest` covers (the alphabet and its ligature sequences, the predicate classes' membership, the resolved rune-local groups), and the capability features. While these are unchanged, a window's result depends only on the runes it names. The string replay's stamp is built from these lines. The memo stamp hashes its own key: the crate and the import closure of its driver and of the dump's writer outside engine/test_review_code_closure.py's `WIDTH_AND_TELEMETRY_MODULES`, beside what reaches the crate through the dump and the mode set (`memo_structure_stamp`)."""
    from engine.pipeline import spec_load

    lines = [line for line in fingerprint.data_lines(root) if not line.startswith(RUNE_LABEL_PREFIX)]
    lines += fingerprint.path_lines(root, fingerprint.table_code_paths(root))
    lines.append("semantics\t" + "+".join(kernel_exec.enumeration_tokens()))
    lines.append(f"structure\t{spec_load.spec_structure_digest(spec)}")
    lines.append("capabilities\t" + ",".join(spec_load.capability_features(spec)))
    return lines


def replay_structure_stamp(spec: ResolvedSpec, root: Path = REPO_ROOT) -> str:
    """Return the hash of everything the string replay's result depends on apart from the rune files: `locality_lines` and the maximum length. While it matches the last passing record's, a build walks only the texts naming a rune whose digest changed, closed under `spec_load.rune_closure`. When it differs, the build walks every text."""
    lines = [*locality_lines(spec, root), f"max_length\t{REPLAY_MAX_LENGTH}"]
    return hashlib.sha256("\n".join(lines).encode()).hexdigest()


def imports_digest(tables: Mapping[str, tuple]) -> str:
    """Return the hash of every configuration's imported windows (`table.DecisionTable.imports`), the windows the crate's fold took from other configurations (`engine/kernel-rs/src/crossconfig.rs`). They tie one configuration's rules to another's rows, so a rune edit can reshape a configuration's rules for windows whose texts name no edited rune, and `replay_families` walks every text when this hash moves."""
    payload = {
        config: [
            list(row)
            for row in getattr(entry[0] if isinstance(entry, (tuple, list)) else entry, "imports", ())
        ]
        for config, entry in sorted(tables.items())
    }
    return hashlib.sha256(json.dumps(payload, separators=(",", ":")).encode()).hexdigest()


def replay_families(
    spec: ResolvedSpec,
    previous: Mapping | None,
    structure: str,
    runes: Mapping[str, str],
    imports: str | None = None,
) -> list[str] | None:
    """Return which runes' texts this build's replay must walk, given the last passing replay record, this build's structure stamp, its per-rune digests and its `imports_digest`: None for every text, an empty list when nothing changed, and otherwise the runes whose digest changed plus every rune whose records read one of them (`spec_load.rune_closure`), sorted. Every text is walked when the record is missing, is not a passing record of this format, was walked under another structure stamp or another set of imported windows, or names a rune this spec no longer models. A narrowed walk is valid only by induction: it needs a passing full replay as its base and an unchanged structure stamp and imported windows at every step since. The imported windows are a cross-configuration exception to the window locality rule: a configuration's rules for a pair of letters can change because another configuration's rows did, whatever the texts reaching the pair name."""
    from engine.pipeline import spec_load

    if (
        previous is None
        or previous.get("format") != REPLAY_FORMAT
        or not previous.get("pass")
        or previous.get("structure") != structure
        or previous.get("imports") != imports
    ):
        return None
    recorded = previous.get("runes")
    if not isinstance(recorded, dict) or recorded.keys() - runes.keys():
        return None
    moved = {name for name, digest in runes.items() if recorded.get(name) != digest}
    if not moved:
        return []
    closure = spec_load.rune_closure(spec)
    edited = {name for name, reads in closure.items() if reads & moved} | (moved & spec.runes.keys())
    return sorted(edited)


def read_replay_record(out_dir: Path) -> dict | None:
    """The last replay's record under `out_dir`, or None when there is none or it will not parse."""
    try:
        record = json.loads((out_dir / REPLAY_SUMMARY).read_text())
    except OSError, ValueError:
        return None
    return record if isinstance(record, dict) else None


def run_replay_strings(
    spec: ResolvedSpec,
    out_dir: Path,
    inputs: str | None,
    replay_threads: int | None = None,
    configs: Sequence[str] = conform.SETTLEMENT_CONFIGS,
    imports: str | None = None,
) -> dict:
    """Run the enumeration-completeness check every build runs right after its tables are written: the crate's `replay-strings` subcommand (`engine/kernel-rs/src/replay.rs`) over the named configurations' settlement TSVs under `out_dir`, walking every text up to `REPLAY_MAX_LENGTH` and checking each window's first-match rule outcome against the engine's own settlement. `configs` is the whole settlement set unless an unstamped caller narrowed its tables the same way. A narrowed walk with `inputs` raises `ValueError` before it starts, because the record it would write is read back as a passing full-replay base for configurations it never walked.

    On a rune edit only some of the texts are walked. `replay_families` reads the last passing record beside the tables, and while `replay_structure_stamp` and the tables' imported windows (`imports`, the build's `imports_digest`) match, only the texts naming a changed rune, or a rune whose records read one, are walked. A build with no passing record or a changed structure walks everything, and a build where nothing changed walks nothing and carries the record forward. A caller with no stamp (its own spec, whose rune files are not the repository's) walks every text and writes no record.

    Every configuration the walk covers is a thread of one crate process (`kernel_exec.replay_strings`), at the replay's width.

    The record written beside the tables is what the next build's walk is narrowed against, so it carries the structure stamp and every rune digest as well as the counts. It is written whether the walk passed or failed: a disagreement is recorded with the crate's message, and `_run_table_gates` raises it as `SystemExit`. The width is `_replay_threads`: `replay_threads` when given, else the machine's memory divided by `kernel_exec.REPLAY_PEAK_BYTES` (what one configuration's walk holds), capped at the configuration count and the cores, so every text replays in one round on both fleet machines. `_record_replay_walk` records the process's peak, a walk's share of it, as one reading of the `replay-walk` record. A narrowed replay records its one process's peak over the walks it ran at once (`_record_replay_walk`).
    """
    configs = tuple(configs)
    if inputs is not None and set(configs) != set(conform.SETTLEMENT_CONFIGS):
        raise ValueError(
            f"a narrowed replay ({', '.join(configs)}) cannot record: the record beside the tables is read back as a green full-replay base for every settlement configuration"
        )
    threads = _replay_threads(replay_threads)
    recordable = inputs is not None
    structure = replay_structure_stamp(spec) if recordable else None
    runes = fingerprint.rune_digests(REPO_ROOT) if recordable else {}
    families = (
        replay_families(spec, read_replay_record(out_dir), structure, runes, imports)
        if recordable and structure is not None
        else None
    )
    summary: dict = {
        "format": REPLAY_FORMAT,
        "max_length": REPLAY_MAX_LENGTH,
        "families": families,
        "walked": families is None or bool(families),
        "configs": {},
        "structure": structure,
        "runes": runes,
        "imports": imports,
        "pass": True,
        "error": None,
    }
    if families is None or families:
        try:
            summary["configs"] = kernel_exec.replay_strings(
                spec,
                out_dir,
                configs,
                max_length=REPLAY_MAX_LENGTH,
                families=families,
                threads=threads,
                timings=True,
                on_peak=functools.partial(_record_replay_walk, walks=min(threads, len(configs))),
            )
        except kernel_exec.ReplayDisagreement as error:
            summary["pass"] = False
            summary["error"] = str(error)
    if recordable:
        (out_dir / REPLAY_SUMMARY).write_text(json.dumps(summary, indent=2) + "\n")
    return summary


def _record_replay_walk(peak: int, *, walks: int) -> None:
    """Record a replay's walks as one observation of the `replay-walk` pool (`cycle_timings.record_pool`): the crate process's own peak RSS (`kernel_exec.replay_strings`'s `on_peak`) divided by the walks it ran at once. The walks are threads of that one process, so no figure per walk exists."""
    record_pool(
        REPLAY_POOL_UNIT,
        width=walks,
        worker_peaks={"per walk": peak // walks},
        controller_peak_bytes=peak_rss_self_bytes(),
    )


def run_rule_witnesses(
    spec: ResolvedSpec, tables: Mapping[str, tuple | DecisionTable], out_dir: Path
) -> tuple[dict, int | None]:
    """Run the witness stage: check that each rule of every configuration's table fires on its own certificate, with the crate's `witness-rules` subcommand (`kernel_exec.witness_rules`, `engine/kernel-rs/src/witness.rs`), which settles each certificate with its own engine and first-matches the rules the build wrote at `out_dir`. This is the reachability half of the checks that fail the build on a rule that can never fire: the crate's fold fails on a rule no replayed row first-matches, and this fails on a rule whose replayed row no string reaches, which is what a wrong slot restriction in the worklist would produce. It runs here, on the tables the build just folded, because the certificates describe those tables; `--gates-only` reuses tables this stage already passed.

    `tables` maps each configuration to its decision table, alone or with its join table, and the stage reads each table's certificates and nothing else of it. One crate process checks every configuration, as many at once as `_core_bound_threads` allows, and its `[t] rule_witnesses[<config>]` lines go to this process's stderr. The summary is written to `witness_summary.json` (`_witness_summary`) and returned beside the crate process's resident peak; a failure is raised at the join, ahead of any glyph-chain failure.
    """
    certificates = {
        config: (entry[0] if isinstance(entry, (tuple, list)) else entry).certificates
        for config, entry in tables.items()
    }
    answers, peaks = kernel_exec.witness_rules(
        spec, out_dir, certificates, threads=_core_bound_threads(len(certificates)), timings=True
    )
    return _witness_summary(out_dir, answers), peaks.resident


def _witness_summary(out_dir: Path, records: Mapping[str, dict]) -> dict:
    """Assemble the witness stage's summary from each configuration's record (`kernel_exec.witness_rules`), in `tables` order, with every configuration's failures in that order and the first 50 of them listed, write it to `witness_summary.json` unless the file already holds its bytes (`output_sink.write_output`), and return it."""
    failures = [failure for record in records.values() for failure in record["failures"]]
    summary = {"pass": not failures, "configs": dict(records), "failures": failures[:50]}
    output_sink.write_output(
        out_dir / "witness_summary.json", json.dumps(summary, indent=2) + "\n", keep_if_equal=True
    )
    return summary


EMITTED_ORDER_SUMMARY = "emitted_order_summary.json"


def run_emitted_order(
    shipped: ShippedOrder,
    out_dir: Path,
    ready: Callable[[str], None] | None = None,
) -> dict:
    """Run the shipped-order stage: replay the settlement order the build ships (every configuration's table folded into one lookup and sorted as `emit_gsub._ordered_settle_rules` sorts it), first match wins, against every row of every configuration's window enumeration. The crate's `replay-emitted` subcommand (`engine/kernel-rs/src/shipped_order.rs`) does this, one process per configuration over the window rows the build just committed under `out_dir`, the base and segments its windows head lists merged by key (`kernel_exec.replay_emitted`), whose count each walk's `[t] emitted_order[<config>]` line gives as `parts=`. The order and the contexts are `shipped`, as the build crate's emission wrote them (`ShippedOrder`), its configurations the ones it holds a context for; the order's rules are counted for the summary's `rules`, and each walk's crate reads the order and its configuration's context from pipes it inherits (`kernel_exec.replay_emitted`), so neither reaches the disk, and every walk's order is written from the one copy. The count goes to the crate beside the order, so a walk whose order ends short fails instead of walking a shorter one. Each row, renamed into the stream its configuration's marker lookups produce, must be matched by the first emitted rule of its input that admits it, with the row's own outcome. A `#NA` after a letter stands for every label in that slot and every later one (`fold::open_slot`, the reading the cross-configuration exchange uses), so for such a row the first match must give the row's outcome on every continuation the configuration's stream can carry, the row's own configuration's rules included. Where an emitted lookahead class admits only part of the row's deep class, which a rule folded from another configuration's fiber partition can do while still giving every member the row's outcome, each member is checked separately. A row matched with a different outcome fails the build, naming the configuration, the row, the continuation of its open slot, the emitted rule that fired and the table's own rule.

    This is the only check of the shipped order that reads the tables. The fold's partition check, the string replay and the witness stage each walk a configuration's rules in that configuration's own order, and read-back compares the font with the plan, not the plan with the tables. Without this stage the shipped order would be checked only by the HarfBuzz conformance sweep, which is keyed on code and behavior classes and skips a rune edit that adds no new rule shape. So this runs on every build, on the tables the build just folded, and a rune edit that reorders the fold without adding a rule shape fails here instead of at the next code change. It costs O(rows) per configuration and settles nothing. Every configuration walks at once up to the cores (`_core_bound_threads`), each in one small single-threaded process that holds the rules and labels and no memo or engine. Its other scratch, the per-row candidate lists and the continuation search's, is reused from row to row and bounded by the largest input's emitted rules and the labels their slots name, so the memory-derived width of the table build and the string replay does not apply to this pool. `ready`, when given, is called with the configuration's name on the walker thread before its head is read; the build passes `Packing.wait`, which has returned for every configuration by the time the order is handed over, since the glyph chain's crate reads every head before its emission makes the order. The walks raise the descriptor limit first (`kernel_exec.raise_descriptor_limit`), since six walks at a base and twenty segments each hold a part handle and a pipe a part beside their order and context pipes.
    """
    configs = [config for config in conform.SETTLEMENT_CONFIGS if config in shipped.contexts]
    threads = _core_bound_threads(len(configs))
    kernel_exec.raise_descriptor_limit()
    summary: dict = {"pass": True, "configs": {}, "error": None}
    # The order's first two lines, its header comment and its column names, are not rules.
    rules = shipped.order.count(b"\n") - 2
    summary["rules"] = rules

    def walk_one(config: str) -> tuple[str, dict[str, int]]:
        started = time.perf_counter()
        context = shipped.contexts[config]
        if ready is not None:
            ready(config)
        head = table_module.windows_head_path(out_dir, config)
        try:
            parts = len(table_module.windows_head(out_dir, config).parts)
        except (OSError, ValueError) as error:
            raise kernel_exec.KernelRunError(f"{head}: {error}") from None
        answer = kernel_exec.replay_emitted(
            head,
            config=config,
            table=out_dir / f"settlement-{config}.tsv",
            order=shipped.order,
            order_rules=rules,
            context=context,
            timings=True,
        )
        console.timing(
            f"emitted_order[{config}]",
            time.perf_counter() - started,
            " ".join([*(f"{key}={answer[key]}" for key in kernel_exec.EMITTED_COUNTS), f"parts={parts}"]),
        )
        return config, answer

    with ThreadPoolExecutor(max_workers=threads, thread_name_prefix="emitted-walk") as walkers:
        futures = [walkers.submit(walk_one, config) for config in configs]
        for finished in as_completed(futures):
            try:
                config, answer = finished.result()
            except kernel_exec.EmittedOrderDisagreement as error:
                summary["pass"] = False
                summary["error"] = str(error)
                for other in futures:
                    other.cancel()
                break
            summary["configs"][config] = answer
    summary["configs"] = {
        config: summary["configs"][config] for config in configs if config in summary["configs"]
    }
    output_sink.write_output(
        out_dir / EMITTED_ORDER_SUMMARY, json.dumps(summary, indent=2) + "\n", keep_if_equal=True
    )
    return summary


def serialized_tables(out_dir: Path, inputs: str) -> dict[str, DecisionTable] | None:
    """Return every settlement configuration's decision table as the build left it under `out_dir`, without the window rows, read from its head file through its windows head (`table.read_windows_head`), or None if any head or head file is missing, unreadable, not what the head records, or was written from sources other than the ones `inputs` names. A partial set is never returned, since it would sweep some configurations against tables the runes on disk no longer produce."""
    tables: dict[str, DecisionTable] = {}
    for config in conform.SETTLEMENT_CONFIGS:
        try:
            stamp, decision = table_module.read_windows_head(out_dir, config)
        except OSError, ValueError:
            return None
        if stamp != inputs:
            return None
        tables[config] = decision
    return tables


def tables_inputs() -> str:
    """Return the stamp serialized windows carry: `fingerprint.tables_value` plus one token for each semantics mode that is on by default (`kernel_exec.enumeration_tokens`: the simulated prospect, the shifted follower prefer slots, the class-grain deep slots), then, while the alphabet switch is set, `alphabet=` and its token (`spec_load.alphabet_token`). These environment settings change settlement semantics, enumeration grain or the alphabet without changing any hashed source, so without the tokens an enumeration made with a flag on, or over a small alphabet, would look current to a process with it off, or over the whole alphabet, and the reverse, and the sweep would replay tables the in-process kernel no longer produces.

    The stamp covers what the fixpoint reads. The contact allow-list, which is in no fingerprint component, is the defect gate's input, read against tables that are already built, so editing it leaves every enumeration on disk as current as it was, and `--gates-only` can re-check over the tables and font on disk. The same holds for the gate-side code (`fingerprint.gate_side_paths`): the stamp's code half is `fingerprint.table_code_paths`, the pipeline code without it, and engine/test_build_code_closure.py checks that the build never reaches it. These edits are still checked: every one of those labels is in the artifact cycle's run_build key (`artifact_cycle.run_build_skip_lines`), so the green record no longer matches and the gates they feed, the defect gate included, re-run over the artifacts on disk.
    """
    inputs = fingerprint.tables_value(REPO_ROOT)
    for token in kernel_exec.enumeration_tokens():
        inputs = f"{inputs}+{token}"
    alphabet = spec_load.alphabet_token()
    if alphabet is not None:
        inputs = f"{inputs}+{spec_load.ALPHABET_LABEL}={alphabet}"
    return inputs


def _printed_summary(summary: Mapping) -> dict:
    """The `pipeline_summary.json` a run prints: the file's fields but `unmatched_allows`, which lists every allow-list signature no finding matched and which `notes` counts."""
    return {key: value for key, value in summary.items() if key != "unmatched_allows"}


@dataclass(frozen=True)
class _TakenBack:
    """What a full build took back before it started its run (`_take_back`): whether it put the mark on the green record, and the Stage A record's bytes, or None where there was none."""

    marked: bool
    stage_a: bytes | None


def _take_back(out_dir: Path) -> _TakenBack:
    """Take back what vouches for the files under `out_dir` before a run that may replace them: mark the green record as one whose files are being replaced (`green_record.mark_artifacts_replaced`), and delete the Stage A record (`run_build_gates._retract_stage_a`). It comes before the run starts, because the run may end with no answer, killed outright, over files it had begun to replace. Return what `_put_back` needs."""
    from engine.pipeline import run_build_gates
    from engine.tools import cycle_paths
    from engine.tools.green_record import REPLACED_KEY, mark_artifacts_replaced, read_green_record

    record = read_green_record(cycle_paths.BUILD_GREEN)
    try:
        stage_a = (Path(out_dir) / fingerprint.STAGE_A_FILENAME).read_bytes()
    except FileNotFoundError:
        stage_a = None
    mark_artifacts_replaced(cycle_paths.BUILD_GREEN)
    run_build_gates._retract_stage_a(out_dir)
    return _TakenBack(record is not None and REPLACED_KEY not in record, stage_a)


def _put_back(out_dir: Path, taken: _TakenBack) -> None:
    """Put back what `_take_back` took, for a run that answered that it changed nothing under `out_dir`: the mark off the green record, unless an earlier run had put it there, and the Stage A record as it was, which is then no other run's to the red this run settles (`run_build_gates._withdraw_overwritten_green`)."""
    from engine.pipeline import run_build_gates
    from engine.tools import cycle_paths
    from engine.tools.green_record import restore_artifacts

    if taken.stage_a is not None:
        output_sink.replace_output(Path(out_dir) / fingerprint.STAGE_A_FILENAME, taken.stage_a.decode())
    if taken.marked:
        restore_artifacts(cycle_paths.BUILD_GREEN)
    run_build_gates._writing_under = None


def _record_pools(answer: run_build_exec.Answer) -> None:
    """Record what the processes of a run held, one observation a pool (`cycle_timings.record_pool`): under `REPLAY_POOL_UNIT`, for a replay that walked any text, its kernel's resident peak divided by the walks it ran at once, since they are threads of that one process and no figure per walk exists; and under `DRIVER_POOL_UNIT`, for a run that passed, the peak footprint of the build's own process, or its resident peak where the footprint does not read."""
    replay, driver = answer.peaks.get("replay"), answer.peaks.get("driver")
    if replay and replay["resident"] is not None:
        record_pool(
            REPLAY_POOL_UNIT,
            width=replay["walks"],
            worker_peaks={"per walk": replay["resident"] // replay["walks"]},
            controller_peak_bytes=peak_rss_self_bytes(),
        )
    if answer.red is not None or not driver:
        return
    footprint = driver["footprint"]
    peak = driver["resident"] if footprint is None else footprint
    if peak is not None:
        record_pool(
            DRIVER_POOL_UNIT,
            width=1,
            worker_peaks={"driver": peak},
            controller_peak_bytes=peak_rss_self_bytes(),
            worker_reading="resident" if footprint is None else "footprint",
        )


def _settle_table_reuse(out_dir: Path, spec: ResolvedSpec, lines: Mapping[str, str], pending: object) -> None:
    """Have the build crate write the table-reuse record of the run that answered `pending`, once every gate has passed (`table_build_exec.settle`), under the key as it is now but for the dump's line, which is the run's own `lines`. A run with nothing to settle, and one whose code moved while it ran, leaves no record. A settle that fails leaves none either, with a warning, and never turns the green run red: a missing record costs one run of the kernel."""
    if pending is None:
        return
    current = table_reuse_lines(lines["spec"], conform.SETTLEMENT_CONFIGS, memo_structure_stamp(spec))
    try:
        table_build_exec.settle(out_dir, current, pending)
    except build_exec.RunError as error:
        console.warn(f"run_build: green, but the table-reuse record was not written: {error}")


def full_run(
    *,
    started: float,
    kernel_threads: int | None = None,
    replay_threads: int | None = None,
    scratch_beside_default: int | None = None,
    fresh_tables: bool = False,
) -> None:
    """Run a bare `python -m engine.pipeline.run_build` once `run_build_gates.main` has parsed its command line. The build itself is one process of the build crate (`ams-build run`, through `run_build_exec.run`); what surrounds it is here, in this order:

    1. The run_build key and the Stage A values, both taken before the run reads any of what they cover, so an edit saved while it reads moves the key by the time the green is settled.
    2. The spec, both binaries (`table_build_exec.ensure_built`, so a compile after an edit to a crate runs beside no process of the build and fails before anything is touched), and the request, whose table-reuse key and record are taken here. `fresh_tables` (`--fresh-tables`) asks for the kernel whatever the table-reuse record says.
    3. The mark on the green record and the deletion of the Stage A record (`_take_back`), before the binary starts, in a cycle's child too. A run may be killed outright once it has begun to replace files, and then nothing else says so.
    4. The run. One that answers that it changed nothing, a red of the outgoing check, has both put back (`_put_back`). One that gives no answer, an exit other than 0, leaves both as they are, and its `RunBuildError` propagates with its traceback for `run_build_gates.main` to record, as does a stage that failed without finding anything. Any other red is recorded with its message and exits with it.
    5. Over a run that passed, the gates that stay here: the defect gate over its summary, the Manual-pin gate and the kern inventory's position check (`run_build_gates.kern_inventory_check_failure`), then the build gate (`artifact_cycle.evaluate_run_build_gate`).
    6. Once they pass, the Stage A record (`run_build_gates._settle_stage_a`), the table-reuse record (`_settle_table_reuse`), the green record and the check line, timed from `started`.

    A red of the gates here, over inputs that differ from an unmarked green's only on the gate side, takes the mark back: every stage of the run passed and the build is deterministic, so the files on disk are that green's again. A red of the run's own never does, since a run that does not pass has removed summaries, and perhaps `kern-classes.json`, that the green's build left. A run that goes red anywhere writes no table-reuse record, so the run after it, a fix's or a revert's, runs the kernel. The gates it calls are in engine/pipeline/run_build_gates.py, outside the tables' stamp, but this function stays here, inside it: `--gates-only` never runs it, so a build-side check added here must restamp the tables rather than earn a green without running.
    """
    from engine.pipeline import run_build_gates
    from engine.tools.artifact_cycle import (
        _defect_gate_failure,
        evaluate_run_build_gate,
        gates_only_rerun,
        read_green_record,
        run_build_skip_files,
        run_build_skip_fingerprint,
    )
    from engine.tools.cycle_paths import BUILD_GREEN
    from engine.tools.green_record import restore_artifacts

    def run_build_key() -> str:
        return run_build_skip_fingerprint(REPO_ROOT)

    before = run_build_key()
    rebuilds_green = (
        gates_only_rerun(read_green_record(BUILD_GREEN), run_build_skip_files(REPO_ROOT)) is not None
    )

    def stop_red(failure: str, see: str = "") -> NoReturn:
        run_build_gates._settle_build_red(before, run_build_key)
        run_build_gates._record_cli_check(run_build_gates._failed_check("build", failure), started)
        raise SystemExit(f"{failure}{see}")

    def stop_gate_red(failure: str, see: str = "") -> NoReturn:
        if rebuilds_green and run_build_key() == before:
            restore_artifacts(BUILD_GREEN)
        stop_red(failure, see)

    stage = fingerprint.stage_a(REPO_ROOT)
    inputs = tables_inputs()
    commit = head_commit()
    console.phase("spec_load")
    start = time.perf_counter()
    spec = load_default_spec()
    console.timing("spec_load", time.perf_counter() - start)
    table_build_exec.ensure_built()
    request = run_request(
        spec,
        OUT_DIR,
        inputs,
        commit=commit,
        kernel_threads=kernel_threads,
        replay_threads=replay_threads,
        scratch_beside_default=scratch_beside_default,
        fresh_tables=fresh_tables,
    )
    taken = _take_back(OUT_DIR)
    console.phase("run_total")
    start = time.perf_counter()
    answer = run_build_exec.run(request)
    console.timing("run_total", time.perf_counter() - start, rss_token(process_peak_rss_bytes()))
    _build_phase_lines.extend(answer.lines)
    if not answer.replaced:
        _put_back(OUT_DIR, taken)
    _record_pools(answer)
    red = answer.red
    if red is not None:
        if not red.finding:
            raise run_build_exec.RunBuildError(red.message)
        stop_red(red.text)
    summary = answer.summary
    assert summary is not None
    console.say(json.dumps(_printed_summary(summary), indent=2))
    defect_failure = _defect_gate_failure(summary)
    if defect_failure is not None:
        stop_gate_red(defect_failure, "; see pipeline_summary.json")
    console.phase("run_manual_pin_gate")
    start = time.perf_counter()
    pin_gate = run_build_gates.run_manual_pin_gate(spec=spec)
    console.timing("run_manual_pin_gate", time.perf_counter() - start)
    console.say(json.dumps(pin_gate, indent=2))
    pin_failure = run_build_gates.manual_pin_gate_failure(pin_gate)
    if pin_failure is not None:
        stop_gate_red(f"{pin_failure}; see manual_pins_summary.json")
    console.phase("kern_inventory_check")
    start = time.perf_counter()
    inventory_failure = run_build_gates.kern_inventory_check_failure(OUT_DIR, inputs, spec)
    console.timing("kern_inventory_check", time.perf_counter() - start)
    if inventory_failure is not None:
        stop_gate_red(inventory_failure)
    gate = evaluate_run_build_gate(summary, pin_gate)
    if not gate.ok:
        stop_gate_red("; ".join(gate.failures), "; see pipeline_summary.json and manual_pins_summary.json")
    run_build_gates._settle_stage_a(OUT_DIR, stage)
    _settle_table_reuse(OUT_DIR, spec, request["tables"]["reuse"]["lines"], answer.pending)
    run_build_gates._settle_green(
        BUILD_GREEN,
        before,
        True,
        run_build_key,
        "build",
        files_of=lambda: run_build_skip_files(REPO_ROOT),
    )
    run_build_gates._record_cli_check(gate, started)


def run_request(
    spec: ResolvedSpec,
    out_dir: Path,
    inputs: str,
    *,
    commit: str | None,
    kernel_threads: int | None = None,
    replay_threads: int | None = None,
    scratch_beside_default: int | None = None,
    fresh_tables: bool = False,
) -> dict:
    """The request of a full build of `spec` into `out_dir`, stamped `inputs` (`run_build_exec.request_document`), with the stamps, the digests and the reviewed allow-list (`CONTACT_ALLOW_YAML`) of the sources on disk. The table-reuse key and the build's record are computed here, before the run starts, so an edit made while the kernel runs cannot give either a tree the build did not run."""
    dump = kernel_exec._spec_dump(spec)
    width = table_build_exec.table_build_threads(kernel_threads)
    record = table_build_record(spec, width)
    lines = table_reuse_lines(row_delta.file_sha256(dump), conform.SETTLEMENT_CONFIGS, record.structure)
    return run_build_exec.request_document(
        spec,
        dump,
        out_dir,
        inputs,
        record=asdict(record),
        reuse=table_build_exec.Reuse(lines, force=fresh_tables),
        structure=replay_structure_stamp(spec),
        runes=fingerprint.rune_digests(REPO_ROOT),
        allow=defects.read_allow(CONTACT_ALLOW_YAML),
        commit=commit,
        kernel_threads=kernel_threads,
        replay_width=replay_threads,
        scratch_beside_default=scratch_beside_default,
    )


def failure_text(error: BaseException) -> str:
    """The text a run records on its check line and exits with for `error`: for the build crate's refusal of its input or of a stage (`glyph_chain_exec.GlyphChainError`, the binary's exit 1 with its message), of the compile (`compile_exec.FontCompileError`), of the compiled font read-back reads (`readback_exec.ReadbackRunError`) or of the kern inventory's input or witnesses (`kern_inventory.KernInventoryRefusal`, `kern_inventory.KernInventoryError`), the class's name and the message, in the form `run_build_gates._recording_failure` gives an exception no handler catches; for any other failure, its own message."""
    if isinstance(
        error,
        (
            glyph_chain_exec.GlyphChainError,
            compile_exec.FontCompileError,
            readback_exec.ReadbackRunError,
            kern_inventory.KernInventoryRefusal,
            kern_inventory.KernInventoryError,
        ),
    ):
        return f"{type(error).__name__}: {error}"
    return str(error)


def _kern_only_home(build_out: Path) -> Path:
    """The directory beside the build directory `build_out` that holds every `--kern-only` pass's staging directory and the lock they publish under."""
    return build_out.with_name(build_out.name + "-kern-only")


def kern_only_staging() -> Path:
    """The directory this process's `--kern-only` pass runs the glyph chain into: one named by the process id, in a directory beside `OUT_DIR` that holds every such pass's (`kern_only_run` says why the chain runs apart from the build)."""
    return _kern_only_home(OUT_DIR) / str(os.getpid())


def _process_runs(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _empty_kern_only_staging() -> Path:
    """Make `kern_only_staging()` an empty directory and return it. What a failed pass wrote stays until here, its read-back summary included: the directory of every process that has ended is deleted, and one whose process still runs is another pass's and is left alone."""
    staging = kern_only_staging()
    staging.parent.mkdir(parents=True, exist_ok=True)
    for left in staging.parent.iterdir():
        if left.name.isdigit() and not _process_runs(int(left.name)):
            shutil.rmtree(left, ignore_errors=True)
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir()
    return staging


@contextmanager
def kern_only_publication(build_out: Path | None = None) -> Iterator[None]:
    """Hold the lock a `--kern-only` pass publishes under, an exclusive `flock` on a file beside the passes' staging directories, from its last look at the sources until it has settled its green. A second pass waits here, saying so in one line, then looks at the sources itself, so two passes never mix their files under `OUT_DIR`, and the green of one never stands over the files of the other. `build_fonts.build` holds it, for the build under `build_out`, while it checks the Senior's currency and copies it. A full build does not take it: it deletes the Stage A record before its first write, and a pass that finds the record gone publishes nothing."""
    path = _kern_only_home(OUT_DIR if build_out is None else build_out) / "publish.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as held:
        try:
            fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            console.say(
                f"waiting for another run to finish publishing or copying the Senior ({path} is held)"
            )
            fcntl.flock(held, fcntl.LOCK_EX)
        yield


def _readback_report_at_home(staging: Path) -> None:
    """Rewrite the staged read-back report to name the font at its place under `OUT_DIR`, as a full build's report does, in the form the build crate writes it. A report that is missing or does not read as one naming the staged font is left as it is."""
    path = staging / after_tables_exec.READBACK_SUMMARY
    try:
        report = json.loads(path.read_text())
    except OSError, ValueError:
        return
    if isinstance(report, dict) and report.get("font") == str(staging / REGULAR_FONT):
        path.write_text(json.dumps({**report, "font": str(OUT_DIR / REGULAR_FONT)}, indent=2) + "\n")


def _publish_kern_only(staging: Path, summary: dict) -> dict:
    """Move what a kern-only glyph chain wrote under `staging` into `OUT_DIR`, and return the summary as published. The published summary and read-back report name the fonts at their places there. When any file's bytes change, or the summary's do, the green record is marked first (`green_record.mark_artifacts_replaced`), under a cycle too, so the green of the files being replaced vouches for none of the new ones, whatever the pass or the cycle then makes of its gate. When a file other than the summary changes, pipeline_summary.json is deleted next and written last, so a pass killed partway leaves no summary beside a font it does not describe, and the next cycle refuses the build as a gates-only rerun's base (`run_build_gates.gates_only_base`) and rebuilds. A file whose bytes are unchanged is left in place, and a pass that changes none leaves the green as it was."""
    from engine.tools import cycle_paths
    from engine.tools.green_record import mark_artifacts_replaced

    published = {**summary, "font": str(OUT_DIR / REGULAR_FONT)}
    if "bold_font" in summary:
        published["bold_font"] = str(OUT_DIR / BOLD_FONT)
    text = json.dumps(published, indent=2) + "\n"
    _readback_report_at_home(staging)
    summary_path = OUT_DIR / "pipeline_summary.json"
    staged = sorted(path for path in staging.iterdir() if path.is_file() and path.name != summary_path.name)
    changed = [
        path
        for path in staged
        if not (OUT_DIR / path.name).is_file() or not filecmp.cmp(path, OUT_DIR / path.name, shallow=False)
    ]
    if changed or not summary_path.is_file() or summary_path.read_bytes() != text.encode():
        mark_artifacts_replaced(cycle_paths.BUILD_GREEN)
    if changed:
        summary_path.unlink(missing_ok=True)
        for path in changed:
            output_sink.replace_output(OUT_DIR / path.name, source=path)
    output_sink.replace_output(summary_path, text, keep_if_equal=True)
    shutil.rmtree(staging, ignore_errors=True)
    return published


def kern_only_run(*, started: float) -> None:
    """Run `python -m engine.pipeline.run_build --kern-only`: recompile the font over the tables on disk after an edit that moved only runes' `kern` blocks or the font's non-Quikscript data (`artifact_cycle.kern_only_rebuild`, `fingerprint.font_data_lines`). A kern block reaches no table (the spec dump leaves it out), no settlement and no review unit, and the font data reaches only the glyphs and features no Quikscript text reaches, so this runs the glyph chain alone (`_run_glyph_chain`): the kern stage, the defect gates at the kerned offsets, the emission, the compile and read-back, which give `kern.tsv`, `kern-classes.json`, the glyph-facts sidecar (`glyph_facts.FILE_NAME`), `behavior_classes.json`, Senior-Regular.otf, Senior-Bold.otf and `pipeline_summary.json`, and the kern inventory after them. The inventory depends on no `kern` block, so the run keeps the build's, which is copied beside the staged files first, unless the glyph-name map or a Manual page has moved since it was written or it does not hold what the run resolved (`kern_inventory`), and then writes it anew. The inventory's position check then runs over the staged font and inventory (`run_build_gates.kern_inventory_check_failure`). The string replay, the witness stage, the shipped-order walk and the Manual-pin gate do not run: their summaries stand beside the new font. Once the refusals below have passed, the build crate's binary is built (`build_exec.ensure_built`) before the chain starts.

    It stands on the Stage A record, which it carries forward and never writes. It refuses unless the record under `OUT_DIR` matches the sources on disk before it reads anything else (`artifact_cycle.stage_a_current`): a run writes that record only once its gates pass, and every run that rewrites the gate summaries deletes it first, so a matching record shows that the Manual-pin summary beside it is a passing run's over these Stage A inputs. Without it that summary may be a red rerun's, and only a full build can say. It also reads the build a `--gates-only` pass reads and refuses the same way (`run_build_gates.gates_only_base`), and refuses when the Manual-pin summary does not read. The chain compiles the font whole, its layout among it, as a build's does.

    The glyph chain runs into `kern_only_staging()`, a directory of this pass's own, and its files replace the build's only once read-back and the kern inventory's position check have passed (`_publish_kern_only`). So a kern error, an emission or compile error, a read-back divergence, a sidecar that does not cover the font, or any other refusal of the build crate's (`after_tables_exec.REFUSED`), or an inventory the position check refuses, is recorded red, with a message and no traceback, and leaves `OUT_DIR` as it was: the prior font beside the summaries that describe it, and the Stage A record still matching, so the next cycle plans a kern-only rebuild again once the edit is fixed. Nothing the record vouches for changes: the font's `kern` lookup is outside Stage A, and the rest of the font comes from the same tables, runes and code. The run_build key is taken before the pass reads anything it covers and again under the lock the pass publishes under (`kern_only_publication`), and when it has moved, the staged font may be of neither state of the sources, so the pass publishes nothing and stops red, naming what moved; it does the same when the Stage A record no longer stands, as when a full build has begun meanwhile. Neither stop says anything against a green, so its red is recorded as `OVERTAKEN_STATUS` and leaves the record, the marked one the pass was restoring included: after a moved kern line the next pass is a kern-only rebuild again. An input edited and put back between the two looks is not seen.

    The defect gates' findings do not hold the publish back: a kern edit that makes two letters overlap or touch, or carries one's stroke past the other's, is published with its red, as a full build leaves the font its gates reject, so whoever is kerning can look at it. The publish marks the green record first, so no later pass takes the rejected font for the last green build's: with the edit reverted the next cycle plans a kern-only rebuild, which puts that build's font back. Once published, the gate is evaluated over the new summary and the standing Manual-pin summary; run_build's green is recorded only when no input but kern lines and font-data lines moved since the last green, or none did and the pass replaced files (`artifact_cycle.kern_only_rebuild`), and otherwise the pass says which input kept it from recording one. It lives here, inside the tables' stamp like `full_run`, because it writes build artifacts.
    """
    from engine.pipeline import run_build_gates
    from engine.tools.artifact_cycle import (
        capped_labels,
        evaluate_run_build_gate,
        font_only_label,
        kern_only_rebuild,
        moved_input_labels,
        read_green_record,
        run_build_skip_files,
        run_build_skip_fingerprint,
    )
    from engine.tools.cycle_paths import BUILD_SUMMARY_FILES, BUILD_GREEN

    def run_build_key() -> str:
        return run_build_skip_fingerprint(REPO_ROOT)

    before = run_build_key()
    current = run_build_skip_files(REPO_ROOT)
    stage = fingerprint.stage_a(REPO_ROOT)
    if fingerprint.read_stage_a(OUT_DIR) != stage:
        run_build_gates._exit_red(
            f"--kern-only carries the Stage A record under {OUT_DIR} forward, and that record is missing or names other sources than the ones on disk, so the Manual-pin summary beside it is not known to be a passing run's over these inputs; run a full build (`uv run python -m engine.pipeline.run_build`)",
            started,
            key=before,
        )
    inputs = tables_inputs()
    base = run_build_gates.gates_only_base(OUT_DIR, inputs)
    if isinstance(base, str):
        run_build_gates._exit_red(
            f"--kern-only recompiles the font over the build on disk, and refuses this one: {base}",
            started,
            key=before,
        )
    path = BUILD_SUMMARY_FILES["manual_pins"]
    try:
        prior_pins = json.loads(path.read_text())
    except OSError, ValueError:
        prior_pins = None
    if not isinstance(prior_pins, dict):
        run_build_gates._exit_red(
            f"no readable {path} — a kern-only rebuild keeps the prior green build's Manual-pin summary, and this build has none; run `uv run python -m engine.pipeline.run_build` first",
            started,
            key=before,
        )
    spec = load_default_spec()
    build_exec.ensure_built()
    staging = _empty_kern_only_staging()
    # The build's inventory, which the staged run keeps when it still holds for these tables, pages and glyph-name map, so the publish leaves the build's in place.
    with suppress(FileNotFoundError):
        shutil.copyfile(
            OUT_DIR / kern_inventory.KERN_INVENTORY_JSON, staging / kern_inventory.KERN_INVENTORY_JSON
        )
    console.phase("run_total")
    start = time.perf_counter()
    try:
        staged = _run_glyph_chain(
            spec,
            base.tables,
            staging,
            head_commit(),
            inputs,
            tables_dir=OUT_DIR,
            inventory=True,
        ).summary
    except after_tables_exec.REFUSED as error:
        run_build_gates._exit_red(
            f"{failure_text(error)} (nothing under {OUT_DIR} changed; the chain's output is under {staging})",
            started,
            status="FAILED",
            key=before,
        )
    console.phase("kern_inventory_check")
    checked = time.perf_counter()
    inventory_failure = run_build_gates.kern_inventory_check_failure(staging, inputs, spec)
    console.timing("kern_inventory_check", time.perf_counter() - checked)
    if inventory_failure is not None:
        run_build_gates._exit_red(
            f"{inventory_failure} (nothing under {OUT_DIR} changed; the chain's output is under {staging})",
            started,
            status="FAILED",
            key=before,
        )
    with kern_only_publication():
        if run_build_key() != before:
            moved = moved_input_labels({"files": current}, run_build_skip_files(REPO_ROOT)) or []
            run_build_gates._exit_red(
                f"an input changed while --kern-only ran{f' ({capped_labels(moved)})' if moved else ''}, so the font under {staging} may not be the sources'; nothing under {OUT_DIR} changed; run it again",
                started,
                status=run_build_gates.OVERTAKEN_STATUS,
                key=None,
            )
        if fingerprint.read_stage_a(OUT_DIR) != stage:
            run_build_gates._exit_red(
                f"the Stage A record under {OUT_DIR} changed while --kern-only ran, so another run_build has written there since this pass read its tables; this pass published nothing",
                started,
                status=run_build_gates.OVERTAKEN_STATUS,
                key=None,
            )
        summary = _publish_kern_only(staging, staged)
        console.timing("run_total", time.perf_counter() - start, rss_token(process_peak_rss_bytes()))
        console.say(json.dumps(_printed_summary(summary), indent=2))
        gate = evaluate_run_build_gate(summary, prior_pins)
        run_build_gates._record_cli_check(gate, started)
        if not gate.ok:
            run_build_gates._settle_build_red(before, run_build_key)
            raise SystemExit("; ".join(gate.failures) + "; see pipeline_summary.json")
        # Read after the publish, so a record the publish marked counts as one to stand on even when no input moved.
        record = read_green_record(BUILD_GREEN)
        if kern_only_rebuild(record, current) is not None:
            run_build_gates._settle_green(
                BUILD_GREEN,
                before,
                True,
                run_build_key,
                "build",
                files_of=lambda: run_build_skip_files(REPO_ROOT),
            )
            return
    labels = moved_input_labels(record, current) or []
    offenders = [label for label in labels if not font_only_label(label)]
    if offenders:
        why = f"these inputs other than kern blocks and font data moved since the last green build, so only a full build can record a green over them: {', '.join(offenders)}"
    elif record is None:
        why = "there is no prior green build for this pass to stand on"
    elif not isinstance(record.get("files"), dict):
        why = "the last green build predates the per-file record this decision is taken over"
    else:
        why = "nothing has moved since the last green build, so that green already stands"
    console.warn(f"run_build: green, but this pass recorded no green — {why}")


def cli() -> None:
    """Run `python -m engine.pipeline.run_build`: refuse while the alphabet switch is set outside the fault kit (`spec_load.small_alphabet_refusal`), before anything is read or written, and otherwise hand the command line to `run_build_gates`, so a bare run, `--gates-only` and `--conform-only` all refuse."""
    from engine.pipeline import run_build_gates

    refusal = spec_load.small_alphabet_refusal("run_build")
    if refusal is not None:
        raise SystemExit(refusal)
    # The batch's large live heap is mostly acyclic, so the collector stays frozen and off for the whole run.
    gc.freeze()
    gc.disable()
    run_build_gates._run_cli()


if __name__ == "__main__":
    cli()
