"""Hold `ams-build build-tables` (`engine/build-rs/src/table_build.rs`, whose module docs specify the requests, the run, the lines and the answers), which drives one table build in the build crate, to the Python it stands beside, `run_build.build_tables` and `run_build.settle_table_reuse`. Over the same spec, the same directory and the same record, the two run the kernel or reuse the tables for the same reason, take the same route for every configuration, print the same lines but for the seconds and the sizes of packed bytes, answer the same table digests, and leave the same files.

What is the same is stated by `contents`: the settlement and join tables byte for byte; every part and head file by what it unpacks to; every windows head and the table-reuse record byte for byte once the size and the SHA-256 of each gzip file are masked, since the two compressors pack the same bytes differently, each masked value first held to the file it is of, as each packed size a side prints is held to its own files (`printed_sizes`), and the text around the masked values to `json.dumps`'s own; and each configuration's rows, materialized over its parts by the Python reader. A name one side leaves and the other does not is a difference.

`request_document` writes the binary's request as `build_tables` makes the same choices. `python_side` and `crate_side` each run one `Step` into a directory of its own and return a `Side`; both settle the record of a build that ends well. What only the binary answers, the reason its kernel ran and each configuration's route, reason, part and payload bytes, is held to the lines it printed, which are the Python's, and to the files (`held_answer`). `run_sequence` runs `sequence`'s steps, first build to last, over one alphabet: a build of nothing, one with nothing moved, a reuse, an edit to the runes, builds back and forth over that edit until the pass folds, a corrupted part, a torn head file, a miss for each line of the key, a lost record, and `--fresh-tables`. Then each side builds once more over the other's directory, so each reads what the other wrote; and `unusual`'s steps follow, the builds no build of the font makes: one with no table-reuse key, one with no stamp, which commits no head and for which the Python prints a line for each commit it does not make where the binary prints none, and ones of a narrowed set of configurations, with `default` and without. `ALPHABETS` are the mini fixture and every alphabet of the fault kit's manifest, and a kernel run over any of them takes seconds.

`stopped` sends the binary a SIGTERM while the real kernel runs, and `unwritable` closes the directory to it at the same point, so that a payload's reader fails; after each the heads and the files they list are the previous build's, no kernel is left, and the next build runs. `reused` compares the reuse path alone over a clone of a build directory of the whole alphabet, whose record is first given this checkout's key: neither side may run a kernel there, since a table build of the whole alphabet takes gigabytes, so both are given a kernel that only refuses. A pass there writes no part, so each part is held to the build directory's own bytes and no rows are materialized.

Each binary is watched (`parity_harness.Watchdog`): one that runs past `WATCH_SECONDS` or holds more than `WATCH_RESIDENT_LIMIT` resident is killed, and the time limit stands when no resident set reads.

`uv run python -m engine.tools.table_build_parity --out <dir> [--alphabet <name>]… [--build <dir>]` runs the sequence and the two stops over the mini fixture and every fault-kit alphabet, or the ones named (`mini`, or an alphabet's runes joined by commas), and with `--build` the reuse path over a clone of that build directory, which it only reads; `--build` and `--out` may not hold one another. It prints a line for each step, each difference under it, and the binary's peaks, and exits 1 when any step differs. `engine/test_table_build_parity.py` runs the mini fixture's.
"""

from __future__ import annotations

import argparse
import contextlib
import dataclasses
import gzip
import hashlib
import io
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from engine.pipeline import (
    build_exec,
    conform,
    fixtures,
    kernel_exec,
    kernel_io,
    row_delta,
    run_build,
    spec_load,
)
from engine.pipeline import table as table_module
from engine.pipeline.model import ResolvedSpec
from engine.tools import parity_harness as harness
from engine.tools import console, cycle_paths, peak_rss

REPO_ROOT = Path(__file__).resolve().parents[2]
REQUEST_FORMAT = "ams-table-build-request/1"
SETTLE_FORMAT = "ams-table-settle-request/1"
ANSWER_FORMAT = "ams-table-build/1"
SETTLE_ANSWER_FORMAT = "ams-table-settle/1"
ANSWER_KEYS = (
    "format",
    "reused",
    "why",
    "configs",
    "lines",
    "kernel",
    "driver",
    "pending",
)
CONFIG_KEYS = ("config", "digest", "route", "reason", "wrote", "windows_bytes")
FAULTS = REPO_ROOT / "engine" / "perf" / "faults.yaml"

WATCH_SECONDS = 180.0
WATCH_RESIDENT_LIMIT = 2_000_000_000
THREADS = 2
GRACE_SECONDS = 20.0
# The most builds back and forth over an edit before the pass's fold, which the segment cap brings at the latest.
MOST_TOGGLES = row_delta.SEGMENT_CAP + 2

_SIZES = re.compile(r"\b(packed_bytes|head_file_bytes)=\d+")
_KEY_LINES = ("format", "spec", "binary", "structure", "driver", "configs", "modes")


class ParityError(RuntimeError):
    """A run whose answer or exit is not what `table_build.rs` specifies, or files that contradict their own head or record."""


@dataclass
class Side:
    """What one side came to on one step: its answer's facts, or the refusal that ended it; the lines it printed but the kernel's own, which `phase_lines` holds, each side having printed them as its kernel wrote them; and the binary's peaks, None for the Python."""

    refusal: str | None
    reused: bool
    digests: dict[str, str]
    lines: list[str]
    phase_lines: list[str]
    counts: list[str]
    peaks: peak_rss.ReapedPeaks | None = None


@dataclass
class Step:
    """One build of a sequence: its spec, its stamp, whether it is told to run the kernel, and what is done to each side's directory before it."""

    label: str
    spec: ResolvedSpec
    stamp: str | None
    force: bool = False
    # Whether the build has a table-reuse key, which one with no stamp may not.
    keyed: bool = True
    configs: tuple[str, ...] = conform.SETTLEMENT_CONFIGS
    prepare: Callable[[Path], None] | None = None
    # What the console says of the kernel's run, for a step made to reach it; None where the step reuses the tables, and "" where it is not held.
    why: str | None = ""


@dataclass
class Compared:
    label: str
    differences: list[str]
    crate: Side
    lines: list[str] = field(default_factory=list)


def alphabets() -> dict[str, tuple[str, ...]]:
    """Each alphabet of the fault kit's manifest, once, by its runes joined by commas."""
    rows = yaml.safe_load(FAULTS.read_text())["rows"]
    found = {tuple(sorted(row["alphabet"])) for row in (rows.values() if isinstance(rows, dict) else rows)}
    return {",".join(runes): runes for runes in sorted(found)}


def alphabet_spec(name: str) -> ResolvedSpec:
    if name == "mini":
        return fixtures.mini_spec()
    return spec_load.narrowed(spec_load.load_default_spec(), name.split(","))


def edited(spec: ResolvedSpec) -> ResolvedSpec:
    """`spec` without its runes' extend and contract records, and without the resolves that arbitrate among records: an edit that moves rows of the tables and leaves every formation question answerable. A spec with none of those records loses its last rune that no ligature holds instead."""
    runes = {
        name: dataclasses.replace(rune, policy=dataclasses.replace(rune.policy, extend=(), contract=()))
        for name, rune in spec.runes.items()
    }
    if any(rune.policy.extend or rune.policy.contract for rune in spec.runes.values()):
        return dataclasses.replace(spec, runes=runes)
    held = {part for rune in spec.runes.values() for part in rune.sequence or ()}
    dropped = [name for name, rune in spec.runes.items() if name not in held and rune.sequence is None][-1]
    return dataclasses.replace(spec, runes={name: rune for name, rune in runes.items() if name != dropped})


def request_document(
    spec: ResolvedSpec,
    spec_path: Path,
    directory: Path,
    claims: Path,
    stamp: str | None,
    *,
    force: bool = False,
    keyed: bool = True,
    configs: Sequence[str] = conform.SETTLEMENT_CONFIGS,
    kernel: Path | None = None,
) -> dict[str, Any]:
    """The binary's request for the build `build_tables(spec, directory, stamp, THREADS, configs=configs, reuse=TableReuse(force))` makes, or with no `reuse` where `keyed` is false, its dump at `spec_path` and `claims` in the cycle directory's place."""
    configs = tuple(configs)
    from_scratch = "default" not in configs
    threads = run_build._table_build_threads(THREADS, len(configs), from_scratch=from_scratch)
    record = run_build.table_build_record(spec, threads)
    digest = hashlib.sha256(kernel_io.spec_bytes(spec)).hexdigest()
    return {
        "format": REQUEST_FORMAT,
        "kernel": str(kernel_exec.BINARY if kernel is None else kernel),
        "relink_lock": str(kernel_exec.LOCK_PATH),
        "spec": str(spec_path),
        "directory": str(directory),
        "claims": str(claims),
        "configs": list(configs),
        "settlement_configs": list(conform.SETTLEMENT_CONFIGS),
        "inputs": stamp,
        "threads": threads,
        "scratch_beside_default": kernel_exec.deltas_from_scratch(
            threads, configs=len(configs), from_scratch=from_scratch
        ),
        "modes": list(kernel_exec.mode_flags()),
        "seconds": {
            "kernel": min(
                WATCH_SECONDS,
                kernel_exec.build_tables_timeout(len(conform.spec_alphabet(spec))),
            ),
            "relink": WATCH_SECONDS,
            "grace": GRACE_SECONDS,
        },
        "record": dataclasses.asdict(record),
        "reuse": (
            {
                "force": force,
                "lines": run_build.table_reuse_lines(digest, configs, record.structure),
            }
            if keyed
            else None
        ),
    }


def start(arguments: Sequence[str]) -> subprocess.Popen:
    build_exec.ensure_built()
    return build_exec.spawn(["build-tables", *arguments], stdin=subprocess.DEVNULL)


def finish(
    process: subprocess.Popen,
    *,
    seconds: float = WATCH_SECONDS,
    most_bytes: int = WATCH_RESIDENT_LIMIT,
) -> tuple[bytes, str, peak_rss.ReapedPeaks, int]:
    """Drain `process` and reap it, watched, and return its stdout, its stderr, its peaks and its exit status. Raises `harness.Watched` for one the watchdog killed."""
    watchdog = harness.Watchdog(seconds, most_bytes)
    drained: dict[str, bytes] = {}

    def drain(name: str, stream: Any) -> None:
        drained[name] = stream.read()

    try:
        watchdog.watch(process, "ams-build build-tables")
        threads = [
            threading.Thread(target=drain, args=(name, getattr(process, name)), daemon=True)
            for name in ("stdout", "stderr")
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        peaks = peak_rss.reap_peaks_bytes(process)
        if process.returncode is None:
            process.wait()
    except BaseException:
        process.kill()
        process.wait()
        raise
    finally:
        watchdog.close()
        for stream in (process.stdout, process.stderr):
            if stream is not None:
                stream.close()
    watchdog.check()
    assert process.returncode is not None
    return (
        drained["stdout"],
        drained["stderr"].decode(errors="replace"),
        peaks,
        process.returncode,
    )


def _one_line(stdout: bytes, form: str, keys: Sequence[str]) -> dict[str, Any]:
    text = stdout.decode()
    try:
        answer = json.loads(text)
    except ValueError:
        answer = None
    if (
        not isinstance(answer, dict)
        or text.count("\n") != 1
        or not text.endswith("\n")
        or tuple(answer) != tuple(keys)
        or answer["format"] != form
    ):
        raise ParityError(f"build-tables answered what table_build.rs does not specify: {text[:300]!r}")
    return answer


def decode_answer(stdout: bytes, configs: Sequence[str], *, keyed: bool = True) -> dict[str, Any]:
    """A build's answer line, held to `table_build.rs`'s specification: its keys in order, one entry a configuration in the order asked for, a digest and, for a run of the kernel, a payload each, a reuse with neither a kernel nor a payload, and for a build with no key (`keyed`) neither a reason nor a record. Raises `ParityError` for any other."""
    answer = _one_line(stdout, ANSWER_FORMAT, ANSWER_KEYS)
    entries = answer["configs"]
    if [entry.get("config") for entry in entries] != list(configs) or any(
        tuple(entry) != CONFIG_KEYS or not re.fullmatch(r"[0-9a-f]{64}", entry["digest"]) for entry in entries
    ):
        raise ParityError(f"build-tables answered other configurations than {list(configs)}: {entries!r}")
    ran = not answer["reused"]
    if (
        any((entry["windows_bytes"] is not None) != ran for entry in entries)
        or (answer["kernel"] is not None) != ran
        or (answer["why"] is not None) != (ran and keyed)
        or (not keyed and answer["pending"] is not None)
    ):
        raise ParityError(f"build-tables answered a reuse and a kernel run at once: {stdout[:300]!r}")
    return answer


_PRINTED_SIZES = re.compile(r"(?:packed_bytes=(\d+) )?head_file_bytes=(\d+)")


def printed_sizes(directory: Path, lines: Sequence[str]) -> None:
    """Hold the packed sizes each `[t] pack_windows[<config>]` line of `lines` prints, which `masked` leaves out of the comparison, to `directory`'s own files: the part the build wrote, which is the last its head lists, and the head file. Raises `ParityError` for any other."""
    for line in lines:
        config = re.match(r"\[t\] pack_windows\[(.+?)\] ", line)
        if config is None:
            continue
        head = table_module.windows_head(directory, config[1])
        sizes = _PRINTED_SIZES.search(line)
        if sizes is None:
            raise ParityError(f"a commit's line prints no head file's size: {line}")
        printed = (None if sizes[1] is None else int(sizes[1]), int(sizes[2]))
        part = head.parts[-1].name if " wrote=head " not in line else None
        found = (
            None if part is None else (directory / part).stat().st_size,
            table_module.windows_head_file(directory, config[1]).stat().st_size,
        )
        if printed != found:
            raise ParityError(f"{config[1]}'s files are of {found} bytes, where its line says {line}")


def _payload_bytes(directory: Path, config: str, wrote: str, rows_bytes: int) -> int:
    """The bytes of the window payload `config`'s files under `directory` were written from: a base is its payload as it came, and any other payload is the head line, which the head file holds, and the `rows_bytes` that follow it."""
    head = table_module.windows_head(directory, config)
    name = head.base.name if wrote == "base" else head.stamps[table_module.HEAD_FILE_STAMP]["name"]
    unpacked = len(gzip.decompress((directory / name).read_bytes()))
    return unpacked if wrote == "base" else unpacked + rows_bytes


def held_answer(directory: Path, answer: Mapping[str, Any], lines: Sequence[str], *, stamped: bool) -> None:
    """Hold what `answer` says of its run to `lines`, what the run printed, and to `directory`'s files: the reason the kernel ran, or that none did; and for each configuration the route, the reason and the part its `[t] pack_windows[<config>]` line tells, and its payload's bytes (`_payload_bytes`). A build with no stamp commits nothing, so it has no line and no file to hold them to, and answers a payload alone. Raises `ParityError` for any other."""
    said = [line for line in lines if line.startswith("kernel_build_tables: ")]
    why = answer["why"]
    if said != ([] if why is None else [f"kernel_build_tables: running the crate: {why}"]):
        raise ParityError(f"build-tables answered the reason {why!r}, and printed {said!r}")
    commits = {
        found[1]: dict(re.findall(r"(\w+)=(\S+)", line))
        for line in lines
        if (found := re.match(r"\[t\] pack_windows\[(.+?)\] ", line))
    }
    for entry in answer["configs"]:
        config = entry["config"]
        answered = {name: entry[name] for name in ("route", "reason", "wrote", "windows_bytes")}
        if not stamped:
            if [*answered.values()][:3] != [None] * 3 or not answered["windows_bytes"] > 0:
                raise ParityError(f"build-tables made no commit and answered {config} {answered!r}")
            continue
        if config not in commits:
            raise ParityError(f"no line tells {config}'s commit")
        told = commits[config]
        wrote = told["wrote"]
        found = {
            "route": "base" if wrote == "base" else "segment",
            "reason": told.get("reason"),
            "wrote": wrote,
            "windows_bytes": (
                None
                if answer["reused"]
                else _payload_bytes(directory, config, wrote, int(told.get("rows_bytes", 0)))
            ),
        }
        if answered != found:
            raise ParityError(
                f"build-tables answered {config} {answered!r}, where its lines and files say {found!r}"
            )


def crate_side(
    step: Step,
    directory: Path,
    work: Path,
    *,
    kernel: Path | None = None,
    seconds: float = WATCH_SECONDS,
    most_bytes: int = WATCH_RESIDENT_LIMIT,
) -> Side:
    """Run `step` through the binary into `directory`, and settle the record of a build that ends well."""
    work.mkdir(parents=True, exist_ok=True)
    spec_path, request_path = work / "spec.json", work / "request.json"
    spec_path.write_bytes(kernel_io.spec_bytes(step.spec))
    request = request_document(
        step.spec,
        spec_path,
        directory,
        work / "claims",
        step.stamp,
        force=step.force,
        keyed=step.keyed,
        configs=step.configs,
        kernel=kernel,
    )
    request_path.write_text(json.dumps(request))
    with harness.counting(work / "counts"):
        stdout, stderr, peaks, status = finish(
            start(["--timings", str(request_path)]),
            seconds=seconds,
            most_bytes=most_bytes,
        )
        lines = stderr.splitlines()
        if status != 0:
            refusal = "\n".join(line.removeprefix("ams-build: ") for line in lines[-1:])
            return Side(refusal, False, {}, lines[:-1], [], counted(work / "counts"), peaks)
        answer = decode_answer(stdout, request["configs"], keyed=step.keyed)
        printed_sizes(directory, lines)
        held_answer(directory, answer, lines, stamped=step.stamp is not None)
        if step.keyed:
            settle = {
                "format": SETTLE_FORMAT,
                "directory": str(directory),
                "lines": request["reuse"]["lines"],
                "pending": answer["pending"],
            }
            request_path.write_text(json.dumps(settle))
            stdout, stderr, _, status = finish(start(["--settle", str(request_path)]))
            if status != 0:
                raise ParityError(f"build-tables --settle exited {status}: {stderr}")
            settled = _one_line(stdout, SETTLE_ANSWER_FORMAT, ("format", "recorded", "why"))
            if settled["recorded"] is not True:
                raise ParityError(f"build-tables --settle recorded nothing: {settled['why']}")
            lines += stderr.splitlines()
    kernels = answer["lines"][:-1]
    if kernels != [line for line in lines if line in set(kernels)]:
        raise ParityError(f"the kernel's lines were not printed as it wrote them: {lines!r}")
    lines = [line for line in lines if line not in set(kernels)]
    return Side(
        None,
        answer["reused"],
        {entry["config"]: entry["digest"] for entry in answer["configs"]},
        lines,
        answer["lines"],
        counted(work / "counts"),
        peaks,
    )


@contextlib.contextmanager
def _claims(directory: Path) -> Iterator[None]:
    """Run one Python pass with `directory` in the cycle directory's place and no fold claimed, as a process of its own would start."""
    with harness.replaced(cycle_paths, "CYCLE_VAR", directory):
        row_delta._process_claims.pop(directory, None)
        yield


# The lines `run_build.build_tables` prints for the commits a build with no stamp does not make.
_UNMADE_COMMIT = re.compile(r"\[t\] pack_windows|\[progress\] \d+/\d+ packed configurations")


def python_side(step: Step, directory: Path, work: Path) -> Side:
    """Run `step` through `run_build.build_tables` into `directory`, and settle the record of a build that ends well."""
    work.mkdir(parents=True, exist_ok=True)
    printed, kernels = io.StringIO(), io.StringIO()
    reuse = run_build.TableReuse(force=step.force) if step.keyed else None
    digests: dict[str, str] = {}
    refusal = None
    run_build._build_phase_lines.clear()
    with (
        harness.counting(work / "counts"),
        _claims(work / "claims"),
        contextlib.redirect_stdout(printed),
        contextlib.redirect_stderr(kernels),
    ):
        try:
            _, digests = run_build.build_tables(
                step.spec, directory, step.stamp, THREADS, configs=step.configs, reuse=reuse
            )
            if reuse is not None:
                run_build.settle_table_reuse(directory, reuse, step.spec)
        except (OSError, ValueError, kernel_exec.KernelRunError) as error:
            refusal = str(error)
    if refusal is None and kernels.getvalue().splitlines() != run_build._build_phase_lines[:-1]:
        raise ParityError(f"the Python printed other lines to stderr than its kernel's: {kernels.getvalue()}")
    lines = printed.getvalue().splitlines()
    if step.stamp is None:
        lines = [line for line in lines if not _UNMADE_COMMIT.match(line)]
    elif refusal is None:
        printed_sizes(directory, lines)
    return Side(
        refusal,
        reuse is not None and reuse.reused,
        digests,
        lines,
        list(run_build._build_phase_lines),
        counted(work / "counts"),
    )


def counted(counts: Path) -> list[str]:
    """What the pass's writes were counted as, without the bytes, which are of packed files; a `rewritten` line keeps the output it names."""
    return sorted(
        line if line.startswith("rewritten\t") else line.split("\t")[0]
        for line in counts.read_text().splitlines()
    )


def masked(line: str) -> str:
    """A printed line with what may differ between the two masked: the seconds and the peaks, and the sizes of packed bytes."""
    return _SIZES.sub(r"\1=*", harness.masked(line))


def ordered(lines: Sequence[str]) -> list[str]:
    """`lines` masked, in an order both sides share: as printed through `[t] kernel_build_tables`, and sorted after it, where the Python's pools end in any order."""
    lines = [masked(line) for line in lines]
    after = next(
        (place + 1 for place, line in enumerate(lines) if line.startswith("[t] kernel_build_tables ")),
        len(lines),
    )
    return lines[:after] + sorted(lines[after:])


def labels(lines: Sequence[str]) -> list[str]:
    """The label of each phase line and the names of its tokens, in the order printed."""
    named = []
    for line in lines:
        timed = console.INNER_LINE.match(line)
        if timed is None:
            named.append(line)
            continue
        label, _seconds, tail = timed.groups()
        named.append(" ".join([label, *(token.partition("=")[0] for token in (tail or "").split())]))
    return named


def _masked_head(directory: Path, name: str) -> str:
    """A windows head's text with the size and the SHA-256 of each file it records masked, each first held to the file, and the text to the one layout, so that what is masked is all that can differ unseen."""
    text = (directory / name).read_bytes().decode()
    head = json.loads(text)
    if text != json.dumps(head, indent=1) + "\n":
        raise ParityError(f"{name} is not laid out as json.dumps lays it out")
    for recorded in (
        head["base"],
        *head["segments"],
        head["stamps"][table_module.HEAD_FILE_STAMP],
    ):
        path = directory / recorded["name"]
        if recorded["size"] != path.stat().st_size or recorded["sha256"] != row_delta.file_sha256(path):
            raise ParityError(f"{name} records another {recorded['name']} than the one on disk")
        recorded["size"], recorded["sha256"] = 0, ""
    return json.dumps(head, indent=1) + "\n"


def _masked_record(directory: Path) -> str:
    """The table-reuse record's text with the SHA-256 of each gzip file and windows head masked, each first held to the file."""
    path = directory / run_build.TABLE_REUSE_FILENAME
    text = path.read_bytes().decode()
    record = json.loads(text)
    if text != json.dumps(record, indent=1) + "\n":
        raise ParityError(f"{path.name} is not laid out as json.dumps lays it out")
    for name, digest in record["files"].items():
        if digest != row_delta.file_sha256(directory / name):
            raise ParityError(f"{path.name} records another {name} than the one on disk")
        if name.startswith("windows-"):
            record["files"][name] = ""
    return json.dumps(record, indent=1)


def contents(directory: Path, *, parts_kept: bool = False) -> dict[str, str]:
    """Every file under `directory` by name, as what the module docstring says of it: a digest of its bytes, of what it unpacks to, or of its masked text; and each configuration's materialized rows. With `parts_kept`, for a pass that writes no part over a directory of the whole alphabet, whose rows take many minutes to materialize, a part is held by its own bytes and no rows are read."""

    def digest(data: bytes) -> str:
        return hashlib.sha256(data).hexdigest()

    held = {}
    for path in sorted(directory.iterdir()):
        name = path.name
        if name == run_build.TABLE_REUSE_FILENAME:
            held[name] = _masked_record(directory)
        elif name.endswith(".head"):
            held[name] = _masked_head(directory, name)
            if parts_kept:
                continue
            config = name.removeprefix("windows-").removesuffix(".tsv.gz.head")
            rows = hashlib.sha256()
            for line in table_module.materialized_windows(directory, config, sha256=True):
                rows.update(line)
            held[f"{config}'s rows"] = rows.hexdigest()
        elif parts_kept and name.endswith((".base", ".delta")):
            held[name] = row_delta.file_sha256(path)
        elif name.startswith("windows-"):
            held[name] = digest(gzip.decompress(path.read_bytes()))
        else:
            held[name] = digest(path.read_bytes())
    return held


def side_differences(python: Side, crate: Side) -> list[str]:
    differences = []
    for what, ours, theirs in (
        ("refusal", python.refusal, crate.refusal),
        ("reused", python.reused, crate.reused),
        ("digests", python.digests, crate.digests),
        ("lines", ordered(python.lines), ordered(crate.lines)),
        ("phase lines", labels(python.phase_lines), labels(crate.phase_lines)),
        ("counts", python.counts, crate.counts),
    ):
        if ours != theirs:
            differences.append(f"{what}: Python {ours!r}, crate {theirs!r}")
    return differences


def content_differences(python: Mapping[str, str], crate: Mapping[str, str]) -> list[str]:
    return [
        f"{name}: Python {python.get(name, 'has none')}, crate {crate.get(name, 'has none')}"
        for name in sorted({*python, *crate})
        if python.get(name) != crate.get(name)
    ]


def compare_step(step: Step, python_dir: Path, crate_dir: Path, work: Path) -> Compared:
    """Run `step` on both sides, each into its own directory, and return what differs, the reason the kernel ran among it."""
    sides = {}
    for name, directory, run in (
        ("python", python_dir, python_side),
        ("crate", crate_dir, crate_side),
    ):
        if step.prepare is not None:
            step.prepare(directory)
        sides[name] = run(step, directory, work / name)
    differences = side_differences(sides["python"], sides["crate"])
    differences += content_differences(contents(python_dir), contents(crate_dir))
    said = [line for line in sides["python"].lines if line.startswith("kernel_build_tables: ")]
    if step.why is None and said:
        differences.append(f"the step was made to reuse the tables, and the kernel ran: {said[0]}")
    elif step.why and said != [f"kernel_build_tables: running the crate: {step.why}"]:
        differences.append(f"the step was made to run the kernel for {step.why!r}, and said {said!r}")
    return Compared(step.label, differences, sides["crate"], sides["python"].lines)


def _edit_record(directory: Path, edit: Callable[[dict[str, Any]], None]) -> None:
    path = directory / run_build.TABLE_REUSE_FILENAME
    record = json.loads(path.read_text())
    edit(record)
    path.write_text(json.dumps(record, indent=1) + "\n")


def _first_part(directory: Path, config: str) -> Path:
    return directory / table_module.windows_head(directory, config).base.name


def _tear(path: Path) -> None:
    data = bytearray(path.read_bytes())
    data[len(data) // 2] ^= 0xFF
    path.write_bytes(data)


def _moved(name: str) -> Callable[[Path], None]:
    def prepare(directory: Path) -> None:
        def edit(record: dict[str, Any]) -> None:
            record["lines"][name] = "moved"

        _edit_record(directory, edit)

    return prepare


def sequence(spec: ResolvedSpec) -> Iterator[Step]:
    """The steps of one alphabet's comparison but the builds that bring the fold, which `run_sequence` puts after the edit."""
    yield Step("first", spec, "fp-1", why="no green build recorded the tables on disk")
    yield Step("unchanged", spec, "fp-2", force=True, why="--fresh-tables asks for it")
    yield Step("reused", spec, "fp-3", why=None)
    yield Step(
        "a rune edit",
        edited(spec),
        "fp-4",
        why="the key moved since the last green build: spec",
    )


def spoiled(spec: ResolvedSpec) -> Iterator[Step]:
    """The steps after the fold: each spoils what the step before it left, and the kernel runs again for that reason."""
    config = conform.SETTLEMENT_CONFIGS[1]
    yield Step(
        "a corrupted part",
        spec,
        "fp-5",
        prepare=lambda directory: _tear(_first_part(directory, config)),
    )
    head_file = table_module.windows_head_file(Path(), config).name
    yield Step(
        "a torn head file",
        spec,
        "fp-6",
        prepare=lambda directory: _tear(directory / head_file),
        why=f"{head_file} is not the file the last green build left",
    )
    for name in _KEY_LINES:
        yield Step(
            f"a miss for the key's {name}",
            spec,
            f"fp-{name}",
            prepare=_moved(name),
            why=f"the key moved since the last green build: {name}",
        )
    yield Step(
        "a lost record",
        spec,
        "fp-7",
        prepare=run_build.retract_table_reuse,
        why="no green build recorded the tables on disk",
    )
    yield Step("reused again", spec, "fp-8", why=None)
    yield Step("--fresh-tables", spec, "fp-9", force=True, why="--fresh-tables asks for it")


def unusual(spec: ResolvedSpec) -> Iterator[Step]:
    """The builds no build of the font makes, each over the tables the one before it left."""
    configs = conform.SETTLEMENT_CONFIGS
    yield Step("no key", spec, "fp-11", keyed=False)
    yield Step("no stamp", edited(spec), None, keyed=False)
    yield Step(
        "a narrowed set",
        spec,
        "fp-12",
        configs=configs[:2],
        why="no green build recorded the tables on disk",
    )
    yield Step("the narrowed set reused", spec, "fp-13", configs=configs[:2], why=None)
    yield Step(
        "a narrowed set without default",
        spec,
        "fp-14",
        configs=configs[1:2],
        why="the key moved since the last green build: configs",
    )


def _emptied(directory: Path) -> Path:
    shutil.rmtree(directory, ignore_errors=True)
    directory.mkdir(parents=True)
    return directory


def run_sequence(name: str, spec: ResolvedSpec, work: Path) -> Iterator[Compared]:
    """Compare the two sides over `sequence`, builds back and forth over the edit until a pass folds, `spoiled`, one build of each side over the other's directory, and `unusual`. A sequence that never folds is a difference."""
    python_dir, crate_dir = (
        _emptied(work / "tables-python"),
        _emptied(work / "tables-crate"),
    )
    for step in sequence(spec):
        yield compare_step(step, python_dir, crate_dir, work)
    changed = edited(spec)
    folded = False
    for turn in range(MOST_TOGGLES):
        step = Step(f"back and forth {turn + 1}", (spec, changed)[turn % 2], f"fp-turn-{turn}")
        compared = compare_step(step, python_dir, crate_dir, work)
        folded = any(" reason=fold " in line for line in compared.lines)
        if folded:
            compared.label += ", the fold"
        elif turn + 1 == MOST_TOGGLES:
            compared.differences.append("no pass folded")
        yield compared
        if folded:
            break
    for step in spoiled(spec):
        yield compare_step(step, python_dir, crate_dir, work)
    crossed = Step("each over the other's directory", changed, "fp-10", force=True)
    yield compare_step(crossed, crate_dir, python_dir, work)
    for step in unusual(spec):
        yield compare_step(step, python_dir, crate_dir, work)


def heads(directory: Path) -> dict[str, bytes]:
    """Every windows file under `directory` by name: what a build that does not end leaves as it was."""
    return {path.name: path.read_bytes() for path in directory.iterdir() if path.name.startswith("windows-")}


def _children(pid: int) -> list[int]:
    listed = subprocess.run(["pgrep", "-P", str(pid)], capture_output=True, text=True, check=False)
    return [int(line) for line in listed.stdout.split()]


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def interrupted(
    label: str,
    spec: ResolvedSpec,
    work: Path,
    act: Callable[[int, Path], None],
    status: int,
    told: str,
) -> list[str]:
    """Build `spec`'s tables, start another build of them, call `act` with the binary's pid and the directory once its kernel runs, and return what is wrong with how it ended: another exit status or message, windows files that are not the first build's, a record, a kernel left alive, or a next build that does not run."""
    directory = _emptied(work / "tables")
    first = crate_side(Step("first", spec, "fp-1"), directory, work)
    if first.refusal is not None:
        return [f"{label}: the first build was refused: {first.refusal}"]
    before = heads(directory)
    request = json.loads((work / "request.json").read_text())
    request = request_document(spec, work / "spec.json", directory, work / "claims", "fp-2", force=True)
    (work / "request.json").write_text(json.dumps(request))
    process = start(["--timings", str(work / "request.json")])
    deadline = time.monotonic() + WATCH_SECONDS
    kernels: list[int] = []
    while not kernels and process.poll() is None and time.monotonic() < deadline:
        kernels = _children(process.pid)
    try:
        if kernels:
            act(process.pid, directory)
        stdout, stderr, _, found = finish(process)
    finally:
        directory.chmod(0o755)
    wrong = []
    if not kernels:
        wrong.append("the kernel was never seen to run")
    if found != status or told not in stderr:
        wrong.append(f"it exited {found}, not {status} with {told!r}: {stderr}")
    if stdout:
        wrong.append(f"it answered {stdout!r}")
    if heads(directory) != before:
        wrong.append("the windows files are not the previous build's")
    if (directory / run_build.TABLE_REUSE_FILENAME).exists():
        wrong.append("it left a table-reuse record")
    wrong += [f"its kernel {pid} is still a process" for pid in kernels if _alive(pid)]
    after = crate_side(Step("after", spec, "fp-3"), directory, work)
    if after.refusal is not None or after.reused or after.digests != first.digests:
        wrong.append(f"the next build did not run as the first: {after.refusal}")
    return [f"{label}: {line}" for line in wrong]


def stopped(spec: ResolvedSpec, work: Path) -> list[str]:
    """What is wrong with a run sent a SIGTERM while its kernel runs."""
    return interrupted(
        "a SIGTERM mid-crate",
        spec,
        work,
        lambda pid, _directory: os.kill(pid, signal.SIGTERM),
        128 + signal.SIGTERM,
        "ams-build: stopped by SIGTERM",
    )


def unwritable(spec: ResolvedSpec, work: Path) -> list[str]:
    """What is wrong with a run whose payload readers cannot write while its kernel runs, the directory closed to them: the tables are the ones on disk, which the kernel leaves as they are."""
    return interrupted(
        "a reader that stops",
        spec,
        work,
        lambda _pid, directory: directory.chmod(0o555),
        1,
        "Permission denied",
    )


def _clone_file(source: Path, target: Path) -> None:
    """Copy one file to `target`, as an APFS clone (`cp -c`) where that can be made and as a plain copy where it cannot."""
    if sys.platform == "darwin":
        cloned = subprocess.run(["cp", "-c", str(source), str(target)], capture_output=True, check=False)
        if cloned.returncode == 0:
            return
    shutil.copyfile(source, target)


def reused(build: Path, work: Path, spec: ResolvedSpec | None = None) -> Compared:
    """Compare the reuse path alone over two clones of the build directory `build`, each clone's record first given the key of this checkout and of a kernel that only refuses."""
    work.mkdir(parents=True, exist_ok=True)
    spec = spec_load.load_default_spec() if spec is None else spec
    kernel = work / "refusing-kernel"
    kernel.write_text("#!/bin/sh\necho the reuse path runs no kernel >&2\nexit 1\n")
    kernel.chmod(0o755)
    digest = row_delta.file_sha256(kernel)
    directories = [work / "live-python", work / "live-crate"]
    with (
        harness.replaced(kernel_exec, "binary_sha256", lambda: digest),
        harness.replaced(kernel_exec, "BINARY", kernel),
        harness.replaced(kernel_exec, "ensure_built", lambda: None),
    ):
        record = run_build.table_build_record(spec, THREADS)
        dump = hashlib.sha256(kernel_io.spec_bytes(spec)).hexdigest()
        lines = run_build.table_reuse_lines(dump, conform.SETTLEMENT_CONFIGS, record.structure)
        for directory in directories:
            shutil.rmtree(directory, ignore_errors=True)
            directory.mkdir()
            # The tables and the record alone: the rest of a build directory is other steps'.
            for path in sorted(build.iterdir()):
                if path.name == run_build.TABLE_REUSE_FILENAME or run_build._TABLE_FILE.fullmatch(path.name):
                    _clone_file(path, directory / path.name)
            _edit_record(directory, lambda held: held.update(lines=lines))
        step = Step("the build directory's reuse", spec, "fp-parity", why=None)
        sides = [
            python_side(step, directories[0], work / "python"),
            crate_side(step, directories[1], work / "crate", kernel=kernel),
        ]
    differences = side_differences(*sides)
    if not sides[1].reused:
        differences.append("the crate did not reuse the tables")
    if not differences:
        before, *after = (contents(directory, parts_kept=True) for directory in (build, *directories))
        differences += content_differences(*after)
        # The re-stamp writes heads and head files alone.
        differences += [
            f"{name}: not the build directory's"
            for name in after[0]
            if before.get(name) != after[0][name] and not name.endswith((".head", ".head.json.gz", ".json"))
        ]
    return Compared(step.label, differences, sides[1], sides[0].lines)


def _report(name: str, compared: Compared) -> bool:
    peaks = compared.crate.peaks
    footprint = (
        "" if peaks is None or peaks.footprint is None else f", footprint {peaks.footprint / 1e6:.0f} MB"
    )
    verdict = "same" if not compared.differences else "DIFFERS"
    ended = "reused" if compared.crate.reused else (compared.crate.refusal or "built")
    print(f"{name}, {compared.label}: {verdict} ({ended}{footprint})", flush=True)
    for line in compared.differences:
        print(f"  {line}")
    return bool(compared.differences)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m engine.tools.table_build_parity", description=__doc__)
    parser.add_argument("--out", type=Path, required=True, help="where each side's tables are written")
    parser.add_argument("--alphabet", action="append", help="mini, or a fault-kit alphabet's runes")
    parser.add_argument(
        "--build",
        type=Path,
        help="a build directory to compare the reuse path over, read only",
    )
    options = parser.parse_args(argv)
    out = options.out.resolve()
    if options.build is not None:
        try:
            harness.refuse_overlap(options.build, out)
        except ValueError as error:
            parser.error(f"--build and --out overlap: {error}")
    known = ["mini", *alphabets()]
    names = options.alphabet or ([] if options.build is not None else known)
    unknown = [name for name in names if name not in known]
    if unknown:
        parser.error(f"no such alphabet: {unknown[0]} (of {', '.join(known)})")
    build_exec.ensure_built()
    failed = False

    def own(name: str) -> Path:
        try:
            return harness.emptied(out / name, *([] if options.build is None else [options.build]))
        except ValueError as error:
            parser.error(str(error))

    for place, name in enumerate(names):
        spec, work = alphabet_spec(name), own(f"alphabet-{place}")
        for compared in run_sequence(name, spec, work):
            failed |= _report(name, compared)
        for run in (stopped, unwritable):
            wrong = run(spec, work / run.__name__)
            failed |= bool(wrong)
            print(
                f"{name}, {run.__name__}: {'as specified' if not wrong else 'WRONG'}",
                flush=True,
            )
            for line in wrong:
                print(f"  {line}")
    if options.build is not None:
        failed |= _report("live", reused(options.build.resolve(), own("live")))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
