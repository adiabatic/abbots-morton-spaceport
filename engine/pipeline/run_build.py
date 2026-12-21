"""The integration driver: runs the full pipeline over the real rune files and writes its artifacts under engine/out/build/.

First, `build_tables` builds the decision and join tables for every settlement configuration (`conform.SETTLEMENT_CONFIGS`) in one kernel-crate process. It enumerates and folds `default` first and each other configuration as a delta over `default`'s memo. As it folds each configuration it checks first-match-wins against the rows, writes the TSVs, writes one certificate per rule built from the table's row chains, and writes the window enumeration stamped with the fingerprint of its sources, as the rows that differ from the previous build's where there is one. `--conform-only` takes its glyph inventory from that enumeration's head file and stops with an error when it is stale or missing. Each configuration's windows head is committed on a background pool once its payload is written. A bare run runs the crate only when its input has moved since the last green run: when the table-reuse record a green run leaves under engine/out/build holds the same key (`table_reuse_lines`: the spec dump, the binary, the crate's sources and the roster, the table build's driver in this file, the configurations and the mode flags) and every table file still has the raw digest it records, the build re-stamps each configuration's head file with this run's sources instead, and its tables are byte for byte what the crate would write (`build_tables`). Every later stage below runs over them as over a build's, the string replay and the shipped-order walk included.

Two branches then run over the tables. The table-only branch (`_run_table_gates`, on one background thread) runs the string replay (`run_replay_strings`, recorded in `replay_summary.json`), which walks every configuration's stored rules over every text up to `REPLAY_MAX_LENGTH` against the crate's own settlement, then the witness stage (`run_rule_witnesses`, one `witness-rules` crate process over every configuration, recorded in `witness_summary.json`), which settles every certificate and checks that its rule fires. Beside those two it runs the shipped-order walk (`run_emitted_order`) over the shipped order and the label contexts the glyph chain's emission hands it. The glyph chain (`_run_glyph_chain`, on the calling thread) starts in the build crate (`ams-build glyph-chain`, `crate_glyph_chain`), once each configuration's windows head is committed, since the crate reads the tables from the heads: it mints the glyphs (settled cells named by their cell labels, the raw cmap glyphs, the marker, locked and ss10 copies, the glyphs the variation sequences select, and the namer dot pair), runs the kern stage, whose `kern.tsv` is written at once, runs the defect gates under the reviewed allow-list with every kerned break at its kerned offset (engine/build-rs/src/glyph_chain.rs), and emits GSUB and GPOS in the same process (engine/build-rs/src/emit.rs): the rune feature text, the kern lookup among it, `behavior_classes.json`, the record key `engine/tools/deep_sweep.py` reads, the shipped order and contexts the walk takes, and the plan read-back checks the font against. Then it compiles the font, runs read-back in the build crate (`ams-build readback`, engine/build-rs/src/readback.rs, through engine/pipeline/readback_exec.py), and writes `kern-classes.json`, the kern lookup's classes the conformance sweep checks shaped breaks against, and on a build `kern-inventory.json`, the review app's kerning view's data (engine/pipeline/kern_inventory.py). The font is the whole Senior Regular, as `make all` ships it, which the glyph chain's process compiles from what it minted and emitted (engine/build-rs/src/compile.rs, through engine/pipeline/compile_exec.py: the rune glyphs with the Latin, Shavian, punctuation and symbol glyphs, the metadata, the variation sequences and the Latin `kern`, `ccmp` and `mark` features of glyph_data/), and Bold beside it as `BOLD_FONT`, which shares Regular's layout tables, so every gate below runs on the bytes that ship. Read-back re-parses the written font, checks it against the emission's plan and against the build's intent for its glyphs, advances, cmap and GDEF glyph classes (engine/pipeline/font_intent.py) and the glyph-facts sidecar against its glyph order, and checks the GSUB's uint16 subtable-offset headroom against its floor and the settlement lookup's largest packed group against its ceiling in the same parse. Its `[t] readback` line ends with HEAD's short commit id and the settlement lookup's size figures (`readback.budget_figures`) and the read-back process's resident peak, so the timings journal keeps them for every build and `make cycle-timings ARGS='--by-commit'` lists them.

`full_run` then runs the Manual-pin gate (engine/pipeline/run_build_gates.py) and joins the table-only branch before it decides the build gate. The join raises the first failure in serial order (the packing, the replay, the witnesses, the shipped order), and any of those is raised in place of a glyph-chain failure, so a failing build reports what a serial build would.

Settlement-lookup outcomes are `settle.cell_label` names, so the decision-table rules and the compiled glyph set use the same names. The raw cmap glyph for each rune is the bare rune name, drawn as the isolated cell with no curs anchors. Marker, locked, and ss10 copies reuse that drawing. Under ss10 the ss10 input substitution replaces every letter's cmap glyph with its anchor-free `.ss10` copy before formation, so no ligature forms, nothing settles, each letter keeps its own cluster, and every junction is a break. That is why the overlay configuration (`conform.OVERLAY_CONFIGS`) has no table: read-back checks that the ss10 input substitution covers every letter cmap glyph and that the copies appear in no other stage, and the conformance sweep (gate:conform's exhaustive HarfBuzz sweep) sweeps the overlay at `conform.OVERLAY_MAX_LENGTH`.

The split-buffer check runs inside gate:conform's sweep, at maximum length 4 on every build and at maximum length 5 or more through `make conform-deep`. Read-back's boundary-glyphs stage checks the ZWNJ glyph's zero advance and empty outline on the written font bytes, so the conformance sweep does not check them at every shaped slot.

Run as `uv run python -m engine.pipeline.run_build`. The entry (`cli`) refuses while the alphabet switch (`spec_load.RUNES_ENV`) is set outside the fault kit, and otherwise hands the command line to `run_build_gates.main`, which parses it and calls `full_run` for a bare run. A bare run by hand reuses the tables on disk as the artifact cycle's build step does whenever the table-reuse record allows it; `--fresh-tables` runs the crate whatever the record says, and the cycle passes it under its own `--fresh`. `--conform-only` runs only the conformance sweep against the Senior-Regular.otf on disk. `--gates-only` re-runs the defect gate and the Manual-pin gate over the tables and font already on disk, without rebuilding anything. It is the fast way to re-check an edit to a gate-side input: the contact allow-list the defect gate reads, or the gate-side code (`fingerprint.gate_side_paths`: the modules `fingerprint.GATE_SIDE_CODE_MODULES` names and the pin checker's files in the sweep crate). The tables' stamp leaves all of these out (`fingerprint.table_code_paths`; engine/test_build_code_closure.py checks that the build never reaches that code). A `--gates-only` pass records run_build's green when a prior green exists and everything that changed since is gate-side, so the artifact cycle plans this gates-only rerun itself and the pass after it skips run_build.
"""

from __future__ import annotations

import ast
import copy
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
from contextlib import ExitStack, suppress
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Callable, Mapping, Protocol, Sequence

import yaml

from engine.pipeline import (
    build_exec,
    compile_exec,
    conform,
    defects,
    emit_exec,
    emit_gpos,
    emit_gsub,
    fingerprint,
    font_intent,
    geometry,
    glyph_chain_exec,
    glyph_facts,
    kern,
    kern_inventory,
    kernel_exec,
    kernel_io,
    output_sink,
    readback,
    readback_exec,
    row_delta,
    spec_load,
    surface,
)
from engine.pipeline import table as table_module
from engine.pipeline.model import (
    CellId,
    GlyphRecord,
    ResolvedSpec,
    locked_glyph_name,
    relevant_marker_features,
    ss10_copy_name,
)
from engine.pipeline.settle import cell_label
from engine.pipeline.spec_load import load_default_spec
from engine.pipeline.table import DecisionTable
from engine.tools import console
from engine.tools.cycle_timings import record_pool
from engine.tools.memory_budget import usable_cores
from engine.tools.peak_rss import (
    ReapedPeaks,
    current_rss_bytes,
    footprint_token,
    peak_footprint_self_bytes,
    peak_rss_self_bytes,
    process_peak_rss_bytes,
    rss_now_token,
    rss_token,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
OUT_DIR = REPO_ROOT / "engine" / "out" / "build"
PUNCTUATION_YAML = REPO_ROOT / "glyph_data" / "punctuation.yaml"
CONTACT_ALLOW_YAML = REPO_ROOT / "engine" / "contact-allow.yaml"

RAW_STANCE = "cmap"
BOLD_FONT = "Senior-Bold.otf"
FEA_FILE = "Senior.fea"
# A file nothing writes or reads beside Senior: a kept GDEF and GSUB's key, which a build directory of a checkout may still hold and the chain removes once it has compiled the fonts, so no reader takes it for one that describes them.
LAYOUT_BASE_LEFTOVER = "Senior-Regular.layout-base.json"
# The behavior-class record the build crate's emission writes beside the font (`emit_exec.emit_field`'s `behavior_classes` output), which `artifact_cycle.BEHAVIOR_CLASSES` reads.
BEHAVIOR_CLASSES_JSON = "behavior_classes.json"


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


def readback_tokens(report: Mapping, commit: str | None) -> str:
    """Return the `key=value` tail of the `[t] readback` line: `commit`, then the settlement lookup's figures from `readback.budget_figures`. `cycle_timings.parse_inner_timings` reads each token back under its key (`cycle_timings.READBACK_TOKENS`). A commit git could not name, and a figure the report lacks, are left out."""
    figures = {"commit": commit, **readback.budget_figures(report)}
    return " ".join(f"{name}={value}" for name, value in figures.items() if value is not None)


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


def mint_cell_glyphs(
    spec: ResolvedSpec, tables: Mapping[str, DecisionTable | tuple[DecisionTable, ...]]
) -> dict[CellId, GlyphRecord]:
    """Return the glyph record of every settled cell the tables reach whose rune the spec models, named by its cell label, in label order, as the build crate mints them for the build (`engine/build-rs/src/mint.rs`, which engine/test_glyph_chain_exec.py holds these minting functions to): the conformance sweep, the review server's kern routes, the deep sweep and the scratch build mint them here."""
    cells: set[CellId] = set()
    for entry in tables.values():
        decision = entry[0] if isinstance(entry, (tuple, list)) else entry
        cells.update(cell for cell in decision.reachable_cells() if cell.rune in spec.runes)
    glyphs: dict[CellId, GlyphRecord] = {}
    for cell in sorted(cells, key=lambda c: cell_label(spec, c)):
        plan = surface.resolve_cell(spec, cell)
        name = cell_label(spec, cell)
        if len(name.encode()) > geometry.MAX_GLYPH_NAME_BYTES:
            raise RuntimeError(f"cell label {name!r} exceeds {geometry.MAX_GLYPH_NAME_BYTES} bytes")
        glyphs[cell] = geometry.realize(spec, plan, name=name)
    return glyphs


def mint_raw_glyphs(
    spec: ResolvedSpec,
) -> tuple[dict[CellId, GlyphRecord], dict[CellId, GlyphRecord], dict[str, str]]:
    """Return the bare cmap glyphs, the marker, locked and ss10 copies, and the map from raw name to ss10 copy name for the ss10 input substitution lookup. Raw glyphs are keyed under the synthetic `RAW_STANCE` so they never collide with a reachable settled cell that happens to be the isolated cell. Only letter runes with a code point get ss10 copies: ligature runes never appear in a cmap buffer, and boundary tokens are not runes. Every rune and every marker copy gets a locked copy, the ZWNJ lock's output for it, whether or not the rune has an entry."""
    bare: dict[CellId, GlyphRecord] = {}
    copies: dict[CellId, GlyphRecord] = {}
    ss10_copies: dict[str, str] = {}
    for rune_name, rune in spec.runes.items():
        isolated = geometry.isolated_cell(spec, rune_name)
        record = geometry.realize(spec, surface.resolve_cell(spec, isolated), name=rune_name)
        stripped = replace(record, entry=None, exit=None, entry_curs_only=None, safety_checks=())
        key = CellId(rune_name, RAW_STANCE, None, None, ())
        bare[key] = stripped

        if not rune.sequence and rune.codepoint is not None:
            copy_name = ss10_copy_name(rune_name)
            copies[CellId(rune_name, RAW_STANCE, None, None, ("ss10",))] = replace(stripped, name=copy_name)
            ss10_copies[rune_name] = copy_name

        live_names = [rune_name]
        for marker_name in emit_gsub.marker_states(rune_name, relevant_marker_features(spec, rune_name)):
            copies[CellId(marker_name, RAW_STANCE, None, None, ())] = replace(stripped, name=marker_name)
            live_names.append(marker_name)
        for raw_name in live_names:
            copy_name = locked_glyph_name(raw_name)
            copies[CellId(rune_name, RAW_STANCE, None, None, ("locked", raw_name))] = replace(
                stripped, name=copy_name
            )
    return bare, copies, ss10_copies


def namer_dot_glyphs() -> dict[CellId, GlyphRecord]:
    raw = yaml.safe_load(PUNCTUATION_YAML.read_text())["glyphs"]
    records: dict[CellId, GlyphRecord] = {}
    for name in ("periodcentered", "periodcentered.lowered"):
        definition = raw[f"{name}.prop"]
        records[CellId(name, RAW_STANCE, None, None, ())] = GlyphRecord(
            name=name,
            bitmap=tuple(definition["bitmap"]),
            y_offset=definition.get("y_offset", 0),
        )
    return records


def _run_defect_gates(
    spec: ResolvedSpec,
    tables: Mapping[str, tuple],
    cell_glyphs: Mapping[CellId, GlyphRecord],
    kerned: kern.KernResolution | None = None,
) -> defects.DefectReport:
    """Run the Python defect gates (`defects.run_gates`) over one build's tables and minted glyphs, under the reviewed allow-list, with every break a kern record moves placed at its kerned offset (`kerned`, the kern stage's resolution): what `engine/tools/scratch_build.py` runs over a candidate's build. The build, `--kern-only` and `--gates-only` run the crate's gates (`crate_glyph_chain`)."""
    allow = defects.read_allow(CONTACT_ALLOW_YAML)
    return defects.run_gates(
        spec,
        tables,
        cell_glyphs,
        allow=allow,
        kern=kerned.member_values() if kerned is not None else None,
        extra_records=kerned.realized if kerned is not None else None,
    )


def crate_glyph_chain(
    spec: ResolvedSpec,
    tables_dir: Path,
    configs: Sequence[str],
    inputs: str,
    *,
    answered: Sequence[str] = (),
    ready: Callable[[str], None] | None = None,
    timings: bool = False,
    emit: Mapping | None = None,
    compile: Mapping | None = None,
    piped: Sequence[str] = (),
) -> emit_exec.Ran:
    """Run the glyph chain in the build crate (`ams-build glyph-chain`, through `glyph_chain_exec.run`) over `configs`' tables under `tables_dir`, whose windows heads carry the stamp `inputs`: the glyph minting, the kern stage, the defect gates under the reviewed allow-list (`CONTACT_ALLOW_YAML`, read here, so an allow-list that does not read fails before the crate runs) with every kerned break at its kerned offset, and the glyph-facts sidecar, with the namer dot's drawings (`namer_dot_glyphs`), and with `emit` (`emit_exec.emit_field`) the emission after them, through `emit_exec.run`, with the texts `piped` names written into pipes, and with `compile` (`compile_exec.chain_field`) the compile of Senior after the emission, in the same process. The chain writes none of its files: the answer carries the texts of the files `answered` names (`glyph_chain_exec.ANSWERABLE`). `ready` is called with each configuration before the crate starts, so a build waits for each configuration's windows head to be committed (`Packing.wait`); `timings` asks for the crate's `[t]` lines. The build and `--kern-only` call it with an emission and a compile, `--gates-only` without either. The allow-list is in no stamp and no fingerprint component, so blessing a signature re-runs the gates without a rebuild."""
    allow = defects.read_allow(CONTACT_ALLOW_YAML)
    namer_dots = namer_dot_glyphs()
    if ready is not None:
        for config in configs:
            ready(config)
    request = glyph_chain_exec.request_document(
        spec,
        tables_dir,
        configs,
        inputs,
        namer_dots=namer_dots,
        allow=allow,
        answered=answered,
        emit=emit,
        compile=compile,
    )
    if emit is not None:
        return emit_exec.run(spec, request, timings=timings, piped=piped)
    ran = glyph_chain_exec.run(spec, request, timings=timings)
    return emit_exec.Ran(ran.chain, None, ran.stderr, ran.peaks)


@dataclass
class _TableGateState:
    """What the table-only branch leaves for `TableGates`: the exception each stage would have raised in a serial run. The summaries reach their readers as the JSON files each stage writes."""

    pack_red: BaseException | None = None
    chain_red: BaseException | None = None
    emitted_red: BaseException | None = None


@dataclass(frozen=True)
class ShippedOrder:
    """What the shipped-order walks read, as the build crate's emission writes it (engine/build-rs/src/emit.rs): the shipped settlement order, a settlement TSV with one line a row in the order the settlement lookup ships them (`emitted_order_tsv` in engine/build-rs/src/emit_gsub.rs), and each configuration's label context (`emitted_context_tsv` there), in table order, each as the bytes `kernel_exec.replay_emitted` hands the crate."""

    order: bytes
    contexts: dict[str, bytes]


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
    """Build the tables, then run two branches over them. The table-only branch (`_run_table_gates`, on one background thread) runs the string replay, the witness stage and the shipped-order walks. The glyph chain (the build crate's minting, kern stage, defect gates and emission, then the compile and read-back) runs on the calling thread, once each configuration's windows head is committed (`Packing.wait`), since the crate reads the tables from them, hands the walks the shipped order its emission made (`ShippedHandoff`, which is given None once the chain has raised without handing one over, so the walks do not run), and writes `pipeline_summary.json`. Once it has returned, `run` collects its cyclic garbage once (`_collect_glyph_chain`), since `cli` runs the whole batch with the collector frozen and off and the chain's cyclic garbage would otherwise stay for the rest of the run, and returns the chain's summary with the branch's `TableGates` handle without joining the branch. The caller joins it: `full_run` calls `join` after the Manual-pin gate so the gate covers both branches, and calls `close` in a `finally`. When the glyph chain raises, the branch's first failure is raised in its place if there is one, so a failed replay is reported as incomplete tables and not as whatever the glyph chain made of them.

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
        summary = _run_glyph_chain(
            spec, tables, out_dir, commit, inputs, inventory=True, ready=packing.wait, ship=shipped.give
        )
    except BaseException as error:
        shipped.give(None)
        red = gates.first_red() if isinstance(error, (Exception, SystemExit)) else None
        gates.close()
        if red is not None:
            raise red
        raise
    _collect_glyph_chain()
    return summary, gates


def _collect_glyph_chain() -> None:
    """Collect the glyph chain's cyclic garbage once, on the calling thread, after `_run_glyph_chain` has returned and freed its locals, and print the `[t] glyph_chain_collect` line with the resident set left after it (`peak_rss.rss_now_token`), the level this process carries for the rest of the run. `cli` freezes and disables the collector for the whole run, and this is the one collect it makes."""
    console.phase("glyph_chain_collect")
    start = time.perf_counter()
    gc.collect()
    seconds = time.perf_counter() - start
    now = current_rss_bytes()
    console.timing("glyph_chain_collect", seconds, rss_now_token(now) if now is not None else None)


def _run_glyph_chain(
    spec: ResolvedSpec,
    tables: Mapping[str, tuple],
    out_dir: Path,
    commit: str | None,
    inputs: str,
    *,
    tables_dir: Path | None = None,
    inventory: bool = False,
    ready: Callable[[str], None] | None = None,
    ship: Callable[[ShippedOrder], None] | None = None,
) -> dict:
    """Run the glyph chain over one build's tables, those under `tables_dir` (`out_dir` when None) whose windows heads carry the stamp `inputs`, and write what it makes under `out_dir`. Up to read-back it runs in the build crate, in one process (`crate_glyph_chain`, which waits on `ready` for each configuration's windows head), which reads the non-Quikscript part of glyph_data/ first (`compile_exec.chain_field` names it), so a font-data error stops it before anything is written (`glyph_chain_exec.GlyphChainError`), as a kern error does: the minting, the kern stage, which raises `kern.KernError` on `E-KERN-UNMATCHED`, `E-KERN-INCOMPARABLE` or `E-KERN-NARROWER` and `kern.KernInternalError` on a broken break invariant, the defect gates with every kerned break at its kerned offset, the glyph-facts sidecar, the emission (`emit_exec`), with the namer dot's mid-word glyphs from those glyph files: the rune feature text, `behavior_classes.json`, which the crate writes under `out_dir` itself, the two counts the summary records, the plan read-back checks the font against, and with `ship` the shipped order and each configuration's label context, which `ship` hands the shipped-order walks (`ShippedOrder`); and then the compile of Regular and Bold with the rune feature text, in memory, which writes `Senior-Regular.otf`, `BOLD_FONT` and the `.fea` sidecar (`FEA_FILE`) under `out_dir` (`compile_exec`). The shipped order and the plan come through pipes as bytes (`emit_exec.run`), and the contexts in the answer. The `[t] glyph_chain` line follows the crate's own `[t]` lines (`glyph_chain_exec.run`, the emission's `[t] emission` and the compile's `[t] compile_font` among them), with the facing pairs, the kern lookup's rule count and the crate process's resident peak (`rss_token`). Then `kern.tsv` is written from the crate's text, before the emission's refusal is raised (`emit_exec.raise_refusal`: `emit_gpos.KernPlanError` when a kern record would move a join, `emit_gsub.EmitError` when the emission refuses the tables), so a refused emission leaves it written and writes nothing else, then the shipped order is handed on, and then the compile's refusal is raised (`compile_exec.FontCompileError`), which writes no font. Then come read-back of both fonts against the plan in the build crate (`readback_exec.verify`, handed the plan's bytes as the emission piped them) and against the build's intent for the font's glyphs, advances, cmap and GDEF glyph classes (`font_intent.senior`, from the glyph records the chain minted, the glyph files as `font_intent.load_sources` reads them and the runes' code points, never the font), which also holds the glyph-facts sidecar to the compiled font's glyph order and answers the coverage check's message; then `kern-classes.json` (once read-back has passed, so it always describes the font beside it), then `glyph_facts.GlyphFactsError` when the sidecar does not cover the font, then the sidecar the `data-expect` checker reads (`glyph_facts.publish`), each the crate's text, the kerning view's inventory with `inventory` (`kern_inventory.write_inventory`, which keeps a `kern-inventory.json` already stamped for these tables and Manual pages, and otherwise builds it in one `ams-build kern-inventory` process that settles its witnesses through the kernel and puts it in place; the gates check it against the font, `run_build_gates.kern_inventory_check_failure`), and `pipeline_summary.json`, the crate's fields with the emission's and the compile's among them. It reads the spec and the tables and writes nothing the table-only branch reads; `kern_only_run` runs it alone over the tables on disk into a directory of its own, with no `ship`. The `[t] readback` line carries `readback_tokens` for `commit`, the commit `run` took before the build read its inputs, and the read-back process's resident peak (`rss_token`), and is printed before a failed read-back raises, so a build that falls through the headroom floor still records its figures. A font, plan or request the binary refuses raises `readback_exec.ReadbackRunError`, and a binary that gives no answer `build_exec.RunError`, once `readback_summary.json` holds `readback_exec.failure_summary` in place of any earlier summary and before anything else after the compile is written."""
    console.phase("glyph_chain")
    start = time.perf_counter()
    font_path = out_dir / "Senior-Regular.otf"
    bold_path = out_dir / BOLD_FONT
    emit = emit_exec.emit_field(
        None,
        outputs={"behavior_classes": str(out_dir / BEHAVIOR_CLASSES_JSON)},
        answered=(),
        contexts=ship is not None,
    )
    ran = crate_glyph_chain(
        spec,
        out_dir if tables_dir is None else tables_dir,
        list(tables),
        inputs,
        answered=glyph_chain_exec.ANSWERABLE,
        ready=ready,
        timings=True,
        emit=emit,
        compile=compile_exec.chain_field(font_path, bold_path, out_dir / FEA_FILE),
        piped=("emitted_order", "plan") if ship is not None else ("plan",),
    )
    chain, emission, compiled = ran.chain, ran.emission, ran.compiled
    assert emission is not None and compiled is not None
    groups = chain.glyphs
    cell_glyphs = groups["cells"]
    tokens = [f"facing_pairs={chain.summary['kern_facing_pairs']}", f"kern_rules={emission.kern_rules}"]
    if ran.peaks.resident is not None:
        tokens.append(rss_token(ran.peaks.resident))
    console.timing("glyph_chain", time.perf_counter() - start, " ".join(tokens))
    output_sink.write_output(out_dir / kern.KERN_TSV, chain.texts["kern_tsv"], keep_if_equal=True)
    emit_exec.raise_refusal(emission)
    # Each piped text is popped from the emission as it is handed on, so the bytes are held once, by whoever reads them last.
    piped = emission.piped
    if ship is not None:
        contexts = {config: text.encode() for config, text in emission.contexts.items()}
        ship(ShippedOrder(piped.pop("emitted_order"), contexts))
    compile_exec.raise_refusal(compiled)
    (out_dir / LAYOUT_BASE_LEFTOVER).unlink(missing_ok=True)
    assert compiled.compiled is not None
    for warning in compiled.compiled.warnings:
        console.say(f"[warn] the feature text: {warning}")
    plan_bytes = piped.pop("plan")

    console.phase("font_intent")
    start = time.perf_counter()
    all_glyphs = {
        **cell_glyphs,
        **groups["bare"],
        **groups["copies"],
        **groups["cosmetic"],
        **groups["variation"],
        **groups["dots"],
    }
    intent = font_intent.senior(
        all_glyphs.values(),
        font_intent.load_sources(),
        {name: rune.codepoint for name, rune in spec.runes.items()},
    )
    del all_glyphs
    console.timing("font_intent", time.perf_counter() - start)

    console.phase("readback")
    start = time.perf_counter()
    try:
        answer = readback_exec.verify(
            font_path,
            plan_bytes,
            bold=bold_path,
            variation_sequences=chain.variation_sequences,
            coverage=(chain.texts["glyph_facts"], spec.runes),
            intent=intent,
        )
    except build_exec.RunError as error:
        output_sink.write_output(
            out_dir / "readback_summary.json",
            readback_exec.failure_summary(font_path, error),
            keep_if_equal=True,
        )
        raise
    del plan_bytes
    output_sink.write_output(out_dir / "readback_summary.json", answer.summary, keep_if_equal=True)
    tokens = readback_tokens(answer.report, commit)
    if answer.peaks.resident is not None:
        tokens = f"{tokens} {rss_token(answer.peaks.resident)}".strip()
    _build_phase_lines.append(console.timing("readback", time.perf_counter() - start, tokens or None))
    if not answer.report["pass"]:
        raise readback.ReadbackError(
            readback.divergence_message(answer.report, "the compiled font", out_dir / "readback_summary.json")
        )
    output_sink.write_output(
        out_dir / kern.KERN_CLASSES_JSON, chain.texts["kern_classes"], keep_if_equal=True
    )
    if answer.coverage is not None:
        raise glyph_facts.GlyphFactsError(answer.coverage)
    glyph_facts.publish(out_dir, chain.texts["glyph_facts"])
    if inventory:
        console.phase("kern_inventory")
        start = time.perf_counter()
        written = kern_inventory.write_inventory(
            spec,
            out_dir if tables_dir is None else tables_dir,
            list(tables),
            inputs,
            out_dir,
            namer_dots=namer_dot_glyphs(),
        )
        console.timing("kern_inventory", time.perf_counter() - start, written.tokens())

    decided = chain.summary
    summary = {
        "configs": decided["configs"],
        "rules_per_config": decided["rules_per_config"],
        "settled_cell_glyphs": decided["settled_cell_glyphs"],
        "total_glyphs": decided["total_glyphs"],
        "gsub_rule_count": emission.gsub_rule_count,
        "kern_facing_pairs": decided["kern_facing_pairs"],
        "kern_rules": emission.kern_rules,
        **{key: decided[key] for key in glyph_chain_exec.DEFECT_SUMMARY_KEYS},
        "variation_sequences": decided["variation_sequences"],
        "font": str(font_path),
        "bold_font": str(bold_path),
    }
    output_sink.write_output(
        out_dir / "pipeline_summary.json", json.dumps(summary, indent=2) + "\n", keep_if_equal=True
    )
    return summary


# The conformance sweep's maximum length (`conform.SWEEP_MAX_LENGTH`), not one more. The walk's cost is its count of distinct raw windows, and every first-position window of a length-N text is distinct: the alphabet size to the Nth per configuration, each a full settlement, since the engine's trace memo is keyed on the raw slots. So each extra letter of depth multiplies the walk by the alphabet size. Over the whole alphabet, a full replay at maximum length 5 costs every configuration minutes even under the deep replay's memo ceiling (`make cycle-timings ARGS='--by-step'` reports it under `replay-deep`), and even narrowed to one family it would cost more than the conformance sweep run it lets the cycle skip. Checking past this depth is the job of the periodic deep sweep (`make conform-deep`), which settles every text it shapes.
REPLAY_MAX_LENGTH = conform.SWEEP_MAX_LENGTH
REPLAY_FORMAT = "ams-replay/1"
REPLAY_SUMMARY = "replay_summary.json"
# The pool unit a replay that walked any text records its walks' peaks under: its one crate process's peak over the walks it ran at once (`_record_replay_walk`). The replay-walk row of `make job-costs` holds them against `kernel_exec.REPLAY_PEAK_BYTES`.
REPLAY_POOL_UNIT = "replay-walk"
# The pool unit a bare run records its own process's peak footprint under (`full_run`), which the build-parent row of `make job-costs` reports without a constant.
PARENT_POOL_UNIT = "build-parent"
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


def full_run(
    *,
    started: float,
    kernel_threads: int | None = None,
    replay_threads: int | None = None,
    scratch_beside_default: int | None = None,
    fresh_tables: bool = False,
) -> None:
    """Run a bare `python -m engine.pipeline.run_build` once `run_build_gates.main` has parsed its command line: the Stage A capture, the build crate's build (`build_exec.ensure_built`, before any process the build fans out to, so its compile after an edit to that crate or the kernel it links runs beside none of them and fails before the tables are touched), `run_ligature_outgoing`, the deletion of the Stage A record immediately before the run's first write, the build's (`run_build_gates._retract_stage_a`), the build (`run`), which reuses the tables on disk instead of running the crate when the table-reuse record allows it and `fresh_tables` (`--fresh-tables`) does not ask for the crate (`build_tables`), the defect exit, the Manual-pin gate, the kern inventory's position check (`run_build_gates.kern_inventory_check_failure`), and the join of the table-only branch, then the record of this process's own peak footprint (`PARENT_POOL_UNIT`, one reading, `peak_rss.peak_footprint_self_bytes`), then the build gate, the Stage A record and the table-reuse record once that gate passes (`run_build_gates._settle_stage_a`, `settle_table_reuse`), the green record and the check line (timed from `started`). A run that goes red anywhere writes no table-reuse record, so the run after it, a fix's or a revert's, runs the crate. The build crate's refusal of its input or of one of its stages (`glyph_chain_exec.GlyphChainError`), of the compiled font read-back reads (`readback_exec.ReadbackRunError`), or of the kern inventory's input or witnesses (`kern_inventory.KernInventoryRefusal`, `kern_inventory.KernInventoryError`), is recorded red and exits with its class and message (`failure_text`), with no traceback; a binary that cannot answer at all (`glyph_chain_exec.GlyphChainAnswerError`, read-back's `build_exec.RunError`, `kern_inventory.KernInventoryRunError`, `kernel_exec.KernelRunError`) is no error of the sources, and propagates with its traceback for `run_build_gates.main` to record. The gates it calls are in engine/pipeline/run_build_gates.py, outside the tables' stamp, but this function stays here, inside it: `--gates-only` never runs it, so a build-side check added here must restamp the tables rather than earn a green without running."""
    from engine.pipeline import run_build_gates
    from engine.tools.artifact_cycle import (
        _defect_gate_failure,
        evaluate_run_build_gate,
        run_build_skip_files,
        run_build_skip_fingerprint,
    )
    from engine.tools.cycle_paths import BUILD_GREEN

    def run_build_key() -> str:
        return run_build_skip_fingerprint(REPO_ROOT)

    stage = fingerprint.stage_a(REPO_ROOT)
    inputs = tables_inputs()
    spec = load_default_spec()
    before = run_build_key()
    reuse = TableReuse(force=fresh_tables)
    build_exec.ensure_built()
    gates: TableGates | None = None
    defect_failure: str | None = None
    try:
        run_ligature_outgoing(spec)
        run_build_gates._retract_stage_a(OUT_DIR)
        console.phase("run_total")
        start = time.perf_counter()
        summary, gates = run(
            spec=spec,
            inputs=inputs,
            kernel_threads=kernel_threads,
            replay_threads=replay_threads,
            scratch_beside_default=scratch_beside_default,
            reuse=reuse,
        )
        console.timing("run_total", time.perf_counter() - start, rss_token(process_peak_rss_bytes()))
        console.say(json.dumps(summary, indent=2))
        defect_failure = _defect_gate_failure(summary)
        if defect_failure is not None:
            raise SystemExit(defect_failure)
        console.phase("run_manual_pin_gate")
        start = time.perf_counter()
        pin_gate = run_build_gates.run_manual_pin_gate(spec=spec)
        console.timing("run_manual_pin_gate", time.perf_counter() - start)
        console.say(json.dumps(pin_gate, indent=2))
        pin_failure = run_build_gates.manual_pin_gate_failure(pin_gate)
        if pin_failure is not None:
            raise SystemExit(f"{pin_failure}; see manual_pins_summary.json")
        console.phase("kern_inventory_check")
        start = time.perf_counter()
        inventory_failure = run_build_gates.kern_inventory_check_failure(OUT_DIR, inputs, spec)
        console.timing("kern_inventory_check", time.perf_counter() - start)
        if inventory_failure is not None:
            raise SystemExit(inventory_failure)
        gates.join()
    except (
        SystemExit,
        compile_exec.FontCompileError,
        font_intent.FontSourceError,
        readback.ReadbackError,
        readback_exec.ReadbackRunError,
        emit_gsub.EmitError,
        conform.WitnessError,
        glyph_chain_exec.GlyphChainError,
        kern_inventory.KernInventoryRefusal,
        kern_inventory.KernInventoryError,
    ) as error:
        red = gates.first_red() if gates is not None else None
        failure: BaseException = error if red is None else red
        run_build_gates._settle_green(BUILD_GREEN, before, False, run_build_key, "run_build")
        run_build_gates._record_cli_check(
            run_build_gates._failed_check("build", failure_text(failure)), started
        )
        if red is None and defect_failure is not None:
            raise SystemExit(f"{defect_failure}; see pipeline_summary.json")
        if isinstance(failure, SystemExit):
            raise failure
        raise SystemExit(failure_text(failure))
    finally:
        if gates is not None:
            gates.close()
    record_pool(
        PARENT_POOL_UNIT,
        width=1,
        worker_peaks={"parent": peak_footprint_self_bytes()},
        controller_peak_bytes=peak_rss_self_bytes(),
        worker_reading="footprint",
    )
    gate = evaluate_run_build_gate(summary, pin_gate)
    if gate.ok:
        run_build_gates._settle_stage_a(OUT_DIR, stage)
        settle_table_reuse(OUT_DIR, reuse, spec)
    run_build_gates._settle_green(
        BUILD_GREEN, before, gate.ok, run_build_key, "build", files_of=lambda: run_build_skip_files(REPO_ROOT)
    )
    run_build_gates._record_cli_check(gate, started)
    if not gate.ok:
        raise SystemExit(
            "; ".join(gate.failures) + "; see pipeline_summary.json and manual_pins_summary.json"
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


def kern_only_staging() -> Path:
    """The directory a `--kern-only` pass runs the glyph chain into, beside `OUT_DIR` (`kern_only_run` says why). A pass empties it first, and leaves what a failed chain wrote there, its read-back summary among them, until the next pass."""
    return OUT_DIR.with_name(OUT_DIR.name + "-kern-only")


def _publish_kern_only(staging: Path, summary: dict) -> dict:
    """Move what a passing kern-only glyph chain wrote under `staging` into `OUT_DIR`, and return the summary as published, which names Regular and Bold at their places there. When any file's bytes change, pipeline_summary.json is deleted first and written last, so a pass killed partway leaves no summary beside a font it does not describe, and the next cycle refuses the build as a gates-only rerun's base (`run_build_gates.gates_only_base`) and rebuilds. A file whose bytes are unchanged is left in place."""
    published = {**summary, "font": str(OUT_DIR / "Senior-Regular.otf")}
    if "bold_font" in summary:
        published["bold_font"] = str(OUT_DIR / BOLD_FONT)
    summary_path = OUT_DIR / "pipeline_summary.json"
    staged = sorted(path for path in staging.iterdir() if path.is_file() and path.name != summary_path.name)
    changed = [
        path
        for path in staged
        if not (OUT_DIR / path.name).is_file() or not filecmp.cmp(path, OUT_DIR / path.name, shallow=False)
    ]
    if changed:
        summary_path.unlink(missing_ok=True)
        for path in changed:
            output_sink.replace_output(OUT_DIR / path.name, source=path)
    output_sink.replace_output(summary_path, json.dumps(published, indent=2) + "\n", keep_if_equal=True)
    shutil.rmtree(staging, ignore_errors=True)
    return published


def kern_only_run(*, started: float) -> None:
    """Run `python -m engine.pipeline.run_build --kern-only`: recompile the font over the tables on disk after an edit that moved only runes' `kern` blocks or the font's non-Quikscript data (`artifact_cycle.kern_only_rebuild`, `fingerprint.font_data_lines`). A kern block reaches no table (the spec dump leaves it out), no settlement and no review unit, and the font data reaches only the glyphs and features no Quikscript text reaches, so this runs the glyph chain alone (`_run_glyph_chain`): the kern stage, the defect gates at the kerned offsets, the emission, the compile and read-back, which give `kern.tsv`, `kern-classes.json`, the glyph-facts sidecar (`glyph_facts.FILE_NAME`), `behavior_classes.json`, Senior-Regular.otf, Senior-Bold.otf and `pipeline_summary.json`. It builds no kern inventory: `kern-inventory.json` depends on no `kern` block (`kern_inventory`), and the staged publish moves only the files the chain wrote, so the build's inventory stays in place. The string replay, the witness stage, the shipped-order walk and the Manual-pin gate do not run: their summaries stand beside the new font. Once the refusals below have passed, the build crate's binary is built (`build_exec.ensure_built`) before the chain starts.

    It stands on the Stage A record, which it carries forward and never writes. It refuses unless the record under `OUT_DIR` matches the sources on disk before it reads anything else (`artifact_cycle.stage_a_current`): a run writes that record only once its gates pass, and every run that rewrites the gate summaries deletes it first, so a matching record shows that the Manual-pin summary beside it is a passing run's over these Stage A inputs. Without it that summary may be a red rerun's, and only a full build can say. It also reads the build a `--gates-only` pass reads and refuses the same way (`run_build_gates.gates_only_base`), and refuses when the Manual-pin summary does not read. The chain compiles the font whole, its layout among it, as a build's does.

    The glyph chain runs into `kern_only_staging()`, and its files replace the build's only once read-back has passed (`_publish_kern_only`). So a kern error, an emission or compile error, a read-back divergence, a sidecar that does not cover the font, or the build crate's refusal of a stage (`glyph_chain_exec.GlyphChainError`) or of the compiled font (`readback_exec.ReadbackRunError`) is recorded red, with a message and no traceback, and leaves `OUT_DIR` as it was: the prior font beside the summaries that describe it, and the Stage A record still matching, so the next cycle plans a kern-only rebuild again once the edit is fixed. Nothing the record vouches for changes: the font's `kern` lookup is outside Stage A, and the rest of the font comes from the same tables, runes and code. A Stage A input that moves while the pass runs may have reached the staged font, so the pass then publishes nothing and stops red. Once published, the gate is evaluated over the new summary and the standing Manual-pin summary; run_build's green is recorded only when no input but kern lines and font-data lines moved since the last green (`artifact_cycle.kern_only_rebuild`), and otherwise the pass says which input kept it from recording one. It lives here, inside the tables' stamp like `full_run`, because it writes build artifacts.
    """
    from engine.pipeline import run_build_gates
    from engine.tools.artifact_cycle import (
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

    stage = fingerprint.stage_a(REPO_ROOT)
    if fingerprint.read_stage_a(OUT_DIR) != stage:
        run_build_gates._exit_red(
            f"--kern-only carries the Stage A record under {OUT_DIR} forward, and that record is missing or names other sources than the ones on disk, so the Manual-pin summary beside it is not known to be a passing run's over these inputs; run a full build (`uv run python -m engine.pipeline.run_build`)",
            started,
        )
    inputs = tables_inputs()
    base = run_build_gates.gates_only_base(OUT_DIR, inputs)
    if isinstance(base, str):
        run_build_gates._exit_red(
            f"--kern-only recompiles the font over the build on disk, and refuses this one: {base}", started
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
        )
    spec = load_default_spec()
    before = run_build_key()
    record = read_green_record(BUILD_GREEN)
    current = run_build_skip_files(REPO_ROOT)
    build_exec.ensure_built()
    staging = kern_only_staging()
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True)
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
        )
    except (
        kern.KernError,
        kern.KernInternalError,
        emit_gpos.KernPlanError,
        compile_exec.FontCompileError,
        font_intent.FontSourceError,
        readback.ReadbackError,
        readback_exec.ReadbackRunError,
        emit_gsub.EmitError,
        glyph_chain_exec.GlyphChainError,
    ) as error:
        run_build_gates._exit_red(
            f"{failure_text(error)} (nothing under {OUT_DIR} changed; the chain's output is under {staging})",
            started,
            status="FAILED",
            key=before,
        )
    if fingerprint.stage_a(REPO_ROOT) != stage:
        run_build_gates._exit_red(
            f"a Stage A input changed while --kern-only ran, so the font under {staging} may not be the Stage A record's; nothing under {OUT_DIR} changed",
            started,
            status="FAILED",
            key=before,
        )
    summary = _publish_kern_only(staging, staged)
    console.timing("run_total", time.perf_counter() - start, rss_token(process_peak_rss_bytes()))
    console.say(json.dumps(summary, indent=2))
    gate = evaluate_run_build_gate(summary, prior_pins)
    run_build_gates._record_cli_check(gate, started)
    if not gate.ok:
        run_build_gates._settle_green(BUILD_GREEN, before, False, run_build_key, "run_build")
        raise SystemExit("; ".join(gate.failures) + "; see pipeline_summary.json")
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
    # The batch's large live heap is mostly acyclic, so the collector stays frozen and off; the glyph chain's cyclic garbage is the exception, which `run` frees with one collect (`_collect_glyph_chain`). A `--kern-only` pass makes none: it ends once it has published the chain's files, so a collect would only delay that.
    gc.freeze()
    gc.disable()
    run_build_gates._run_cli()


if __name__ == "__main__":
    cli()
