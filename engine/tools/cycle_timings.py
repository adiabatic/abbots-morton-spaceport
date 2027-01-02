"""Append-only telemetry for the repo's checks and the artifact cycle, recording what each check decided and what it cost, and the reporter that reads it back.

The journal is engine/out/cycle-timings.ndjson. It is gitignored with the rest of engine/out and the retention pass does not prune it, so each machine keeps its own history. It holds the three kinds of line below. An older journal also holds lines of the kind "pool", and fields these kinds do not carry, and the readers pass over both.

A "check" line records one evaluated check invocation: the check's name, the outcome (green, red, or skipped), the status string the evaluator printed, the failure messages the cycle adds to its summary, and the ids of the tests that failed. The artifact cycle tags each check it evaluates with its run id. The interactive entry points (engine.tools.engine_gate, engine.tools.make_test_gate, engine.tools.blood_check, the program's own `ams build`, `ams conform`, `ams replay` and `ams resettle`, which write their lines themselves (`engine/build-blood/journal.blood`), and the accepted snapshot's remake in engine.review.accept, whose line is `snapshot-remake`'s) record their checks with no run. The remake records its line whether `make review-snapshot-remake` ran it or a pass did, since a pass runs it before its own timings begin or, after its build, outside any step of them (`accept.record_remake`), and so does the install of a build's own snapshot that a pass runs in its place, whose line is `snapshot-install`'s (`accept.record_install`). Each invocation is recorded by one process: `ams build`, `ams conform` and make_test_gate, which a cycle spawns, record nothing when AMS_CYCLE_RUN (`CYCLE_RUN_ENV`) is set, and the cycle records their line instead, taking the program's from the `[check]` line the child prints (`console.CHECK`). A build with nothing to do is no check and records none. A check line carries its own host, cpu count, and power mode (`power_mode`, as a run line records it), because most check lines have no run line to take them from. The outcome is what the evaluator decided, never the process's return code, so a run that died before its evaluator and a run the evaluator failed can be told apart. A build that would not start, such as a `--kern-only` one over a build it cannot stand on, is red with the status `REFUSED_STATUS`, so a refusal stays apart from both, and one that found an input changed before it published anything, as well as a pass that found its build replaced, is red with `OVERTAKEN_STATUS`. A build's own check line also carries `lines`, the `[t]` lines a reader takes its figures from as the program wrote them, which `phases` reads into the entries of a step line's `inner`: the `kernel_build_tables` line with its record, and the `readback` line with the settlement lookup's figures, both described below. An older build's line holds those entries as `inner` instead. The check lines of `make test` (engine.tools.make_test_gate), `make test-engine` (engine.tools.engine_gate) and `make blood-check` (engine.tools.blood_check, whose line is `blood-check`'s) that ran their check, and those of a remake that reached its build of the program or saw the program fail and of an install that took a snapshot, also carry what the invocation wrote (`write_meter.Tally`): `written_bytes`, `written_basis` (`reaped` on Linux, `own` or `shared` on Darwin; the meter's docstring says what each counts), and in the shared basis `written_outsiders_bytes` and `written_outsiders_unread`. The `make-test` line a cycle records for make_test_gate carries none of them. A tally whose reading failed leaves the fields out and prints a `[warn]` line, and never fails the check. Each wrapper's docstring says what its tally spans.

A "step" line records one subprocess the cycle spawned: the driver's step name (build, gate:conform, land, ...), the argv, the return code, the wall seconds, and the step's peak RSS in bytes. The driver measures the peak as it reaps the child (`peak_rss.reap_usage`, whose `ru_maxrss` `peak_rss.maxrss_to_bytes` converts), and it is the largest of the child and its descendants. A step line from a metered pass also carries `written_bytes`, what the pass wrote from the step's spawn to its reap by the write meter (`write_meter`, read without the device at both ends), and `written_overlap`, the names of the steps whose windows overlapped it, empty for a window of its own. The build lane's steps run one after another, so a build step with no overlap reads its own writes, while a gate step, and a build step beside one, the corpus build among them, read the whole window's. A window that lost a reading, or whose figure fell to the device basis, carries neither field. On Linux a step line whose reap gave a rusage also carries `own_written_bytes`, what the step's child and the descendants it reaped wrote, from the rusage of the reap that gives the peak (`write_meter.reaped_bytes`), so a step beside another reads its own writes there and the window's in `written_bytes`; on Darwin no counter gives it, and the line carries the window alone. The line also carries every `[t] <label> <secs>s` phase line parsed from the child's captured output, so the per-configuration conform sweeps and the build's phases are kept even for steps whose output is not shown on the console. A phase line may end with a peak-RSS token `rss_gb=<n>` and a peak-footprint token `footprint_gb=<n>`, both in decimal GB, which are stored as `rss_gb` and `footprint_gb`. An older record's phase can hold a current-RSS figure too, `rss_now_gb`, which `--inner` prints. The build's `[t] kernel_build_tables` line ends with the table build's record (`BuildRecord` in `engine/build-blood/table_request.blood`) as `key=value` tokens, each stored under its key with the reader `TABLE_BUILD_TOKENS` names: the structure stamp (`structure`, by `BuildStamps.of` in `engine/build-blood/build_stamps.blood`, which hashes the kernel's code, which `code` covers too, beside what else the kernel reads apart from the runes' content and the classes' membership, so two builds with one `code` and different `structure`s differ in their spec), the digest of the code the table build runs (`code`, `driver` in `ams_program.record`, which an `ALPHABET` edit does not touch), the build's width (`width`), and the alphabet's rune count (`runes`), then with the `build-tables` process's own resident peak and peak footprint as `rss_gb` and `footprint_gb`. A build that reused the tables on disk instead of running the kernel ends the line with `reused=true` alone, stored as a boolean under `reused`, and carries no record and no peaks. The journal is per machine, so two builds in one machine's journal with the same code digest and width, one on each side of an alphabet change, measure that change's growth in the table build. The build's `[t] readback` line ends with the settlement lookup's size figures, each stored under its key with the reader `READBACK_TOKENS` names: HEAD's short commit id when the build ran (`commit`), the format-2 and format-3 subtable counts of the settlement lookup, its nested lookups included, whose sum is N (`settle_format2`, `settle_format3`), the GSUB's subtable-offset headroom as read-back reports it, read from the offsets as written in a repacked table and forecast in any other (`subtable_offset_headroom`, `gsub_offset_budget` in engine/build-blood/readback_budget.blood), the GSUB lookup count (`gsub_lookups`), the merged rule count (`settle_rules`), and the largest packed group's rule bytes (`largest_group_rule_bytes`). The figures are the ones `readback_summary.json` holds, and they do not depend on the machine. The `rss_gb` after them, like the ones on `[t] glyph_chain` and `[t] kern_inventory`, is the resident peak so far of the one `ams` process that runs the whole build (`engine/build-blood/run_build.blood`), so it only rises from one line to the next and is no phase's own; a line from a build that ran each phase in a process of its own holds that phase's peak alone. The build's `[t] replay_strings` line names the string replay's scope, `scope=full` when it walked every text and `scope=narrowed` when it walked only the texts of the changed runes, or none (`REPLAY_TOKENS`); older lines carry no such token, and their phase entries lack the key. A step line has a return code and no outcome, and no reader here derives an outcome from it. A skipped stage spawns nothing and so writes no step line; the run line's plan and gates blocks say which stages were skipped.

A "run" line is written when a cycle finishes, including an interrupted one. It carries the host, cpu count, power mode, start and finish stamps, total wall seconds, the cycle summary's exit, failures, gates, plan, and argv. The plan block names the width of each pooled step (`make_test_workers`, `contracts_workers` and `conform_jobs`), null for a step the pass skipped. The field `power_mode` holds the Mac's power mode as `pmset -g` states it: 0 for the normal mode, 1 for Low Power Mode, 2 for High Power Mode on a machine that has it, and null when it cannot be read, as on a machine without `pmset` or in a sandbox that blocks it. The function of the same name reads it once per process, when the process writes its first run or check line, so a pass's run line and its check lines record one reading. It is recorded because Low Power Mode slows every step, so timings taken in two modes do not compare; a step line takes its run line's. Older run and check lines lack the field.

A metered pass's run line also carries a `written` block, from the write meter's readings as the pass started and after every step had joined (`write_meter.delta`): `basis` (`own`, `shared` or `device`; the meter's docstring says what each means), `bytes` (the pass's writes, an upper bound in the shared basis and the device's in the device one), `diskio_bytes` (the coalition's `byteswritten`, which misses what the kernel flushes on its own), `outsiders_bytes` and `outsiders_unread` in the shared basis only, `review_server_bytes` (the review server's own writes over the pass, which `bytes` leaves out), `device_bytes` and `swap_bytes`, which `machine_wide` names as the whole machine's and neither of which is netted, `outputs`, what the writes that went through `output_sink`'s helper did over the pass, `class`, the pass's write class (`write_class`), null on a pass that ran the accepted snapshot's remake after its build or whose install there raised (`CycleTimings.unclass_writes`), and in the device basis the `warning` that says why. The `outputs` block sums the lines every process of the pass appended to the pass's counts file (`OUTPUT_COUNTS_ENV`, `sum_output_counts`): `files` and `bytes` written, `changed_bytes`, those written to outputs whose content changed, `kept_bytes`, those not written because an output came out the same, and `rewritten`, present only when there is one, the sorted names of the outputs held as a base and segments that a writer rewrote whole outside a fold or an alphabet change; every other write shows only in the step lines' `written_bytes`. A pass with no helper call has no `outputs` block. The counts file is removed when the run line is written, by the cycle when a pass ends without one, and by the next pass when the driver was killed outright (`artifact_cycle.sweep_run_dirs`). The block is null on a pass whose first or last reading failed, and older run lines lack it. Beside the block, the cycle's run line carries `alphabet`, the build's alphabet (`alphabet.ALPHABET`): `sha256`, a digest of its code points, and `codepoints`, how many it holds (`alphabet_record`). Older run lines lack it, and some carry a null one. It sits beside the block so that a pass whose first or last reading failed still records it, since `write_class` compares it with the one the latest pass on this host that finished ok records (`previous_pass_alphabet`) to find a letter batch. Each write class has a ceiling on each host (`PASS_WRITE_CEILING_BYTES`, `write_ceiling`), and a pass over its class's ceiling prints a `[warn]` line and a summary line and never fails.

The reporter is `make cycle-timings` (`uv run python -m engine.tools.cycle_timings`). It reads the lines that name the tree's programs (`of_these_programs`), and says how many runs and checks it leaves out because their lines name none. By default it shows recent runs with steps slowest first, a run's header with its power mode when it is not normal (`low power`, `high power`, or `power mode unread` for a null; `power_label`) and its `written=` bytes (and `basis=` when it is not `own`), and a step's row with its window's `written=`, marked `+` when another step overlapped it. `--inner` expands the phase lines. `--by-step` reports count, median, max, and latest seconds per step, host and power mode, beside the largest peak RSS and the median and largest bytes written, a step line's own (`own_written_bytes`) where it has them and its window otherwise; its `power` column names the mode, `unread` for a null and `unrecorded` for lines that lack the field, and it and `--critical-path` name above their tables the mode the machine is in now (`current_power_line`). `--writes` groups the metered run lines by host and write class, with each class's ceiling and how many runs went over it, and then the check lines that carry a written figure and are neither refused nor overtaken, by host and check (`render_writes`, `render_check_writes`). `--by-outcome` reports, per check, how many times it ran, how it came out, and which test ids it failed on. `--by-commit` lists the settlement lookup's figures from every build that recorded them, by commit (`readback_readings`, `render_by_commit`). `--critical-path` reports, per host, power mode, pool policy and pass shape, which step ended each finished pass and how long its lane ran past the other lane, computed from the step lines (`critical_path`). `--journal` reads another journal, such as journals from two machines concatenated.

The file, the module, and the `make cycle-timings` target keep the "cycle-timings" name although the cycle is not the only writer. The journal is per-machine and gitignored, so renaming the file would leave each machine's existing history behind.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import re
import socket
import statistics
import subprocess
import sys
import threading
import time
import uuid
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from engine.tools import write_meter
from engine.tools.console import INNER_LINE, fmt_bytes, warn
from engine.tools.peak_rss import format_gb

ROOT = Path(__file__).resolve().parents[2]
JOURNAL = ROOT / "engine" / "out" / "cycle-timings.ndjson"
# The field of a journal line that names the programs it was measured over, and what it holds.
PROGRAMS_LABEL = "programs"
PROGRAMS = "blood"
FORMAT = "ams-cycle-timings/2"
# The status of a check line for an invocation that refused before any gate ran, which a build and gate:conform's command record red, as the snapshot remake does for one that refused before it reached its build of the program or found the pass lock held (`accept.record_remake`). `render_by_step` leaves its seconds out and `render_check_writes` its written figure, because they measure no check.
REFUSED_STATUS = "REFUSED"
# The status of the red check line of a build of the font alone that published nothing because an input changed while it ran, and of a pass whose build another run replaced, or an edit left behind, before the pass read it. It says nothing against any content, so neither the pass nor the cycle that spawned it settles a green record on it, and `render_by_step` leaves its seconds out and `render_check_writes` its written figure.
OVERTAKEN_STATUS = "OVERTAKEN"
# The variable that tells a spawned check a cycle is recording its check line. The cycle sets it to its run id and every child inherits it; the entry points that check it import the name from here.
CYCLE_RUN_ENV = "AMS_CYCLE_RUN"
# The variable that names a pass's counts file to `output_sink`'s helper, and the outcomes its lines carry. They restate `output_sink.OUTPUT_COUNTS_ENV` and its outcomes, because this module must not import engine/pipeline (`alphabet_record` says why); engine/test_output_sink.py ties the two.
OUTPUT_COUNTS_ENV = "AMS_OUTPUT_COUNTS"
OUTPUT_OUTCOMES = ("changed", "written", "kept")
OUTPUT_REWRITTEN = "rewritten"
# The steps an older journal holds that a pass ran once every lane had joined, which `critical_path` leaves out.
AFTER_JOIN_STEPS = frozenset({"job-costs", "job-costs-diff"})
HEAVY_GATE_STEPS = frozenset({"gate:make-test", "gate:conform", "gate:engine-contracts"})
CRITICAL_PATH_SHAPE_STEPS = ("build", "corpus-build", "gate:make-test")
# One write ceiling a write class, in the order `write_class` tries the classes: a pass over its class's ceiling prints a warning and never fails, since bytes written cost wear and time and make no artifact wrong. None derives the ceiling from this host's journal (`write_ceiling`); a change that lowers a class's writes replaces its None with a number argued here from the readings after it.
PASS_WRITE_CEILING_BYTES: dict[str, int | None] = {
    "letter-batch": None,
    "full-replay": None,
    "narrowed": None,
    "kern-only": None,
    "corpus-only": None,
    "tests-only": None,
    "nothing": None,
}
CEILING_PASSES = 3
UNCLASSIFIED = "unclassified"
# The command that prints a Mac's power settings, its `powermode` line among them (`power_mode`), and how long `_pmset_text` and `_power_profile_text` wait for their commands.
PMSET = ("/usr/bin/pmset", "-g")
PMSET_TIMEOUT_S = 10.0
# The command that prints the power profile power-profiles-daemon holds on a Linux machine, and the power mode each profile is recorded as (`parse_power_profile`).
POWER_PROFILE = ("powerprofilesctl", "get")
POWER_PROFILE_MODES = {"balanced": 0, "power-saver": 1, "performance": 2}
# The name the reports give each power mode (`power_label`); a mode not named here prints as `powermode <n>`.
POWER_MODES = {0: "normal", 1: "low power", 2: "high power"}
_POWER_MODE_LINE = re.compile(r"^[ \t]*powermode[ \t]+(\d+)\b", re.MULTILINE)

_RSS_TOKEN = re.compile(r"\brss_gb=(\d+(?:\.\d+)?)")
_RSS_NOW_TOKEN = re.compile(r"\brss_now_gb=(\d+(?:\.\d+)?)")
_FOOTPRINT_TOKEN = re.compile(r"\bfootprint_gb=(\d+(?:\.\d+)?)")


def _replay_scope(value: str) -> str:
    if value not in ("full", "narrowed"):
        raise ValueError(f"not a replay scope: {value!r}")
    return value


def _true_or_false(value: str) -> bool:
    if value not in ("true", "false"):
        raise ValueError(f"neither true nor false: {value!r}")
    return value == "true"


TABLE_BUILD_TOKENS: dict[str, Callable[[str], object]] = {
    "structure": str,
    "code": str,
    "width": int,
    "runes": int,
    "reused": _true_or_false,
}

READBACK_TOKENS: dict[str, Callable[[str], object]] = {
    "commit": str,
    "settle_format2": int,
    "settle_format3": int,
    "subtable_offset_headroom": int,
    "gsub_lookups": int,
    "settle_rules": int,
    "largest_group_rule_bytes": int,
}
REPLAY_TOKENS: dict[str, Callable[[str], object]] = {"scope": _replay_scope}


def _windows_wrote(value: str) -> str:
    if value not in ("head", "segment", "base"):
        raise ValueError(f"not what a windows output writes: {value!r}")
    return value


def _windows_reason(value: str) -> str:
    if value not in ("first", "fold", "unusable"):
        raise ValueError(f"not a reason for a windows base: {value!r}")
    return value


# What a build's `[t] pack_windows[<config>]` line says a configuration's windows output wrote (`engine/build-blood/table_build.blood`), its rows' plain bytes beside the part's and the head file's packed bytes, its `[t] windows_plan` line how many configurations took each route, and its `[t] emitted_order[<config>]` line how many parts the walk merged.
WINDOWS_TOKENS: dict[str, Callable[[str], object]] = {
    "wrote": _windows_wrote,
    "reason": _windows_reason,
    "overrun": _true_or_false,
    "rows_written": int,
    "rows_bytes": int,
    "packed_bytes": int,
    "head_file_bytes": int,
    "segments": int,
    "segment_routes": int,
    "base_routes": int,
    "parts": int,
}
PHASE_TOKENS: dict[str, Callable[[str], object]] = {
    **TABLE_BUILD_TOKENS,
    **READBACK_TOKENS,
    **REPLAY_TOKENS,
    **WINDOWS_TOKENS,
}
READBACK_FIGURES = tuple(name for name in READBACK_TOKENS if name != "commit")

_JOURNAL_LOCK = threading.Lock()
_check_warn_state: list[bool] = [False]
# This process's power mode once `power_mode` has read it: empty until the first call, then the one reading every later call returns. engine/conftest.py pins it to null for every engine test, because reading it spawns a command.
_power_mode_read: list[int | None] = []
_POWER_MODE_LOCK = threading.Lock()


def _utc_stamp() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _command_text(argv: Sequence[str]) -> str | None:
    """Return what the command prints, or None when it is missing, fails, or does not finish within `PMSET_TIMEOUT_S`."""
    try:
        return subprocess.run(
            list(argv), capture_output=True, text=True, check=True, timeout=PMSET_TIMEOUT_S
        ).stdout
    except OSError, subprocess.SubprocessError:
        return None


def _pmset_text() -> str | None:
    """Return what `pmset -g` (`PMSET`) prints, or None when the command is missing, fails, or does not finish within `PMSET_TIMEOUT_S`, as on a machine without it or in a sandbox that blocks it."""
    return _command_text(PMSET)


def _power_profile_text() -> str | None:
    """Return what `powerprofilesctl get` (`POWER_PROFILE`) prints, or None when the command is missing, fails, or does not finish within `PMSET_TIMEOUT_S`, as on a Mac or on a Linux machine without power-profiles-daemon."""
    return _command_text(POWER_PROFILE)


def parse_power_mode(text: str | None) -> int | None:
    """Return the power mode a `pmset -g` text states on its `powermode` line: 0 for the normal mode, 1 for Low Power Mode, and 2 for High Power Mode on a machine that has it. The result is None when the text has no such line or the line's value is not a whole number. Only a line whose first word is `powermode` is read, so a `lowpowermode` line is not."""
    found = _POWER_MODE_LINE.search(text or "")
    return int(found.group(1)) if found else None


def parse_power_profile(text: str | None) -> int | None:
    """Return the power mode a `powerprofilesctl get` text stands for (`POWER_PROFILE_MODES`): 0 for `balanced`, 1 for `power-saver`, and 2 for `performance`, so a Linux machine's lines group with a Mac's in the same mode. The result is None when the text is not one of those profiles."""
    return POWER_PROFILE_MODES.get((text or "").strip())


def power_mode() -> int | None:
    """Return this machine's power mode, or None when it cannot be read: what `pmset -g` states on a Mac (`parse_power_mode` over `_pmset_text`), and otherwise the mode of the power profile a Linux machine holds (`parse_power_profile` over `_power_profile_text`). The second command runs only when the first gives no mode. The reading is taken once per process, at the first call, and every later call returns it, so a cycle pass's run line and its check lines record one mode and no line spawns a command of its own. Run lines and check lines record it as `power_mode`, because a low power mode slows every step and timings taken in two modes do not compare."""
    with _POWER_MODE_LOCK:
        if not _power_mode_read:
            mode = parse_power_mode(_pmset_text())
            if mode is None:
                mode = parse_power_profile(_power_profile_text())
            _power_mode_read.append(mode)
        return _power_mode_read[0]


def power_label(entry: Mapping) -> str:
    """Return the name a run or check line's power mode goes by in the reports: the mode's name in `POWER_MODES`, `powermode <n>` for a mode it does not name, `unread` for a line that records null, and `unrecorded` for a line without the field, which predates it. `--by-step` and `--critical-path` group by it, and the default view's run header prints it when it is not normal."""
    if "power_mode" not in entry:
        return "unrecorded"
    value = entry["power_mode"]
    if not isinstance(value, int) or isinstance(value, bool):
        return "unread"
    return POWER_MODES.get(value, f"powermode {value}")


def current_power_line() -> str:
    """Return the line `--by-step` and `--critical-path` print above their tables: the power mode this machine is in now (`power_mode`), since a finish time quoted from past timings reads the rows of that mode."""
    return f"This machine's power mode now: {power_label({'power_mode': power_mode()})}. A finish time quoted from past timings reads that mode's rows."


def _append_entry(path: Path, entry: dict) -> str | None:
    """Append one JSON line under the module-wide lock, and return None on success or the failure's repr when the journal cannot be written. The lock is module-wide because several writers can share the file in one process (a cycle's gate-pool threads, and the module-level `record_check`), and a per-instance lock would not serialize them against each other. A failure is returned, not raised, because an unwritable journal should never fail a caller; each caller warns once. The line names the programs it was measured over (`PROGRAMS`), since the peaks and seconds of other programs are not theirs."""
    line = json.dumps({**entry, PROGRAMS_LABEL: PROGRAMS})
    try:
        with _JOURNAL_LOCK:
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as handle:
                handle.write(line + "\n")
    except OSError as exc:
        return repr(exc)
    return None


@dataclass
class CheckResult:
    """What one evaluated check invocation decided, in the shape every evaluator returns and every writer records. `outcome` is green, red, or skipped, which a report can group on. `status` is the label the console and the cycle summary print for the same result ("green", a FAILED clause with the unexplained count, "FAILED (no conform_summary.json)"). Each evaluator words its own status, and that output must not change, so the two are separate fields and neither is derived from the other.

    `failures` is the text the cycle adds to its summary, and `failed_ids` is the failing test ids, which `--by-outcome` counts across invocations. `recordable` says whether this pass may write a green record; the caller reads it, and it is not written to the journal.
    """

    check: str
    outcome: str
    status: str
    failures: list[str]
    failed_ids: list[str]
    recordable: bool = False

    @property
    def ok(self) -> bool:
        return self.outcome == "green"


def record_check(
    result: CheckResult,
    *,
    run: str | None = None,
    argv: list[str] | None = None,
    elapsed_s: float | None = None,
    peak_rss_bytes: int | None = None,
    written: write_meter.WriteFigure | None = None,
    path: Path | None = None,
) -> None:
    """Append one kind:"check" line for an evaluated check invocation. `run` is the optional parent run id: the artifact cycle passes it through `CycleTimings.record_check`, and an interactive entry point passes nothing. `written` is what the invocation wrote by the write meter (`write_meter.Tally.figure`), which the wrappers of `make test`, `make test-engine` and `make blood-check` pass, and so does the snapshot remake: a figure with bytes puts them on the line as `written_bytes` with its basis as `written_basis`, and in the shared basis `written_outsiders_bytes` and `written_outsiders_unread` beside them; one without prints its warning as a `[warn]` line and puts nothing on the line.

    The host, cpu count, and power mode (`power_mode`) are read here because most check lines have no run line to take them from, and so parented and unparented lines can be compared directly. `recordable` is not written. `elapsed_s` is rounded to a tenth, as step lines are. Nothing here raises, because the callers are gate wrappers and the cycle's reporting path, where an unwritable journal should warn once and never fail a check that already has a result. `path` is resolved at call time, not bound as a default, so a test that patches `JOURNAL` redirects this write too.
    """
    journal = JOURNAL if path is None else path
    entry: dict = {
        "format": FORMAT,
        "kind": "check",
        "check": result.check,
        "outcome": result.outcome,
        "status": result.status,
        "failures": list(result.failures),
        "failed_ids": list(result.failed_ids),
        "host": socket.gethostname(),
        "cpu_count": os.cpu_count(),
        "power_mode": power_mode(),
        "finished_at": _utc_stamp(),
    }
    if run is not None:
        entry["run"] = run
    if argv is not None:
        entry["argv"] = list(argv)
    if elapsed_s is not None:
        entry["elapsed_s"] = round(float(elapsed_s), 1)
    if peak_rss_bytes is not None:
        entry["peak_rss_bytes"] = int(peak_rss_bytes)
    if written is not None:
        entry |= _written_fields(written)
    failure = _append_entry(journal, entry)
    if failure is not None and not _check_warn_state[0]:
        _check_warn_state[0] = True
        print(f"warning: failed to append to {journal}: {failure}", file=sys.stderr)


def _written_fields(figure: write_meter.WriteFigure) -> dict:
    """Return a check line's write fields from a tally's figure (`record_check`), or none for a figure without bytes, whose warning this prints."""
    if figure.bytes is None:
        if figure.warning is not None:
            warn(figure.warning)
        return {}
    fields: dict = {"written_bytes": int(figure.bytes), "written_basis": figure.basis}
    if figure.basis == "shared":
        fields["written_outsiders_bytes"] = figure.outsiders_bytes
        fields["written_outsiders_unread"] = figure.outsiders_unread
    return fields


def parse_inner_timings(text: str) -> list[dict]:
    """Return every `[t]` line in `text` as a phase entry: its label and seconds, the two RSS tokens and the peak-footprint token, and each `key=value` token `PHASE_TOKENS` names (the table build's record or its `reused` mark, the read-back's figures, the corpus build's units-pool and write widths, the string replay's scope, what the conformance sweep's fan-in held in shared memory, what each configuration's windows output wrote, how many configurations took each windows route, and how many parts each walk merged), read by that key's reader. A token whose value its reader rejects is left out, and every other part of the tail is dropped."""
    entries: list[dict] = []
    for match in INNER_LINE.finditer(text):
        entry: dict = {"label": match.group(1), "elapsed_s": float(match.group(2))}
        tail = match.group(3) or ""
        rss = _RSS_TOKEN.search(tail)
        if rss:
            entry["rss_gb"] = float(rss.group(1))
        now = _RSS_NOW_TOKEN.search(tail)
        if now:
            entry["rss_now_gb"] = float(now.group(1))
        footprint = _FOOTPRINT_TOKEN.search(tail)
        if footprint:
            entry["footprint_gb"] = float(footprint.group(1))
        for token in tail.split():
            key, separator, value = token.partition("=")
            read = PHASE_TOKENS.get(key) if separator else None
            if read is None:
                continue
            try:
                entry[key] = read(value)
            except ValueError:
                continue
        entries.append(entry)
    return entries


def phases(entry: Mapping) -> list[dict]:
    """Return the phase entries of a journal line: those of its `lines`, the `[t]` lines as the program wrote them, or, for a line of a step or of an older build, its `inner`."""
    lines = entry.get("lines")
    if isinstance(lines, list):
        return parse_inner_timings("\n".join(line for line in lines if isinstance(line, str)))
    return [item for item in entry.get("inner") or [] if isinstance(item, dict)]


def alphabet_record(codepoints: Iterable[int]) -> dict:
    """Return a run line's `alphabet` record for the build's alphabet (`alphabet.ALPHABET`, which the cycle passes in, since this module must not import engine/pipeline: both conftests import it, `engine/test_contracts_closure.py`): `sha256`, a digest of its code points as sorted four-digit hex joined by commas, and `codepoints`, how many there are."""
    ordered = sorted(set(codepoints))
    text = ",".join(f"{codepoint:04X}" for codepoint in ordered)
    return {"sha256": hashlib.sha256(text.encode()).hexdigest(), "codepoints": len(ordered)}


def _alphabet_digest(record: object) -> str | None:
    digest = record.get("sha256") if isinstance(record, Mapping) else None
    return digest if isinstance(digest, str) else None


def previous_pass_alphabet(host: str, runs: Iterable[Mapping]) -> Mapping | None:
    """Return the `alphabet` record of the latest run line in `runs`, in journal order, from `host` that finished `ok` and records an alphabet, or None when there is none. A pass that failed or was interrupted is passed over, because it can stop short of an alphabet change's work, and the pass that finishes that work is then classed against the alphabet from before the change."""
    previous: Mapping | None = None
    for run in runs:
        record = run.get("alphabet")
        if run.get("host") == host and run.get("exit") == "ok" and _alphabet_digest(record) is not None:
            previous = record
    return previous


def write_class(run: Mapping, steps: Iterable[Mapping], previous: Mapping | None = None) -> str | None:
    """Return the write class of one cycle pass, the first of `PASS_WRITE_CEILING_BYTES`'s classes that applies, from its run line, its step lines and `previous`, the `alphabet` record of this host's latest pass that finished ok (`previous_pass_alphabet`), or None when none does. A pass is checked against the class of change it is, because a pass writes in proportion to what it changes.

    `letter-batch` comes first: the run line's `alphabet` record (`alphabet_record`) and `previous` name different alphabets, as they do across an `ALPHABET` edit. The record is the build's alphabet as the pass found it. A pass without a record, or without a `previous`, takes its class from the rules below. The step lines' phase entries come next. `full-replay`: a `[t] replay_strings` line says the string replay walked every text (`scope=full`), as after a kernel or structure edit. `narrowed`: it walked only the changed runes' texts (`scope=narrowed`), as after a rune edit. The run line's plan block decides the rest. `kern-only`: a kern-only rebuild (`rerun_kern_only`). On a pass that skipped the build, `corpus-only` when the corpus moved (a corpus build or an assets refresh), `tests-only` when the only heavy work was a test gate (`HEAVY_GATE_STEPS`), and `nothing` when no heavy gate ran either (gate:js runs on every pass). None: a run line without a plan block, or a pass that is no letter batch and ran a build whose lines name no replay scope, because it stopped before the replay or predates the token.
    """
    current = _alphabet_digest(run.get("alphabet"))
    if current is not None and _alphabet_digest(previous) not in (None, current):
        return "letter-batch"
    names: set[object] = set()
    scopes: set[object] = set()
    for step in steps:
        names.add(step.get("name"))
        for item in step.get("inner") or ():
            if isinstance(item, Mapping) and item.get("label") == "replay_strings":
                scopes.add(item.get("scope"))
    if "full" in scopes:
        return "full-replay"
    if "narrowed" in scopes:
        return "narrowed"
    plan = run.get("plan")
    if not isinstance(plan, Mapping):
        return None
    if plan.get("rerun_kern_only") is True:
        return "kern-only"
    if plan.get("skip_run_build") is not True:
        return None
    if plan.get("skip_corpus") is False or plan.get("refresh_assets") is True:
        return "corpus-only"
    if names & HEAVY_GATE_STEPS:
        return "tests-only"
    return "nothing"


def _metered(block: Mapping) -> bool:
    """Return whether a `written` block holds the pass's own figure: a byte count in the own or shared basis. A device-basis figure is the whole machine's."""
    value = block.get("bytes")
    return block.get("basis") in ("own", "shared") and isinstance(value, int) and not isinstance(value, bool)


def write_ceiling(write_class_name: str | None, host: str, runs: Iterable[Mapping]) -> int | None:
    """Return the write ceiling of one class on one host, or None when it has none: the class's `PASS_WRITE_CEILING_BYTES` entry when that is a number, and otherwise the highest of this host's first `CEILING_PASSES` metered passes of the class plus a quarter, from `runs` in journal order. A metered pass is a run line that finished `ok` and whose `written` block holds the pass's own figure (`_metered`), so an interrupted or failed pass, which stopped short of its class's work, and a device-basis figure set no ceiling. A class with fewer such passes has no ceiling yet, and so has no class."""
    if write_class_name not in PASS_WRITE_CEILING_BYTES:
        return None
    fixed = PASS_WRITE_CEILING_BYTES[write_class_name]
    if fixed is not None:
        return fixed
    readings: list[int] = []
    for run in runs:
        block = run.get("written")
        if (
            run.get("host") != host
            or run.get("exit") != "ok"
            or not isinstance(block, Mapping)
            or block.get("class") != write_class_name
            or not _metered(block)
        ):
            continue
        readings.append(block["bytes"])
        if len(readings) == CEILING_PASSES:
            highest = max(readings)
            return highest + highest // 4
    return None


@dataclass(frozen=True)
class PassWrites:
    """What the write meter read over one cycle pass: the run line's `written` block, None when the pass's first or last reading failed; the pass's write class (`write_class`), None when no class applies; and that class's ceiling on this host (`write_ceiling`), None when it has none yet."""

    block: dict | None
    write_class: str | None
    ceiling: int | None

    @property
    def over(self) -> bool:
        """Return whether the pass wrote more than its class's ceiling. A device-basis figure is the whole machine's, so it is never held against a ceiling."""
        if self.ceiling is None or self.block is None or not _metered(self.block):
            return False
        return self.block["bytes"] > self.ceiling


@dataclass(eq=False)
class _Window:
    """One step's write-meter window, open from the step's spawn to its reap: the reading at its spawn, None until it is taken or when it failed, and the names of the steps whose windows overlapped it."""

    name: str
    reading: write_meter.WriteReading | None = None
    overlap: set[str] = field(default_factory=set)


def sum_output_counts(path: Path) -> dict | None:
    """Return the `outputs` block summed from the counts file at `path`, each line `<outcome>\\t<bytes>` as `output_sink` appends it, or None when the file is missing, cannot be read or holds no line, since a counts file never fails the pass. A line in another shape, such as one torn by a process killed mid-append, is skipped. A `rewritten\\t<output>` line names an output held as a base and segments that a writer rewrote whole outside a fold or an alphabet change; the block lists those names, sorted, as `rewritten`, and leaves the key out when there are none."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return None
    sums = dict.fromkeys(OUTPUT_OUTCOMES, 0)
    counts = dict.fromkeys(OUTPUT_OUTCOMES, 0)
    rewritten: set[str] = set()
    for line in text.splitlines():
        outcome, _, size = line.partition("\t")
        if outcome in sums and size.isdigit():
            sums[outcome] += int(size)
            counts[outcome] += 1
        elif outcome == OUTPUT_REWRITTEN and size:
            rewritten.add(size)
    if not any(counts.values()) and not rewritten:
        return None
    block: dict = {
        "files": counts["changed"] + counts["written"],
        "bytes": sums["changed"] + sums["written"],
        "changed_bytes": sums["changed"],
        "kept_bytes": sums["kept"],
    }
    if rewritten:
        block["rewritten"] = sorted(rewritten)
    return block


def _written_block(
    change: write_meter.WriteDelta, write_class_name: str | None, outputs: dict | None = None
) -> dict:
    """Return a run line's `written` block from the write meter's delta over the pass and the `outputs` block summed from the pass's counts file (`sum_output_counts`), left out when None. The module docstring lists its fields."""
    block: dict = {"basis": change.basis, "bytes": change.bytes, "diskio_bytes": change.diskio_bytes}
    if change.basis == "shared":
        block["outsiders_bytes"] = change.outsiders_bytes
        block["outsiders_unread"] = change.outsiders_unread
    block["review_server_bytes"] = change.named_bytes
    block["device_bytes"] = change.device_bytes
    block["swap_bytes"] = change.swap_bytes
    block["machine_wide"] = ["device_bytes", "swap_bytes"]
    if outputs is not None:
        block["outputs"] = outputs
    block["class"] = write_class_name
    if change.warning is not None:
        block["warning"] = change.warning
    return block


class CycleTimings:
    """The journal writer for one cycle run. `wrap_spawn` wraps the driver's spawn callable so each subprocess that ran records a step line when it completes; `record_check` records a check result under this run; `finish` records the run line from the built cycle summary. Appends are serialized by the module lock, because the gate tasks spawn from pool threads, and an unwritable journal warns once and never fails the cycle. Any other keyword argument a caller passes to a spawn, such as a per-child environment, is passed through unchanged.

    `alphabet`, when given, is the build's alphabet, which `finish` records on the run line as its `alphabet` record (`alphabet_record`); the cycle passes `alphabet.ALPHABET`.

    `output_counts` is this pass's counts file, None until `open_output_counts` creates it, empty and named for the run, in the directory the cycle gives (its `cycle_paths.CYCLE_VAR`). The cycle names it in `OUTPUT_COUNTS_ENV` for every child; `finish` sums it into the `written` block's `outputs` (`sum_output_counts`) and removes it, and `drop_output_counts` removes it when a pass ends without a run line. A driver killed outright removes neither, so the next pass's sweep deletes every counts file under that directory before it opens its own (`artifact_cycle.sweep_run_dirs`).

    `meter`, when given, takes one write-meter reading (`write_meter.read`, with the review server's pid named) and is called with whether to read the device: once here, as the pass starts, without the device at each step's spawn and reap, and with it in `finish`, after every step has joined. `wrap_spawn` sets each window's figure on the step's result as `written_bytes`, with the sorted names of the steps whose windows overlapped it as `written_overlap`, where `record_step` and the driver's summary table read them. The open windows are tracked across threads, because the gate pool's steps run beside the build lane's. A reading never fails the pass: one that raises is dropped and the first such raise prints a `[warn]` line, so a window that lost a reading has no figure and a pass that lost its first or last reading has no `written` block.
    """

    def __init__(
        self,
        path: Path,
        meter: Callable[[bool], write_meter.WriteReading] | None = None,
        alphabet: Iterable[int] | None = None,
    ) -> None:
        self.path = path
        self._alphabet = None if alphabet is None else tuple(alphabet)
        self.run_id = uuid.uuid4().hex[:12]
        self.output_counts: Path | None = None
        self.host = socket.gethostname()
        self.started_at = _utc_stamp()
        self._t0 = time.perf_counter()
        self._warned = False
        self._meter = meter
        self._meter_lock = threading.Lock()
        self._windows: list[_Window] = []
        self._meter_warned: set[str] = set()
        self._steps: list[dict] = []
        self._unclassed = False
        self._start = self._read(device=True)

    def wrap_spawn(self, spawn):
        def timed(name, argv, *, emit, registry, stream, **passthrough):
            window = self._open_window(name)
            try:
                result = spawn(name, argv, emit=emit, registry=registry, stream=stream, **passthrough)
            except BaseException:
                self._drop_window(window)
                raise
            figure = self._close_window(window)
            if result.returncode == 130 and result.elapsed == 0.0:
                return result
            if figure is not None:
                result.written_bytes, result.written_overlap = figure
            self.record_step(result, argv)
            return result

        return timed

    def record_step(self, result, argv: list[str]) -> None:
        entry = {
            "format": FORMAT,
            "kind": "step",
            "run": self.run_id,
            "host": self.host,
            "name": result.name,
            "argv": list(argv),
            "rc": result.returncode,
            "elapsed_s": round(result.elapsed, 1),
            "finished_at": _utc_stamp(),
        }
        peak = getattr(result, "peak_rss_bytes", None)
        if peak is not None:
            entry["peak_rss_bytes"] = int(peak)
        written = getattr(result, "written_bytes", None)
        if written is not None:
            entry["written_bytes"] = int(written)
            entry["written_overlap"] = list(getattr(result, "written_overlap", ()))
        own = getattr(result, "own_written_bytes", None)
        if own is not None:
            entry["own_written_bytes"] = int(own)
        inner = parse_inner_timings(result.stdout + "\n" + result.stderr)
        if inner:
            entry["inner"] = inner
        self._steps.append(entry)
        self._append(entry)

    def record_check(self, result: CheckResult, **kw) -> None:
        """Record a check line tagged with this run. The cycle records every check it evaluates, including checks whose work a child process did, because a child the cycle spawned records nothing when CYCLE_RUN_ENV is set; one line per invocation keeps the `--by-outcome` counts accurate."""
        record_check(result, run=self.run_id, path=self.path, **kw)

    def finish(self, summary: dict) -> PassWrites | None:
        """Record the run line from the built cycle summary, with the pass's `alphabet` record when an alphabet is named and its `written` block when a meter is set, and return what the meter read, or None without a meter. The block is null when the pass's first or last reading failed. A figure that fell to the device basis prints its reason as a `[warn]` line, and so does a pass over its class's ceiling."""
        alphabet = None if self._alphabet is None else alphabet_record(self._alphabet)
        outputs = None if self.output_counts is None else sum_output_counts(self.output_counts)
        self.drop_output_counts()
        writes = self._pass_writes(summary.get("plan"), alphabet, outputs)
        self._append(
            {
                "format": FORMAT,
                "kind": "run",
                "run": self.run_id,
                "host": self.host,
                "cpu_count": os.cpu_count(),
                "power_mode": power_mode(),
                "started_at": self.started_at,
                "finished_at": _utc_stamp(),
                "wall_s": round(time.perf_counter() - self._t0, 1),
                "exit": summary.get("exit"),
                "interrupted": summary.get("interrupted"),
                "failures": summary.get("failures"),
                "gates": summary.get("gates"),
                "plan": summary.get("plan"),
                "argv": summary.get("argv"),
                "written": None if writes is None else writes.block,
                "alphabet": alphabet,
            }
        )
        return writes

    def unclass_writes(self) -> None:
        """Give this pass no write class, so its run line's `written` block has a null `class`, the pass sets no class's ceiling and none warns over it: the cycle calls it for a pass that ran the accepted snapshot's remake after its build, whose writes are the remake's more than the pass's, or whose install there raised, which may have stopped in the remake (`artifact_cycle._run_cycle`)."""
        self._unclassed = True

    def open_output_counts(self, directory: Path) -> Path:
        """Create this pass's counts file in `directory`, empty, and return its path, which the cycle names in `OUTPUT_COUNTS_ENV`. `output_sink` appends to it and never creates it."""
        directory.mkdir(parents=True, exist_ok=True)
        self.output_counts = directory / f"output-counts-{self.run_id}.tsv"
        self.output_counts.write_bytes(b"")
        return self.output_counts

    def drop_output_counts(self) -> None:
        if self.output_counts is not None:
            with contextlib.suppress(OSError):
                self.output_counts.unlink(missing_ok=True)

    def _pass_writes(self, plan: object, alphabet: dict | None, outputs: dict | None) -> PassWrites | None:
        if self._meter is None:
            return None
        end = self._read(device=True)
        runs: list[dict] | None
        try:
            runs = [run for run in load_runs(self.path) if of_these_programs(run)]
        except (OSError, ValueError) as exc:
            warn(
                f"write meter: the journal could not be read for the previous pass's alphabet and the class's ceiling ({exc!r})"
            )
            runs = None
        previous = None if runs is None else previous_pass_alphabet(self.host, runs)
        write_class_name = (
            None
            if self._unclassed
            else write_class({"plan": plan, "alphabet": alphabet}, self._steps, previous)
        )
        if self._start is None or end is None:
            warn("write meter: the pass's first or last reading failed, so its run line has no written block")
            return PassWrites(None, write_class_name, None)
        change = write_meter.delta(self._start, end)
        if change.warning is not None:
            warn(change.warning)
        ceiling = None if runs is None else write_ceiling(write_class_name, self.host, runs)
        writes = PassWrites(_written_block(change, write_class_name, outputs), write_class_name, ceiling)
        if writes.over:
            warn(
                f"this pass wrote {fmt_bytes(change.bytes)}, over the {write_class_name} class's write ceiling of {fmt_bytes(ceiling)}; make cycle-timings ARGS='--writes' lists the class's passes"
            )
        return writes

    def _read(self, device: bool) -> write_meter.WriteReading | None:
        """Take one write-meter reading, or return None when there is no meter or the reading raised. The catch is broad because a fault in the meter, which reads a private kernel interface, must never fail the pass it measures; the first raise in a pass prints a `[warn]` line."""
        if self._meter is None:
            return None
        try:
            return self._meter(device)
        except Exception as exc:
            self._warn_once(
                "raised", f"write meter: a reading raised {exc!r}, so the windows it falls in have no figure"
            )
            return None

    def _warn_once(self, key: str, text: str) -> None:
        with self._meter_lock:
            if key in self._meter_warned:
                return
            self._meter_warned.add(key)
        warn(text)

    def _open_window(self, name: str) -> _Window | None:
        if self._meter is None:
            return None
        window = _Window(name)
        with self._meter_lock:
            for other in self._windows:
                other.overlap.add(name)
                window.overlap.add(other.name)
            self._windows.append(window)
        window.reading = self._read(device=False)
        return window

    def _drop_window(self, window: _Window | None) -> None:
        if window is not None:
            with self._meter_lock:
                self._windows.remove(window)

    def _close_window(self, window: _Window | None) -> tuple[int, tuple[str, ...]] | None:
        """Read the meter at a step's reap, stop tracking its window, and return the bytes written over the window with the names of the steps whose windows overlapped it. A window is tracked from before its first reading to after its last, so the overlap names every step that could have written inside it. The result is None when either reading is missing or the pair fell to the device basis, which a reading without the device leaves without a figure; the first such fall in a pass prints its reason as a `[warn]` line."""
        if window is None:
            return None
        later = self._read(device=False)
        self._drop_window(window)
        if window.reading is None or later is None:
            return None
        change = write_meter.delta(window.reading, later)
        if change.warning is not None:
            self._warn_once("window", change.warning)
        if change.bytes is None:
            return None
        return change.bytes, tuple(sorted(window.overlap))

    def _append(self, entry: dict) -> None:
        failure = _append_entry(self.path, entry)
        if failure is not None and not self._warned:
            self._warned = True
            print(f"warning: failed to append to {self.path}: {failure}", file=sys.stderr)


def load_journal(path: Path) -> tuple[dict[str, dict], dict[str, list[dict]], list[str]]:
    """Return the run lines by run id, the step lines by run id, and the run ids in first-seen order. Only "run" and "step" lines are read. Check lines are skipped even when they name a run, because a check is not a subprocess, its seconds may duplicate a step line's, and it must not create a run entry; `load_checks` reads them. Malformed lines are skipped, because concurrent writers can leave a torn line and one bad line must not make the history unreadable."""
    runs: dict[str, dict] = {}
    steps: dict[str, list[dict]] = {}
    order: list[str] = []
    if not path.exists():
        return runs, steps, order
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if not isinstance(entry, dict) or entry.get("kind") not in ("run", "step"):
            continue
        run_id = entry.get("run")
        if not isinstance(run_id, str):
            continue
        if run_id not in steps:
            steps[run_id] = []
            order.append(run_id)
        if entry.get("kind") == "run":
            runs[run_id] = entry
        else:
            steps[run_id].append(entry)
    return runs, steps, order


def load_runs(path: Path) -> list[dict]:
    """Return every kind:"run" line in the journal in file order. The cycle reads it at the end of every pass for its class's ceiling, so it streams the file and parses only the lines that can be run lines, leaving the step lines, the bulk of the journal, unparsed. Malformed lines are skipped, and a missing journal reads as no runs."""
    runs: list[dict] = []
    if not path.exists():
        return runs
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            if '"kind": "run"' not in line:
                continue
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if isinstance(entry, dict) and entry.get("kind") == "run":
                runs.append(entry)
    return runs


def load_checks(path: Path) -> list[dict]:
    """Return every kind:"check" line in the journal in file order, with or without a run. Malformed lines are skipped, and a missing journal reads as no checks."""
    records: list[dict] = []
    if not path.exists():
        return records
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if isinstance(entry, dict) and entry.get("kind") == "check":
            records.append(entry)
    return records


def of_these_programs(entry: Mapping) -> bool:
    """Whether a journal line was measured over the tree's programs, which it then names (`_append_entry`). A line that names none was measured over other programs, whose peaks and seconds are not these programs', so no reader counts it."""
    return entry.get(PROGRAMS_LABEL) == PROGRAMS


def _seconds(value) -> float:
    return float(value) if isinstance(value, int | float) else 0.0


def _rss_suffix(entry: dict, key: str = "peak_rss_bytes") -> str:
    value = entry.get(key)
    return f"  rss={format_gb(value)}GB" if isinstance(value, int | float) else ""


def _bytes_token(value: int) -> str:
    return fmt_bytes(value).replace(" ", "")


def _written_suffix(step: dict) -> str:
    """Return a step row's `written=` token, marked `+` when another step's window overlapped the step's, or nothing for a step line without a window."""
    value = step.get("written_bytes")
    if not isinstance(value, int):
        return ""
    return f"  written={_bytes_token(value)}{'+' if step.get('written_overlap') else ''}"


def _written_bits(run: dict) -> list[str]:
    """Return a run header's `written=` token, with the basis beside it when it is not `own`, or nothing for a run line without a `written` block, which predates the meter or lost a reading."""
    block = run.get("written")
    if not isinstance(block, dict):
        return []
    value = block.get("bytes")
    bits = [f"written={_bytes_token(value) if isinstance(value, int) else '?'}"]
    if block.get("basis") != "own":
        bits.append(f"basis={block.get('basis', '?')}")
    return bits


def _power_bits(run: dict) -> list[str]:
    """Return a run header's power-mode token (`power_label`): the mode's name when the pass ran in a mode other than normal, `power mode unread` when the line records null, and nothing for a normal pass or a run line that predates the field."""
    label = power_label(run)
    if label in ("normal", "unrecorded"):
        return []
    return ["power mode unread" if label == "unread" else label]


def render_runs(
    runs: dict[str, dict],
    steps: dict[str, list[dict]],
    order: list[str],
    limit: int,
    inner: bool,
) -> list[str]:
    lines: list[str] = []
    for run_id in order[-limit:]:
        run = runs.get(run_id)
        step_list = steps.get(run_id, [])
        if run is None:
            last_seen = step_list[-1].get("finished_at", "?") if step_list else "?"
            host = step_list[0].get("host", "?") if step_list else "?"
            lines.append(f"\n{last_seen}  host={host}  (no run record — killed before the summary landed)")
        else:
            bits = [
                str(run.get("started_at", "?")),
                f"host={run.get('host', '?')}",
                f"cpus={run.get('cpu_count', '?')}",
            ]
            bits += _power_bits(run)
            bits += [
                f"wall={_seconds(run.get('wall_s')):.1f}s",
                f"exit={run.get('exit', '?')}",
                *_written_bits(run),
            ]
            lines.append("\n" + "  ".join(bits))
        for step in sorted(step_list, key=lambda entry: -_seconds(entry.get("elapsed_s"))):
            rc = step.get("rc")
            suffix = "" if rc == 0 else f"  (rc {rc})"
            lines.append(
                f"  {_seconds(step.get('elapsed_s')):>8.1f}s  {step.get('name', '?')}{_rss_suffix(step)}{_written_suffix(step)}{suffix}"
            )
            if inner:
                for item in step.get("inner", []):
                    rss = item.get("rss_gb")
                    now = item.get("rss_now_gb")
                    inner_suffix = f"  rss={rss:.2f}GB" if isinstance(rss, int | float) else ""
                    inner_suffix += f"  now={now:.2f}GB" if isinstance(now, int | float) else ""
                    footprint = item.get("footprint_gb")
                    inner_suffix += (
                        f"  footprint={footprint:.2f}GB" if isinstance(footprint, int | float) else ""
                    )
                    inner_suffix += f"  jobs={item['jobs']}" if isinstance(item.get("jobs"), int) else ""
                    lines.append(
                        f"  {_seconds(item.get('elapsed_s')):>10.1f}s    {item.get('label', '?')}{inner_suffix}"
                    )
        if not step_list:
            lines.append("  (no steps spawned — everything skipped)")
    return lines


def render_by_step(
    runs: dict[str, dict], steps: dict[str, list[dict]], order: list[str], checks: list[dict]
) -> list[str]:
    """Return the count, median, max, and latest seconds per step, host, and power mode, over the cycle's step lines plus every check line recorded outside a cycle, with the largest peak RSS and the median and largest bytes written (`written`, `maxwritten`) of the step lines that recorded them. A step line's figure is its own writes where it has them (`own_written_bytes`, on Linux) and its write-meter window otherwise, so a step's row can mix the two: on Linux the own figure keeps writes a truncation cancelled, which a window's ledger takes off. A window is the pass's writes from the step's spawn to its reap, so one that another step overlapped holds that step's writes too, which the step's own figure leaves out. A check line with a run is left out, because the same run's step line already counts its seconds. A skipped check has no seconds and is left out too, so it does not pull a median toward zero, and so is a refused one (`REFUSED_STATUS`) or an overtaken one (`OVERTAKEN_STATUS`), whose seconds measure no check.

    A check line gets its own row, named `check:<name>`, because a check run alone on the machine and the same work run beside a whole cycle pass are different measurements. The prefix also keeps the check `build` apart from the step `build`. That check is recorded both for a full build by hand and for a seconds-long one of the font alone, and in the step's row it would make `latest` report the kern-only rebuild as the most recent cost of a full build.

    The `power` column beside the host keeps each power mode's timings in rows of their own (`power_label`), because Low Power Mode slows every step and a median over two modes measures neither. A step line takes its run line's mode, so the steps of a pass that left no run line group as `unrecorded` with the lines that predate the field, and a check line carries its own.
    """
    buckets: dict[tuple[str, str, str], list[float]] = {}
    rss_peaks: dict[tuple[str, str, str], list[float]] = {}
    windows: dict[tuple[str, str, str], list[int]] = {}
    for run_id in order:
        power = power_label(runs.get(run_id, {}))
        for step in steps.get(run_id, []):
            key = (str(step.get("name", "?")), str(step.get("host", "?")), power)
            buckets.setdefault(key, []).append(_seconds(step.get("elapsed_s")))
            peak = step.get("peak_rss_bytes")
            if isinstance(peak, int | float):
                rss_peaks.setdefault(key, []).append(float(peak))
            own = step.get("own_written_bytes")
            written = own if isinstance(own, int) else step.get("written_bytes")
            if isinstance(written, int):
                windows.setdefault(key, []).append(written)
    for check in checks:
        elapsed = check.get("elapsed_s")
        if (
            check.get("run") is not None
            or not isinstance(elapsed, int | float)
            or check.get("status") in (REFUSED_STATUS, OVERTAKEN_STATUS)
        ):
            continue
        key = (f"check:{check.get('check', '?')}", str(check.get("host", "?")), power_label(check))
        buckets.setdefault(key, []).append(float(elapsed))
        peak = check.get("peak_rss_bytes")
        if isinstance(peak, int | float):
            rss_peaks.setdefault(key, []).append(float(peak))
    rows = [
        (name, host, power, len(values), statistics.median(values), max(values), values[-1])
        for (name, host, power), values in buckets.items()
    ]
    rows.sort(key=lambda row: (-row[4], row[0], row[1], row[2]))
    name_width = max([len(row[0]) for row in rows] + [len("step")])
    host_width = max([len(row[1]) for row in rows] + [len("host")])
    power_width = max([len(row[2]) for row in rows] + [len("power")])
    lines = [
        f"\n{'step':<{name_width}}  {'host':<{host_width}}  {'power':<{power_width}}  {'runs':>4}  {'median':>8}  {'max':>8}  {'latest':>8}  {'maxrss':>8}  {'written':>9}  {'maxwritten':>10}"
    ]
    for name, host, power, count, median, peak, latest in rows:
        recorded = rss_peaks.get((name, host, power))
        maxrss = f"{format_gb(max(recorded))}GB" if recorded else ""
        window = windows.get((name, host, power))
        written = _bytes_token(int(statistics.median(window))) if window else ""
        maxwritten = _bytes_token(max(window)) if window else ""
        lines.append(
            f"{name:<{name_width}}  {host:<{host_width}}  {power:<{power_width}}  {count:>4}  {median:>7.1f}s  {peak:>7.1f}s  {latest:>7.1f}s  {maxrss:>8}  {written:>9}  {maxwritten:>10}".rstrip()
        )
    return lines


def render_by_outcome(checks: list[dict]) -> list[str]:
    """Return, per check, the number of invocations, the green, red, and skipped counts, and the test ids it failed on, across every host and with or without a parent run. This shows whether a check ever fails and which tests fail, so a suite's cost can be weighed against the failures it has found. Failed ids are ordered by how often each failed, ties by id. Checks are ordered by name, so rows stay in place as check lines are added.

    Check lines with a run are counted here, unlike in `--by-step`, because a check's outcome is recorded nowhere else; only the seconds duplicate a step line. A check line without an `outcome` key carries it under `verdict`, the key older journals use, and is counted from that.
    """
    counts: dict[str, dict[str, int]] = {}
    totals: dict[str, int] = {}
    histograms: dict[str, dict[str, int]] = {}
    for entry in checks:
        name = str(entry.get("check", "?"))
        tally = counts.setdefault(name, {"green": 0, "red": 0, "skipped": 0})
        totals[name] = totals.get(name, 0) + 1
        outcome = entry.get("outcome")
        if isinstance(outcome, str) and outcome in tally:
            tally[outcome] += 1
        histogram = histograms.setdefault(name, {})
        for test_id in entry.get("failed_ids") or []:
            histogram[str(test_id)] = histogram.get(str(test_id), 0) + 1
    name_width = max([len(name) for name in counts] + [len("check")])
    lines = [f"\n{'check':<{name_width}}  {'runs':>4}  {'green':>5}  {'red':>5}  {'skipped':>7}"]
    for name in sorted(counts):
        tally = counts[name]
        lines.append(
            f"{name:<{name_width}}  {totals[name]:>4}  {tally['green']:>5}  {tally['red']:>5}  {tally['skipped']:>7}"
        )
        failures = sorted(histograms[name].items(), key=lambda item: (-item[1], item[0]))
        for test_id, count in failures:
            lines.append(f"{'':<{name_width}}  {count:>4}  {test_id}")
    return lines


def _stamp_seconds(value) -> float | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value).timestamp()
    except ValueError:
        return None


def critical_path(run: dict, steps: list[dict]) -> dict | None:
    """Return which step ended one cycle pass, computed from its step lines alone, so it covers a run line whose plan block lacks the pool widths too. A step's end is its `finished_at` less the run's `started_at`, and its start is that end less its `elapsed_s`. The steps in `AFTER_JOIN_STEPS` are left out, because a pass that ran one spawned it once every lane had joined, so it ended last whichever lane the pass waited for.

    The result names the step that ended last and the runner-up with their ends in seconds, the margin between those ends, and the pass shape: the names in `CRITICAL_PATH_SHAPE_STEPS` that have a step line, in that order. The runner-up is the step that ended last in the other lane: the gate lane holds the `gate:` steps, which the cycle runs in its gate pool, and the build lane holds every other step, which the cycle runs one after another. Each lane's steps are ranked by their ends, never by their order in the lane, so the margin is how long the lane that ended the pass ran past the other lane. The stamps are whole seconds, so two steps that end in the same second are ordered by start and a margin under a second reads as zero. With no ranked step in the other lane the runner-up and the margin are None. The result is None for an interrupted pass, a run line without a readable start, or a pass with no step left to rank.
    """
    started = _stamp_seconds(run.get("started_at"))
    if started is None or run.get("interrupted") is True:
        return None
    spans: list[tuple[float, float, str]] = []
    for step in steps:
        name = str(step.get("name", "?"))
        finished = _stamp_seconds(step.get("finished_at"))
        if name in AFTER_JOIN_STEPS or finished is None:
            continue
        end = finished - started
        spans.append((end, end - _seconds(step.get("elapsed_s")), name))
    if not spans:
        return None
    spans.sort()
    last_end, _, last = spans[-1]
    other_lane = [span for span in spans if span[2].startswith("gate:") != last.startswith("gate:")]
    runner_up = other_lane[-1] if other_lane else None
    names = {step.get("name") for step in steps}
    return {
        "last": last,
        "last_end_s": last_end,
        "runner_up": None if runner_up is None else runner_up[2],
        "runner_up_end_s": None if runner_up is None else runner_up[0],
        "margin_s": None if runner_up is None else last_end - runner_up[0],
        "shape": tuple(name for name in CRITICAL_PATH_SHAPE_STEPS if name in names),
    }


def _median_make_test_workers(plans: list[dict]) -> str:
    """Return the median gate:make-test width over the plans that record one, noting how many plans predate the field. A plan that records null ran no gate:make-test; with no width at all the result is `unrecorded` when some plan lacks the field and `-` otherwise."""
    widths = [plan["make_test_workers"] for plan in plans if isinstance(plan.get("make_test_workers"), int)]
    unrecorded = sum(1 for plan in plans if "make_test_workers" not in plan)
    if not widths:
        return "unrecorded" if unrecorded else "-"
    text = f"{statistics.median(widths):g}"
    return f"{text} ({unrecorded} unrecorded)" if unrecorded else text


def render_critical_path(runs: dict[str, dict], steps: dict[str, list[dict]]) -> list[str]:
    """Return one row per host, power mode (`power_label`), pool policy and pass shape (`critical_path`) over every run line: the run count, the median margin by which the lane that ended the pass outlasted the other lane, the median wall, the median gate:make-test width (`unrecorded` for runs whose plan block predates the field), and how often each step ended last, most often first. The power mode is a column of its own beside the host because Low Power Mode slows every step, so a median wall over two modes measures neither. A run line without a power mode is grouped under `unrecorded` in the power column, one whose plan block lacks a pool policy under `unrecorded` in the policy column, and a pass `critical_path` cannot rank is left out."""
    groups: dict[tuple[str, str, str, str], list[tuple[dict, dict, dict]]] = {}
    for run_id, run in runs.items():
        path = critical_path(run, steps.get(run_id, []))
        if path is None:
            continue
        plan = run.get("plan")
        plan = plan if isinstance(plan, dict) else {}
        key = (
            str(run.get("host", "?")),
            power_label(run),
            str(plan.get("pool_policy", "unrecorded")),
            "+".join(path["shape"]) or "none",
        )
        groups.setdefault(key, []).append((run, plan, path))
    rows: list[tuple[str, str, str, str, str, str, str, str, str]] = []
    for (host, power, policy, shape), members in sorted(groups.items()):
        margins = [path["margin_s"] for _, _, path in members if path["margin_s"] is not None]
        walls = [float(run["wall_s"]) for run, _, _ in members if isinstance(run.get("wall_s"), int | float)]
        tally: dict[str, int] = {}
        for _, _, path in members:
            tally[path["last"]] = tally.get(path["last"], 0) + 1
        ended = ", ".join(
            f"{name} {count}" for name, count in sorted(tally.items(), key=lambda item: (-item[1], item[0]))
        )
        rows.append(
            (
                host,
                power,
                policy,
                shape,
                str(len(members)),
                f"{statistics.median(margins):.1f}s" if margins else "",
                f"{statistics.median(walls):.1f}s" if walls else "",
                _median_make_test_workers([plan for _, plan, _ in members]),
                ended,
            )
        )
    header = ("host", "power", "policy", "shape", "runs", "margin", "wall", "make-test workers", "ended last")
    widths = [max(len(row[column]) for row in [header, *rows]) for column in range(len(header) - 1)]
    lines: list[str] = []
    for index, row in enumerate([header, *rows]):
        cells = [
            cell.rjust(width) if column in (4, 5, 6, 7) else cell.ljust(width)
            for column, (cell, width) in enumerate(zip(row, widths))
        ]
        lines.append(("\n" if index == 0 else "") + "  ".join([*cells, row[-1]]))
    return lines


def _table(header: tuple[str, ...], rows: list[tuple[str, ...]], left: int) -> list[str]:
    """Return a header and rows as aligned lines, the first `left` columns flush left and the rest flush right, with a blank line above the header."""
    widths = [max(len(row[column]) for row in [header, *rows]) for column in range(len(header))]
    lines: list[str] = []
    for index, row in enumerate([header, *rows]):
        cells = [
            cell.ljust(width) if column < left else cell.rjust(width)
            for column, (cell, width) in enumerate(zip(row, widths))
        ]
        lines.append(("\n" if index == 0 else "") + "  ".join(cells))
    return lines


def render_writes(runs: dict[str, dict], checks: Sequence[Mapping] = ()) -> list[str]:
    """Return one row per host and write class over the run lines whose `written` block holds the pass's own figure (`_metered`): how many runs, the median, largest and latest bytes, the class's ceiling on that host (`write_ceiling`) and how many of the runs went over it. Rows go by host, then by class in `PASS_WRITE_CEILING_BYTES`'s order, with `unclassified` last, for the runs `write_class` gave no class and those whose recorded class is not one of these. A run line without a `written` block predates the meter or lost a reading and is left out, and so is one whose figure fell to the device basis, since it is the whole machine's; a closing line counts the device-basis lines left out. The check lines' figures follow (`render_check_writes`)."""
    return _render_run_writes(runs) + render_check_writes(checks)


def render_check_writes(checks: Sequence[Mapping]) -> list[str]:
    """Return one row per host and check over the check lines that carry a written figure (`written_bytes`, which the check wrappers record through `record_check`): how many lines, the median, largest and latest bytes, and the bases the figures rest on (`written_basis`; `write_meter`'s docstring says what each means, and a `shared` figure is an upper bound). Rows go by host, then by check. A check line without a figure, such as one the cycle recorded, whose step line carries the writes, or an older line, which lacks the fields, is left out, and so is a refused one (`REFUSED_STATUS`) or an overtaken one (`OVERTAKEN_STATUS`), as `render_by_step` leaves out their seconds, because its figure measures no check."""
    groups: dict[tuple[str, str], list[Mapping]] = {}
    for check in checks:
        if isinstance(check.get("written_bytes"), int) and check.get("status") not in (
            REFUSED_STATUS,
            OVERTAKEN_STATUS,
        ):
            groups.setdefault((str(check.get("host", "?")), str(check.get("check", "?"))), []).append(check)
    if not groups:
        return [
            "\nNo check line in this journal that is neither refused nor overtaken carries a written figure yet."
        ]
    rows: list[tuple[str, ...]] = []
    for (host, name), lines in sorted(groups.items()):
        values = [line["written_bytes"] for line in lines]
        rows.append(
            (
                host,
                name,
                str(len(values)),
                _bytes_token(int(statistics.median(values))),
                _bytes_token(max(values)),
                _bytes_token(values[-1]),
                ",".join(sorted({str(line.get("written_basis", "?")) for line in lines})),
            )
        )
    return _table(("host", "check", "lines", "median", "largest", "latest", "basis"), rows, 2)


def _render_run_writes(runs: dict[str, dict]) -> list[str]:
    """Return `render_writes`'s rows for the run lines, with the closing line that counts the device-basis lines left out; `render_writes`'s docstring says what the rows hold."""
    groups: dict[tuple[str, str], list[int]] = {}
    device = 0
    ordered = list(runs.values())
    for run in ordered:
        block = run.get("written")
        if not isinstance(block, dict):
            continue
        if not _metered(block):
            device += 1
            continue
        named = block.get("class")
        key = (str(run.get("host", "?")), named if named in PASS_WRITE_CEILING_BYTES else UNCLASSIFIED)
        groups.setdefault(key, []).append(block["bytes"])
    if not groups and not device:
        return ["\nNo run line in this journal carries a written block yet."]
    classes = [*PASS_WRITE_CEILING_BYTES, UNCLASSIFIED]
    rows: list[tuple[str, ...]] = []
    for (host, named), values in sorted(
        groups.items(), key=lambda item: (item[0][0], classes.index(item[0][1]))
    ):
        ceiling = write_ceiling(named, host, ordered)
        rows.append(
            (
                host,
                named,
                str(len(values)),
                _bytes_token(int(statistics.median(values))),
                _bytes_token(max(values)),
                _bytes_token(values[-1]),
                "-" if ceiling is None else _bytes_token(ceiling),
                "-" if ceiling is None else str(sum(1 for value in values if value > ceiling)),
            )
        )
    lines = _table(("host", "class", "runs", "median", "largest", "latest", "ceiling", "over"), rows, 2)
    if device:
        lines.append(
            f"\n{device} run line(s) read only the device's machine-wide counter, since the coalition read failed, and are left out."
        )
    return lines


def readback_readings(path: Path) -> list[dict]:
    """Return one reading per build whose `[t] readback` phase carries the settlement lookup's figures, oldest first by `finished_at`, so journals concatenated from several machines interleave. A reading holds the line's `finished_at`, the phase's `commit` and figures, and the rune count from the same build's `kernel_build_tables` phase. The readings come from the cycle's build step lines and from the check lines of builds outside a cycle; a cycle's own check line for its build carries no phases. A build whose read-back failed still printed its figures, so it is read like any other. Malformed lines are skipped, and a missing journal reads as no readings."""
    readings: list[dict] = []
    if not path.exists():
        return readings
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if not isinstance(entry, dict) or not of_these_programs(entry):
            continue
        name = entry.get("name")
        check_name = entry.get("check")
        step = entry.get("kind") == "step" and isinstance(name, str) and name == "build"
        check = (
            entry.get("kind") == "check"
            and isinstance(check_name, str)
            and check_name == "build"
            and entry.get("run") is None
        )
        if not (step or check):
            continue
        timed = phases(entry)
        figures = [
            item
            for item in timed
            if item.get("label") == "readback" and any(name in item for name in READBACK_FIGURES)
        ]
        if not figures:
            continue
        runes = [
            item["runes"] for item in timed if item.get("label") == "kernel_build_tables" and "runes" in item
        ]
        readback = figures[-1]
        readings.append(
            {
                "finished_at": entry.get("finished_at"),
                "commit": readback.get("commit"),
                "runes": runes[-1] if runes else None,
                **{name: readback.get(name) for name in READBACK_FIGURES},
            }
        )
    readings.sort(key=lambda reading: str(reading.get("finished_at") or ""))
    return readings


def render_by_commit(readings: list[dict]) -> list[str]:
    """Return one row per run of consecutive readings that share a commit and every figure, oldest first: the commit, the rune count, N (the format-2 and format-3 subtable counts summed) with its two parts, the subtable-offset headroom, the GSUB lookup count, the merged rule count, the largest group's rule bytes, how many builds the row stands for, and when the first of them finished. A rebuild that reproduces the figures adds to its row's count. A commit whose builds gave different figures gets a row for each, because the commit is HEAD when the build ran and the working tree can hold uncommitted edits on top of it: the pass made before a commit records the figures that commit will hold under the commit before it. A missing figure prints as `-`."""

    def cell(value) -> str:
        if value is None:
            return "-"
        return f"{value:,}" if isinstance(value, int) else str(value)

    groups: list[tuple[tuple, dict, int]] = []
    for reading in readings:
        key = (reading.get("commit"), reading.get("runes"), *(reading.get(name) for name in READBACK_FIGURES))
        if groups and groups[-1][0] == key:
            groups[-1] = (key, groups[-1][1], groups[-1][2] + 1)
        else:
            groups.append((key, reading, 1))
    header = (
        "commit",
        "runes",
        "N",
        "format2",
        "format3",
        "headroom",
        "lookups",
        "rules",
        "largest group",
        "builds",
        "first finished",
    )
    rows = []
    for _key, reading, count in groups:
        format2, format3 = reading.get("settle_format2"), reading.get("settle_format3")
        total = format2 + format3 if isinstance(format2, int) and isinstance(format3, int) else None
        rows.append(
            (
                cell(reading.get("commit")),
                cell(reading.get("runes")),
                cell(total),
                cell(format2),
                cell(format3),
                cell(reading.get("subtable_offset_headroom")),
                cell(reading.get("gsub_lookups")),
                cell(reading.get("settle_rules")),
                cell(reading.get("largest_group_rule_bytes")),
                str(count),
                cell(reading.get("finished_at")),
            )
        )
    if not rows:
        return ["\nNo build in this journal has recorded its read-back figures yet."]
    widths = [max(len(row[column]) for row in [header, *rows]) for column in range(len(header) - 1)]
    lines: list[str] = []
    for index, row in enumerate([header, *rows]):
        cells = [
            cell_text.ljust(width) if column == 0 else cell_text.rjust(width)
            for column, (cell_text, width) in enumerate(zip(row, widths))
        ]
        lines.append(("\n" if index == 0 else "") + "  ".join([*cells, row[-1]]))
    return lines


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Summarize what this repo's checks cost and how they came out, host-tagged so machines are comparable."
    )
    parser.add_argument(
        "--journal",
        type=Path,
        default=JOURNAL,
        help="timing journal to read (default: engine/out/cycle-timings.ndjson; concatenate journals from several machines to compare them side by side)",
    )
    parser.add_argument("--runs", type=int, default=8, help="how many of the most recent runs to show")
    parser.add_argument(
        "--inner",
        action="store_true",
        help="expand each step's inner [t] phase timings (the build's phases, per-config conform sweeps, corpus-build phases)",
    )
    parser.add_argument(
        "--by-step",
        action="store_true",
        help="aggregate across all recorded runs: count, median, max, and latest seconds per step, host and power mode (normal, low power, high power, unread when the mode could not be read, unrecorded for lines that predate it), the largest peak RSS, and the median and largest bytes written, the step's own where its line has them and over its window otherwise, with an interactive check's own timings in rows of their own named check:<name>",
    )
    parser.add_argument(
        "--critical-path",
        action="store_true",
        help="aggregate across every finished run whose run line carries its start stamp, from their step lines; an interrupted run is left out. Per host, power mode, pool policy and pass shape (which of build, corpus-build and gate:make-test ran): how often each step ended last, the median margin by which the lane that ended the pass outlasted the other lane, the median wall, and the median gate:make-test width",
    )
    parser.add_argument(
        "--by-commit",
        action="store_true",
        help="list the settlement lookup's figures that each build's read-back recorded, oldest first: the commit HEAD was at, the rune count, N (format-2 plus format-3 subtables), the subtable-offset headroom, the GSUB lookup count, the merged rule count and the largest group's rule bytes, one row per run of consecutive builds that agree on all of them",
    )
    parser.add_argument(
        "--by-outcome",
        action="store_true",
        help="aggregate across all recorded checks: invocations, green/red/skipped counts, and a histogram of the test ids each check has failed on",
    )
    parser.add_argument(
        "--writes",
        action="store_true",
        help="aggregate the metered run lines by host and write class (letter-batch, full-replay, narrowed, kern-only, corpus-only, tests-only, nothing): runs, median, largest and latest bytes written, the class's write ceiling and how many runs went over it; run lines from before the write meter, and those whose figure is the device's machine-wide one, are left out. Then the check lines that carry a written figure and are neither refused nor overtaken, by host and check: lines, median, largest and latest bytes, and the bases the figures rest on",
    )
    args = parser.parse_args(argv)
    runs, steps, order = load_journal(args.journal)
    checks = load_checks(args.journal)
    recorded = len(order) + len(checks)
    runs = {run_id: run for run_id, run in runs.items() if of_these_programs(run)}
    steps = {run_id: [step for step in lines if of_these_programs(step)] for run_id, lines in steps.items()}
    order = [run_id for run_id in order if run_id in runs or steps[run_id]]
    checks = [check for check in checks if of_these_programs(check)]
    if not recorded:
        print(f"No timing journal at {args.journal} yet — it appears the first time a check runs here.")
        return 0
    print(f"{args.journal} — {len(order)} runs recorded")
    if others := recorded - len(order) - len(checks):
        print(f"{others} runs and checks whose lines do not name the {PROGRAMS} programs are left out")
    if args.by_step or args.critical_path:
        print(current_power_line())
    if args.by_outcome:
        body = render_by_outcome(checks)
    elif args.by_commit:
        body = render_by_commit(readback_readings(args.journal))
    elif args.by_step:
        body = render_by_step(runs, steps, order, checks)
    elif args.critical_path:
        body = render_critical_path(runs, steps)
    elif args.writes:
        body = render_writes(runs, checks)
    else:
        body = render_runs(runs, steps, order, args.runs, args.inner)
    print("\n".join(body))
    return 0


if __name__ == "__main__":
    sys.exit(main())
