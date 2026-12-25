"""The memory series: measure what the table build holds in memory, takes in CPU time and writes to disk on the whole alphabet, the spec `spec_load.load_default_spec` loads, once a run.

The step is one `build-tables` over the configurations named (every settlement configuration unless `--configs` narrows them) on the whole alphabet, at the flags a bare run_build derives on this machine (`bare_flags`, as `table_build_exec.request_document` derives them with nothing beside the build: the width and how many deltas start from scratch beside `default`), unless `--kernel-threads` or `--scratch-beside-default` states one.

The step's build writes no file. Each configuration's windows payload goes through a pipe the kernel inherits, named to it as `--windows=<config>=/dev/fd/<number>`, and is counted as it arrives (`scan`, through `kernel_exec.stream_payloads`, in `run_piped`), so it stands at no path; the bytes counted must be the bytes the kernel answers it wrote (`counts`). The settlement and joins paths are symbolic links to the null device, which the kernel writes through, since it puts a new file only in the place of a regular one (`write_table` in `engine/kernel-blood/table_files.blood`). The kernel's stdout and stderr come back through pipes. The `--inputs` stamp is `STAMP_PREFIX` and the rune count, so the same alphabet hashes the same from run to run.

A line holds, beside `step` (`tables`), the alphabet's size (`runes`, and of them `letters` and `ligs`), `configs`, the two flags and `modes`, the settlement modes `kernel_exec.mode_flags` passes:

- `programs`: `blood` and the compiler's version, for a run with the Blood programs (`engine/tools/programs.py`), which measures the Blood kernel. A line without it is the Rust kernel's, so read two lines against each other only when they agree on it, or to compare the kernels.
- `wall_s` and `cpu_s`: the child's wall time and its own user and system time, from the rusage `os.wait4` reaps it with.
- `peak_resident` and `peak_footprint`: the child's resident peak from that rusage and its lifetime peak footprint, read between its exit and its reap as `peak_rss.reap_peaks_bytes` reads it. This module reaps the child itself, because that function discards the rusage the CPU figure comes from.
- `start`, `peak` and `end`: a sampler thread reads the child's resident set and footprint (`peak_rss.resident_bytes`, `peak_rss.footprint_bytes`) and the machine (`read_machine`: swap in use, `peak_rss.swap_used_bytes`; the compressor's occupancy, `peak_rss.parse_compressor_bytes`, and the swapout count, `peak_rss.parse_swapouts`, both over `vm_stat`; and the internal SSD's write counter, as the write meter reads it) every `--interval` seconds. `start` is the machine just before the spawn, `peak` the sample whose footprint was highest, and `end` the machine once the child is reaped beside the last sample's child figures, whose footprint reads None when that sample caught the child exiting (`peak_rss.footprint_bytes`). `compressor_max` and `swap_used_max` are the highest of every reading, and `samples` how many the sampler took.
- `rendezvous`: the moment every configuration had parked its fold product, which the kernel names in wall-clock time on its `[c] <config> rendezvous unix_ms=` line (`tell_rendezvous` in `engine/kernel-blood/table_build.blood`): `at_s`, that moment in seconds since the spawn, and the highest `resident` and `footprint` among the samples from it on, which is what the build holds through the cross-configuration exchange and the finishes (`kernel_exec.RENDEZVOUS_FOLD_BYTES`). It is None for a child that prints no such line.
- `windows`: each configuration's `[windows, rules, cells]`, counted from its payload as `counts` counts them. `digests`: each configuration's table digest from the child's stdout.
- `phases`: the child's `[t]` lines, label to seconds. `tables`: the `[c]` lines that give a collection's length and capacity, as `[len, cap, load]` by configuration and collection, the load being length over capacity. `resident`: the `[c]` lines that give a resident size, in bytes. `stats`: every other `[c]` line's fields (`cache_lines` says how a line is keyed). Each kernel prints the lines of the collections it has, so a collection one of them lacks has no entry there.
- `written`: the write meter's fields (`engine/tools/write_meter.py`). The meter is read with the device `--idle-seconds` before the step and again just before the child's spawn, which gives the device's idle rate (`idle_rate`); then once the child is reaped and every payload's pipe drained (`end`), and again `--after-seconds` after that (`after`), since a write the kernel defers and the swap the pressure leaves reach the device late. Each of the two blocks reads from the reading just before the spawn: `basis`, `written` (the coalition's logical writes, `WriteDelta.bytes`), `diskio`, `device`, `device_net` (the device's delta less the idle rate over the same seconds), `swap` (the VM volume's writes), `swapouts` (the `vm_stat` swapout delta from `start`), `seconds`, and the meter's `warning` when it has one. `vm.swapusage` lags and does not fall back once the pressure ends, so the swapout delta is the swap reading a step owns. The window from that reading to `end` holds the build and the machine reading before its spawn, and nothing on the disk for the payloads, whose pipes have no path; it holds neither the step directory's making, with its links, nor its removal. Before the step's idle reading the run flushes its own setup's writes (the kernel's build, the binary's copy, the spec dump, the index refresh `git describe` makes and the record's rewrite) with `os.sync` and waits `SETTLE_S` for them to reach the device, so the idle rate holds none of them. A basis other than `own` or a warning also prints a `[warn]` line.
- `alphabet` (the rune names measured), `cpus` and `ram` (`memory_budget.usable_cores` and `total_memory_bytes`, which together tell the machines apart, since no hostname is recorded), `head` (the commit, with `-dirty` after it when tracked files have changed) and `finished_at`.

A line's writes read in the own basis only when nothing outside the run shares its resource coalition, which is what `make memory-series` gives it: it runs the series as a one-shot launchd job's own process (`engine/tools/job_launch.py`), as `make fault-kit` runs the kit, and follows its log in `tmp/memory-series.log`. Run another way, the series still runs, and the line's basis says what its figure is.

The series works in its own tree, `TREE_PATH` under this checkout's `var/perf/`, never in the live tree, and empties it as a run starts (`empty_tree`). `prepare_tree` then copies the kernel's release binary into it once `kernel_exec.cargo_build` has built it, so a kernel rebuilt elsewhere during the run changes nothing it measures, and the spec dump (`SPEC_DUMP`) is written there before the step, so a rune edited during the run changes nothing either. The step's directory, `tables`, holds only its links to the null device and is removed when the step ends. A run holds `<tree>.lock` beside the tree (`store_lock.hold_flock`) and refuses when another run holds it, since two runs would share the tree and each other's memory. It refuses too while the alphabet switch (`spec_load.RUNES_ENV`) is set, because the switch narrows the spec `load_default_spec` loads, so the line would measure the switch's small alphabet and take the place of the whole alphabet's line in the record; it never sets the switch. SIGINT, SIGTERM and SIGHUP stop a run as they stop a cycle pass (`artifact_cycle.stop_signals`), which matters because `job_launch` forwards each to the series alone: the running step's child is killed, the step's directory is removed, the lock is released, and the run exits with 128 plus the signal's number.

The line prints to stdout once measured and goes to `--out`, `OUT_PATH` by default and `BLOOD_OUT_PATH` for the Blood kernel (`out_path`), each under `var/keep/`, which git does not track and which holds what outlives a run; the run makes the record's directory when it is missing. The record holds the last run's line: a run empties it before it measures and writes its line once measured (`Record`). The readings a constant's comment argues from are kept under `var/keep/` too, in the files the comment cites.

Run as: make memory-series ARGS='[--configs a,b] [--kernel-threads N] [--scratch-beside-default N] [--idle-seconds S] [--after-seconds S] [--interval S] [--out FILE]'.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from contextlib import ExitStack
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import IO, Any, NamedTuple

from engine.pipeline import conform, kernel_exec, kernel_io, spec_load, table, table_build_exec
from engine.pipeline.model import ResolvedSpec
from engine.review import store_lock
from engine.tools import artifact_cycle, blood_build, memory_budget, peak_rss, programs, write_meter
from engine.tools.console import INNER_LINE
from engine.tools.scratch_build import configs_from

ROOT = Path(__file__).resolve().parents[2]
TREE_PATH = "var/perf/series"
OUT_PATH = "var/keep/memory-series.txt"
BLOOD_OUT_PATH = "var/keep/memory-series-blood.txt"
BINARY_NAME = "ams-kernel"
SPEC_DUMP = "spec.json"
IDLE_S = 60.0
AFTER_S = 300.0
SETTLE_S = 10.0
INTERVAL_S = 0.5
STAMP_PREFIX = "memory-series-r"
VM_STAT = "/usr/bin/vm_stat"
READ_CHUNK_BYTES = 1 << 20
# A `[c]` line's fields that say which instance of a collection it reports, such as `shared_memo_hits id=0`, rather than a figure.
CACHE_QUALIFIERS = ("id",)
_CACHE_LINE = re.compile(r"^\[c\] (\S+) (.+)$", re.MULTILINE)

TABLES = "tables"


@dataclass(frozen=True)
class Flags:
    """The table build's width and how many deltas it starts from scratch beside `default`."""

    threads: int
    scratch_beside_default: int


@dataclass(frozen=True)
class Machine:
    """One reading of the machine: swap in use, the compressor's occupancy in bytes, the swapout count in pages, and the internal SSD's write counter, each None where it cannot be read."""

    swap_used: int | None
    compressor: int | None
    swapouts: int | None
    device: int | None


@dataclass(frozen=True)
class Sample:
    """One sample of a running child: seconds since its spawn, its resident set and footprint, and the machine."""

    at: float
    resident: int | None
    footprint: int | None
    machine: Machine


@dataclass(frozen=True)
class ChildRun:
    """What `run_child` returns: the child's exit status, stdout and stderr, wall and CPU seconds, resident and footprint peaks, the machine before its spawn, its samples, the machine after its reap, and the wall-clock time of its spawn in seconds since the Unix epoch (zero where no caller reads it)."""

    returncode: int
    stdout: bytes
    stderr: str
    wall: float
    cpu: float
    peak_resident: int
    peak_footprint: int | None
    begin: Machine
    samples: tuple[Sample, ...]
    end: Machine
    spawned_at: float = 0.0


def bare_flags(
    configs: Sequence[str],
    *,
    threads: int | None = None,
    scratch: int | None = None,
) -> Flags:
    """The flags a bare run_build builds `configs` at on this machine, derived as `table_build_exec.request_document` derives them with nothing beside the build, each replaced by the one stated. A stated width is capped at the configuration count and the cores, as run_build caps it."""
    from_scratch = "default" not in configs
    width = table_build_exec.table_build_threads(threads, len(configs), from_scratch=from_scratch)
    if scratch is None:
        scratch = kernel_exec.deltas_from_scratch(width, configs=len(configs), from_scratch=from_scratch)
    return Flags(width, scratch)


def step_arguments(
    binary: Path, spec_path: Path, out_dir: Path, configs: Sequence[str], stamp: str, flags: Flags
) -> list[str]:
    """The `build-tables` command line of one step, with its cache stats and timings on and its windows stamped `stamp`."""
    arguments = [
        str(binary),
        "build-tables",
        str(spec_path),
        str(out_dir),
        f"--configs={','.join(configs)}",
        f"--inputs={stamp}",
        f"--threads={flags.threads}",
        *kernel_exec.mode_flags(),
        "--cache-stats",
        "--timings",
    ]
    if flags.scratch_beside_default:
        arguments.append(f"--scratch-beside-default={flags.scratch_beside_default}")
    return arguments


def route(out_dir: Path, configs: Sequence[str]) -> None:
    """Make `out_dir`, which must not exist, with each configuration's settlement and joins paths linked to the null device. The windows payloads need nothing here: each goes through a pipe the kernel inherits (`run_piped`), so it stands at no path."""
    out_dir.mkdir(parents=True)
    for config in configs:
        for name in (f"settlement-{config}.tsv", f"joins-{config}.tsv"):
            (out_dir / name).symlink_to(os.devnull)


def _vm_stat() -> str | None:
    try:
        return subprocess.run([VM_STAT], capture_output=True, text=True, check=True, timeout=30).stdout
    except OSError, subprocess.SubprocessError:
        return None


def read_machine() -> Machine:
    """Read the machine (`Machine`): swap in use from `peak_rss.swap_used_bytes`, the compressor's occupancy and the swapout count from one `vm_stat`, and the device's write counter from the `ioreg` run the write meter makes."""
    text = _vm_stat()
    device, _swap = write_meter._read_device()
    return Machine(
        peak_rss.swap_used_bytes(),
        peak_rss.parse_compressor_bytes(text),
        peak_rss.parse_swapouts(text),
        device,
    )


class Sampler:
    """A daemon thread that samples one child (`Sample`) every `interval` seconds, from `start` until `stop`, which returns the samples."""

    def __init__(self, pid: int, interval: float, machine: Callable[[], Machine], origin: float) -> None:
        self._pid = pid
        self._interval = interval
        self._machine = machine
        self._origin = origin
        self._stopped = threading.Event()
        self._samples: list[Sample] = []
        self._thread = threading.Thread(target=self._run, name=f"sampler {pid}", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def _run(self) -> None:
        while True:
            at = time.perf_counter() - self._origin
            resident = peak_rss.resident_bytes(self._pid)
            footprint = peak_rss.footprint_bytes(self._pid)
            self._samples.append(Sample(at, resident, footprint, self._machine()))
            if self._stopped.wait(self._interval):
                return

    def stop(self) -> tuple[Sample, ...]:
        self._stopped.set()
        if self._thread.ident is not None:
            self._thread.join()
        return tuple(self._samples)


def _drain(drained: dict[str, bytes], name: str, stream: IO[bytes]) -> None:
    with stream:
        drained[name] = stream.read()


def run_child(
    arguments: Sequence[str],
    *,
    env: Mapping[str, str] | None,
    interval: float,
    machine: Callable[[], Machine] = read_machine,
    payloads: kernel_exec.PayloadPipes | None = None,
) -> ChildRun:
    """Run one kernel child with its stdout and stderr on pipes drained by threads of their own, sampled (`Sampler`) until it exits, and return what it did (`ChildRun`). With `payloads`, the child also inherits the write end of each payload's pipe (`kernel_exec.PayloadPipes`), and this process closes its own copies right after the spawn, and after a failed spawn too, so each payload's reader meets end of file when the child exits. Once both pipes close it waits for the exit without reaping (`os.waitid` with `WNOWAIT`), stops the sampler, reads the child's peak footprint, and reaps it with `os.wait4`, whose rusage gives its resident peak and CPU time. The sampler stops before the reap, so it never reads a pid the reap has freed. An interrupt kills and reaps the child before it propagates, so no kernel process outlives the end of its payloads' reads (`kernel_exec.stream_payloads`)."""
    begin = machine()
    origin = time.perf_counter()
    spawned_at = time.time()
    try:
        process = subprocess.Popen(
            list(arguments),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
            pass_fds=() if payloads is None else payloads.pass_fds,
        )
    finally:
        if payloads is not None:
            payloads.close_write_ends()
    assert process.stdout is not None and process.stderr is not None
    drained: dict[str, bytes] = {}
    readers = [
        threading.Thread(target=_drain, args=(drained, name, stream), daemon=True)
        for name, stream in (("stdout", process.stdout), ("stderr", process.stderr))
    ]
    sampler = Sampler(process.pid, interval, machine, origin)
    try:
        sampler.start()
        for reader in readers:
            reader.start()
        for reader in readers:
            reader.join()
        os.waitid(os.P_PID, process.pid, os.WEXITED | os.WNOWAIT)
        wall = time.perf_counter() - origin
        samples = sampler.stop()
        footprint = peak_rss.peak_footprint_bytes(process.pid)
        _pid, status, usage = os.wait4(process.pid, 0)
    except BaseException:
        sampler.stop()
        process.kill()
        process.wait()
        raise
    process.returncode = os.waitstatus_to_exitcode(status)
    return ChildRun(
        process.returncode,
        drained["stdout"],
        drained["stderr"].decode(errors="replace"),
        wall,
        usage.ru_utime + usage.ru_stime,
        peak_rss.maxrss_to_bytes(usage.ru_maxrss),
        footprint,
        begin,
        samples,
        machine(),
        spawned_at,
    )


def table_answers(stdout: bytes, configs: Sequence[str]) -> list[dict[str, Any]]:
    """Read a `build-tables` child's stdout as `kernel_exec.build_table_files` reads it and return its answers: one `{config, digest, windows_bytes}` object (`kernel_exec.TABLE_ANSWER_KEYS`) for each of `configs`, in the order named, where `windows_bytes` is how many bytes the child wrote of that configuration's window payload. Any other line, or answers for any other configurations, stops the run."""
    answers: list[dict[str, Any]] = []
    for number, line in enumerate(stdout.decode(errors="replace").splitlines(), 1):
        try:
            answer = json.loads(line)
        except json.JSONDecodeError as error:
            raise SystemExit(f"build-tables line {number} is not JSON: {error.msg}") from None
        if (
            not isinstance(answer, dict)
            or set(answer) != kernel_exec.TABLE_ANSWER_KEYS
            or type(answer["windows_bytes"]) is not int
        ):
            raise SystemExit(f"build-tables line {number} is not a {{config, digest, windows_bytes}} answer")
        answers.append(answer)
    named = [answer["config"] for answer in answers]
    if named != list(configs):
        raise SystemExit(f"build-tables answered for {named}, not for {list(configs)}")
    return answers


class Scan(NamedTuple):
    """What `scan` read of one payload: its head line, its column line, how many lines follow them, and how many bytes it received in all."""

    head: bytes
    columns: bytes
    rows: int
    received: int


def scan(source: IO[bytes]) -> Scan:
    """Read one payload to its end and return its head line, its column line, how many lines follow them and how many bytes it read in all (`Scan`). The body is counted a chunk at a time instead of loaded, so this process never holds a payload's millions of rows. Nothing is parsed here, so a read of a stream a failing child cut short ends as the child does; `counts` checks the bytes received and parses what this kept."""
    head = source.readline()
    columns = source.readline()
    received = len(head) + len(columns)
    rows = 0
    last = b"\n"
    while chunk := source.read(READ_CHUNK_BYTES):
        rows += chunk.count(b"\n")
        received += len(chunk)
        last = chunk[-1:]
    return Scan(head, columns, rows if last == b"\n" else rows + 1, received)


def counts(scanned: Scan, payload: Path, written: int) -> tuple[int, int, int]:
    """Return one configuration's window, rule and reachable-cell counts from what `scan` read of the payload the child wrote at `payload`, or through a pipe, which goes by that name in a refusal. `written` is the bytes the child answered it wrote of the payload (`table_answers`), and a payload whose bytes received differ stops the run before anything is parsed, since a payload missing bytes would give short counts. The header gives the rules and cells, and the lines after the column line are the windows."""
    if scanned.received != written:
        raise SystemExit(
            f"{payload}: the window payload's reader received {scanned.received} bytes where the crate wrote {written}"
        )
    _stamp, decision = table.read_windows(kernel_exec.payload_head(scanned.head, payload), windows=False)
    if tuple(scanned.columns.decode().rstrip("\n").split("\t")) != table.WINDOWS_COLUMNS:
        raise SystemExit(f"{payload}: window columns are not {table.WINDOWS_COLUMNS}")
    return scanned.rows, len(decision.rules), len(decision.reachable_cells())


def check_child(
    child: ChildRun, configs: Sequence[str], arguments: Sequence[str]
) -> dict[str, dict[str, Any]]:
    """Hold the child to the CLI contract `kernel_exec.build_table_files` holds a build to and return its answers by configuration, each its `config`, `digest` and `windows_bytes` (`kernel_exec.TABLE_ANSWER_KEYS`): exit 2 is a usage error, any other nonzero exit an error about the inputs, stdout one such line for each configuration in the order named (`table_answers`), and stderr on a clean exit only `[t]` and `[c]` lines."""
    if child.returncode == 2:
        raise SystemExit(
            f"the kernel rejected the invocation as a usage error: {child.stderr.strip()} ({' '.join(arguments)})"
        )
    if child.returncode != 0:
        raise SystemExit(f"the kernel exited {child.returncode} on build-tables: {child.stderr.strip()}")
    answers = table_answers(child.stdout, configs)
    stray = [line for line in child.stderr.splitlines() if line and not line.startswith(("[t] ", "[c] "))]
    if stray:
        raise SystemExit(f"the kernel wrote a line that is neither [t] nor [c] on a clean exit: {stray[0]}")
    return {answer["config"]: answer for answer in answers}


def run_piped[T](
    arguments: Sequence[str],
    configs: Sequence[str],
    read: Callable[[IO[bytes]], T],
    *,
    env: Mapping[str, str] | None,
    interval: float,
    machine: Callable[[], Machine],
) -> tuple[list[str], ChildRun, dict[str, T]]:
    """Run one `build-tables` child over `configs` (`run_child`) with each configuration's windows payload sent into a pipe the child inherits, named to it as `--windows=<config>=/dev/fd/<number>` after `arguments`, and read by `read` on a thread of its own as the child writes it (`kernel_exec.stream_payloads`), so no payload reaches the disk or stands at a path another process could open. Return the command line the child ran, the child, and what `read` returned for each configuration."""
    spawned = list(arguments)

    def spawn(pipes: kernel_exec.PayloadPipes[T]) -> ChildRun:
        spawned.extend(pipes.windows_flags(configs))
        return run_child(spawned, env=env, interval=interval, machine=machine, payloads=pipes)

    child, read_back = kernel_exec.stream_payloads(configs, lambda _config, source: read(source), spawn)
    return spawned, child, read_back


def cache_lines(stderr: str) -> dict[str, dict[str, dict[str, object]]]:
    """Return the child's `[c]` lines by kind, each keyed by configuration and then by name: `tables` holds `[len, cap, load]` for a line whose fields are `len` and `cap`, the load being length over capacity (None at a capacity of 0), `resident` holds bytes for a line whose one field is `kb`, and `stats` holds every other line's fields. A line's name is its words that are not fields, followed by its `CACHE_QUALIFIERS` fields, so `shared_memo_hits id=0 count=130` is `stats`' `shared_memo_hits id=0` with `{"count": 130}`. A field that is not an integer stays a string."""
    kinds: dict[str, dict[str, dict[str, object]]] = {"tables": {}, "resident": {}, "stats": {}}
    for config, rest in _CACHE_LINE.findall(stderr):
        words = rest.split()
        fields = dict(word.split("=", 1) for word in words if "=" in word)
        qualifiers = [f"{key}={fields.pop(key)}" for key in CACHE_QUALIFIERS if key in fields]
        name = " ".join([*(word for word in words if "=" not in word), *qualifiers])
        values: dict[str, object] = {
            key: int(value) if value.isdecimal() else value for key, value in fields.items()
        }
        length, capacity, kb = values.get("len"), values.get("cap"), values.get("kb")
        if values.keys() == {"len", "cap"} and isinstance(length, int) and isinstance(capacity, int):
            load = round(length / capacity, 3) if capacity else None
            kinds["tables"].setdefault(config, {})[name] = [length, capacity, load]
        elif values.keys() == {"kb"} and isinstance(kb, int):
            kinds["resident"].setdefault(config, {})[name] = kb * 1024
        else:
            kinds["stats"].setdefault(config, {})[name] = values
    return kinds


def _moment(at: float, resident: int | None, footprint: int | None, machine: Machine) -> dict[str, object]:
    return {"at_s": round(at, 3), "resident": resident, "footprint": footprint, **asdict(machine)}


def _highest(values: Iterable[int | None]) -> int | None:
    return max((value for value in values if value is not None), default=None)


def moments(child: ChildRun) -> dict[str, object]:
    """Return a child's `start`, `peak` and `end` moments and the machine's highest compressor occupancy and swap in use, as the module docstring describes them. The peak is the sample with the highest footprint, or the highest resident set where no sample read a footprint."""
    samples = child.samples
    top = max(samples, key=lambda sample: sample.footprint or sample.resident or 0, default=None)
    last = samples[-1] if samples else None
    readings = [child.begin, *(sample.machine for sample in samples), child.end]
    return {
        "start": _moment(0.0, None, None, child.begin),
        "peak": None if top is None else _moment(top.at, top.resident, top.footprint, top.machine),
        "end": _moment(
            child.wall,
            None if last is None else last.resident,
            None if last is None else last.footprint,
            child.end,
        ),
        "compressor_max": _highest(reading.compressor for reading in readings),
        "swap_used_max": _highest(reading.swap_used for reading in readings),
    }


def rendezvous(child: ChildRun, stats: Mapping[str, Mapping[str, object]]) -> dict[str, object] | None:
    """Return what a table build's child held from its rendezvous on, the module docstring's `rendezvous`: the moment's seconds since the spawn, from the `rendezvous` line among `stats` (`cache_lines`' `stats`) and the child's `spawned_at`, and the highest resident set and footprint among the samples from it on. None when no configuration's lines name the moment."""
    stamps = [lines["rendezvous"] for lines in stats.values() if "rendezvous" in lines]
    at_ms = stamps[0].get("unix_ms") if stamps and isinstance(stamps[0], Mapping) else None
    if not isinstance(at_ms, int):
        return None
    at = at_ms / 1000 - child.spawned_at
    later = [sample for sample in child.samples if sample.at >= at]
    return {
        "at_s": round(at, 3),
        "resident": _highest(sample.resident for sample in later),
        "footprint": _highest(sample.footprint for sample in later),
    }


def idle_rate(earlier: write_meter.WriteReading, later: write_meter.WriteReading) -> float | None:
    """The device's write rate between two readings taken while the run ran nothing, in bytes a second, or None when either lacks the device or no time passed."""
    seconds = later.at - earlier.at
    if earlier.device is None or later.device is None or seconds <= 0:
        return None
    return (later.device - earlier.device) / seconds


def write_fields(
    start: write_meter.WriteReading,
    later: write_meter.WriteReading,
    rate: float | None,
    swapouts: int | None,
) -> dict[str, object]:
    """One `written` block (the module docstring): the meter's delta from `start` to `later`, `device_net` its device delta less `rate` over the same seconds, and the swapout delta the caller read beside it."""
    delta = write_meter.delta(start, later)
    net = None
    if rate is not None and delta.device_bytes is not None:
        net = delta.device_bytes - round(rate * delta.seconds)
    block: dict[str, object] = {
        "basis": delta.basis,
        "written": delta.bytes,
        "diskio": delta.diskio_bytes,
        "device": delta.device_bytes,
        "device_net": net,
        "swap": delta.swap_bytes,
        "swapouts": swapouts,
        "seconds": round(delta.seconds, 3),
    }
    if delta.warning is not None:
        block["warning"] = delta.warning
    return block


def _difference(earlier: int | None, later: int | None) -> int | None:
    return None if earlier is None or later is None else later - earlier


def measure_step(
    binary: Path,
    spec_path: Path,
    step_dir: Path,
    configs: Sequence[str],
    flags: Flags,
    stamp: str,
    *,
    idle_s: float = IDLE_S,
    after_s: float = AFTER_S,
    interval_s: float = INTERVAL_S,
    env: Mapping[str, str] | None = None,
    meter: Callable[[], write_meter.WriteReading] = write_meter.read,
    machine: Callable[[], Machine] = read_machine,
    sleep: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    """Run one step in `step_dir`, which must not exist and is removed once the meter has read the step's end, so the window from the meter's reading just before the child's spawn to its reading at the end holds the machine reading before the spawn and the build, whose payloads go through pipes with no path (`run_piped`), and neither the directory's making, with its links (`route`), nor its removal, and return its measured fields, everything a line holds but the alphabet, the flags and the provenance (the module docstring lists them). A payload whose bytes received differ from the bytes the kernel answers it wrote stops the run (`counts`). `meter`, `machine` and `sleep` are the write meter, the machine reading and the wait, which a test replaces."""
    arguments = step_arguments(binary, spec_path, step_dir, configs, stamp, flags)
    try:
        route(step_dir, configs)
        idle = None
        if idle_s > 0:
            idle = meter()
            sleep(idle_s)
        start = meter()
        arguments, child, scanned = run_piped(
            arguments, configs, scan, env=env, interval=interval_s, machine=machine
        )
        end = meter()
    finally:
        shutil.rmtree(step_dir, ignore_errors=True)
    rate = None if idle is None else idle_rate(idle, start)
    answers = check_child(child, configs, arguments)
    digests = {config: answer["digest"] for config, answer in answers.items()}
    kinds = cache_lines(child.stderr)
    windows: dict[str, list[int]] = {}
    for config in configs:
        payload = kernel_exec.windows_payload(step_dir, config)
        windows[config] = list(counts(scanned[config], payload, answers[config]["windows_bytes"]))
    after: dict[str, object] | None = None
    if after_s > 0:
        sleep(after_s)
        later = meter()
        swapouts = _difference(child.begin.swapouts, machine().swapouts)
        after = write_fields(start, later, rate, swapouts)
    return {
        "wall_s": round(child.wall, 3),
        "cpu_s": round(child.cpu, 3),
        "peak_resident": child.peak_resident,
        "peak_footprint": child.peak_footprint,
        "samples": len(child.samples),
        "interval_s": interval_s,
        **moments(child),
        "rendezvous": rendezvous(child, kinds["stats"]),
        "windows": windows,
        "digests": digests,
        "phases": {match.group(1): float(match.group(2)) for match in INNER_LINE.finditer(child.stderr)},
        **kinds,
        "written": {
            "idle_s": idle_s,
            "idle_rate": None if rate is None else round(rate),
            "end": write_fields(start, end, rate, _difference(child.begin.swapouts, child.end.swapouts)),
            "after_s": after_s,
            "after": after,
        },
    }


def empty_tree(tree: Path) -> None:
    """Make the series' tree at `tree` and empty it of what an earlier run left. A symbolic link at `tree` is refused, since emptying it would empty whatever it names."""
    if tree.is_symlink():
        raise SystemExit(
            f"{tree} is a symbolic link; the memory series empties its tree and will not follow one"
        )
    tree.mkdir(parents=True, exist_ok=True)
    for path in tree.iterdir():
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
        else:
            path.unlink()


def prepare_tree(tree: Path, binary: Path) -> Path:
    """Empty the series' tree (`empty_tree`), copy `binary` into it, and return the copy, run once with no arguments so its first-exec scan is over before the step's clock starts."""
    empty_tree(tree)
    copy = tree / BINARY_NAME
    shutil.copy2(binary, copy)
    subprocess.run([str(copy)], capture_output=True, check=False)
    return copy


def _alphabet_size(spec: ResolvedSpec) -> dict[str, int]:
    """The line's `runes`, `letters` and `ligs`: how many runes `spec` holds, and how many of them are letters and how many ligatures."""
    letters = sum(1 for rune in spec.runes.values() if not rune.sequence)
    return {"runes": len(spec.runes), "letters": letters, "ligs": len(spec.runes) - letters}


class Record:
    """The record at `path` as a run rewrites it: making one empties the file, and `add` writes the run's line as its one line. Each write makes the file's directory when it is missing."""

    def __init__(self, path: Path) -> None:
        self._path = path
        self._write("")

    def add(self, line: str) -> None:
        self._write(f"{line}\n")

    def _write(self, text: str) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._path.write_text(text, encoding="utf-8")


def _head() -> str | None:
    done = subprocess.run(
        ["git", "-C", str(ROOT), "describe", "--always", "--dirty", "--abbrev=8", "--exclude=*"],
        capture_output=True,
        text=True,
        check=False,
    )
    return done.stdout.strip() or None


def _warn(text: str) -> None:
    print(f"[warn] {text}", file=sys.stderr, flush=True)


def _progress(text: str) -> None:
    print(f"memory series: {text}", file=sys.stderr, flush=True)


def out_path() -> str:
    """The default record of a run with the programs this process runs, one a language, so that a series over the Blood kernel leaves the Rust kernel's record as it is."""
    return BLOOD_OUT_PATH if programs.blood() else OUT_PATH


def parse_arguments(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m engine.tools.memory_series",
        description="Measure what the table build holds in memory, takes in CPU time and writes to disk on the whole alphabet, once a run, writing nothing but its record.",
    )
    parser.add_argument(
        "--configs",
        help="the settlement configurations to build, comma-separated; every one by default",
    )
    parser.add_argument(
        "--kernel-threads",
        type=int,
        help="the table build's width; by default the one a bare run_build derives",
    )
    parser.add_argument(
        "--scratch-beside-default",
        type=int,
        help="at most how many deltas start from scratch beside default; by default as a bare run_build decides",
    )
    parser.add_argument(
        "--idle-seconds",
        type=float,
        default=IDLE_S,
        help=f"how long the device is read idle before the measured build, for device_net (default {IDLE_S:g}; 0 reads none)",
    )
    parser.add_argument(
        "--after-seconds",
        type=float,
        default=AFTER_S,
        help=f"how long after the measured build the meter is read again (default {AFTER_S:g}; 0 reads it only at the end)",
    )
    parser.add_argument(
        "--interval",
        type=float,
        default=INTERVAL_S,
        help=f"seconds between the sampler's readings of the build and the machine (default {INTERVAL_S:g})",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=ROOT / out_path(),
        help=f"the record to write, its directory made when missing (default {out_path()})",
    )
    args = parser.parse_args(argv)
    if args.kernel_threads is not None and args.kernel_threads < 1:
        parser.error("--kernel-threads must be at least 1")
    if args.scratch_beside_default is not None and args.scratch_beside_default < 0:
        parser.error("--scratch-beside-default must be zero or more")
    if args.idle_seconds < 0 or args.after_seconds < 0:
        parser.error("--idle-seconds and --after-seconds must be zero or more")
    if args.interval <= 0:
        parser.error("--interval must be more than zero")
    return args


def _warn_meter(name: str, written: Mapping[str, Any]) -> None:
    for label in ("end", "after"):
        block = written[label]
        if block is None:
            continue
        if block["basis"] != "own":
            _warn(f"{name} {label}: the write meter read the {block['basis']} basis, not own")
        if "warning" in block:
            _warn(f"{name} {label}: {block['warning']}")


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_arguments(argv)
    if spec_load.RUNES_ENV in os.environ:
        raise SystemExit(
            f"the memory series refuses: {spec_load.RUNES_ENV} is set ({os.environ[spec_load.RUNES_ENV]!r}), "
            f"which narrows the alphabet, and the series measures the whole alphabet; unset it"
        )
    with artifact_cycle.stop_signals():
        try:
            return run_series(args)
        except artifact_cycle.CycleStopped as stopped:
            return 128 + stopped.signum


def run_series(args: argparse.Namespace) -> int:
    """Hold the series' lock (`store_lock.hold_flock` on `<tree>.lock`), refusing when another run holds it, then build the kernel, prepare the tree and its spec dump, measure the step and record its line."""
    configs = configs_from(args.configs) if args.configs else list(conform.SETTLEMENT_CONFIGS)
    tree = ROOT / TREE_PATH
    lock = store_lock.lock_path_for(tree)
    with ExitStack() as held:
        try:
            held.enter_context(store_lock.hold_flock(lock, blocking=False))
        except store_lock.LockBusy:
            raise SystemExit(f"another memory series holds {lock} and is using {tree}") from None
        spec = spec_load.load_default_spec()
        size = _alphabet_size(spec)
        kernel_exec.cargo_build()
        binary = prepare_tree(tree, kernel_exec.BINARY)
        spec_path = tree / SPEC_DUMP
        kernel_io.write_spec(spec, spec_path)
        flags = bare_flags(
            configs,
            threads=args.kernel_threads,
            scratch=args.scratch_beside_default,
        )
        env = {**os.environ, **kernel_exec.KERNEL_ALLOCATOR_ENVIRONMENT} if sys.platform == "darwin" else None
        head = _head()
        language = (
            {programs.LABEL: blood_build.language_version(kernel_exec.REPO_ROOT)} if programs.blood() else {}
        )
        record = Record(args.out)
        os.sync()
        time.sleep(SETTLE_S)
        _progress(
            f"the {programs.LANGUAGE} kernel, {size['runes']} runes: {args.idle_seconds:g} s idle, the build, then {args.after_seconds:g} s before the meter's last reading"
        )
        measured = measure_step(
            binary,
            spec_path,
            tree / TABLES,
            configs,
            flags,
            f"{STAMP_PREFIX}{size['runes']}",
            idle_s=args.idle_seconds,
            after_s=args.after_seconds,
            interval_s=args.interval,
            env=env,
        )
        _warn_meter(TABLES, measured["written"])
        line: dict[str, object] = {
            "step": TABLES,
            **language,
            **size,
            "configs": list(configs),
            **asdict(flags),
            "modes": " ".join(kernel_exec.mode_flags()) or "default modes",
            **measured,
            "alphabet": sorted(spec.runes),
            "cpus": memory_budget.usable_cores(),
            "ram": memory_budget.total_memory_bytes(),
            "head": head,
            "finished_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        }
        text = json.dumps(line)
        print(text, flush=True)
        record.add(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
