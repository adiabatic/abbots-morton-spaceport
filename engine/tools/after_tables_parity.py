"""Hold `ams-build after-tables` (`engine/build-rs/src/after_tables.rs`, whose module docs specify the request, the run, the lines and the answer), which runs in one process everything a build does once its tables are written, to the Python it stands beside, `run_build._run_glyph_chain`, which runs the same steps through `ams-build glyph-chain`, `readback` and `kern-inventory` and the Python between them. Over the same spec, tables, glyph files, Manual pages and glyph-name map, the two write the same files, byte for byte, hand over the same shipped order and contexts, print the same `[phase]`, `[t]` and `[warn]` lines but for the seconds and the peaks, count the same writes (`output_sink.OUTPUT_COUNTS_ENV`), and end alike: the same summary, or the same exception by class and message with the same files written before it.

`request_document` writes the binary's request as `_run_glyph_chain` makes the same choices: the glyph chain's request with the build's emission and compile, the paths of the files `_run_glyph_chain` writes under its build directory, the layout-base leftover, the commit, the checkout root and the kern inventory's section. `crate_side` runs the binary over it with the shipped order through a pipe (`decode_shipped` reads it), and `python_side` runs `_run_glyph_chain`, each returning a `Side`. Every binary either side runs is watched: `crate_side` watches its own, and `python_side` watches each one `build_exec.spawn` starts for it, and a binary that runs past `WATCH_SECONDS` or holds more than `WATCH_RESIDENT_LIMIT` resident is killed and the side raises `Watched`.

`compare` runs both sides over one comparison (`Subject`) and returns what differs (`Compared`), the order the Python's files came to stand in its directory among it (`order_differences` against `WRITE_ORDER`; the binary's order is held by its own unit tests, by the sequence its writers record, since from outside the process two writes cannot be told apart without a clock). Each side runs into the same path, one after the other, its directory moved aside when it is done, so a file that names its own directory (`pipeline_summary.json`, `readback_summary.json`) is byte for byte the other side's. With `twice` each side runs a second time over its own outputs before it is moved, and the second runs are compared too: the same writes kept, and no file rewritten. A `Doctor` changes what both sides read alike: the checkout the glyph files and the glyph-name map are read from, the one the Manual pages are read from, and the kern inventory's glyph-name map. `edit_head` rewrites a configuration's head line under a build directory, as a test that doctors a table needs.

`uv run python -m engine.tools.after_tables_parity --build <dir> --out <dir> [--mini] [--refusals] [--before <checkout>]` compares over a build directory, a copy of `engine/out/build` (it reads the tables there and writes only under `--out`), with this checkout's rune files, glyph files, Manual pages and glyph-name map, and holds the fonts and the kern inventory the binary writes to the build directory's own, byte for byte; `--build` and `--out` may not hold one another, since a comparison empties the directories it writes into (`refuse_overlap`); with `--mini` over the pipeline's mini fixture, whose tables it builds under `--out`; with `--refusals` over each refusal `refusal_cases` makes of the live build's inputs, one at a time; and with `--before` it holds the two table-reuse inputs the build's code decides to that checkout's (`intent_parity.untouched`). It prints one line a comparison, each difference under it, and the binary's peaks, and exits 1 when any differs. `engine/test_after_tables_parity.py` runs the comparisons over the mini fixture.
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
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from engine.pipeline import (
    build_exec,
    compile_exec,
    conform,
    defects,
    emit_exec,
    fixtures,
    font_intent,
    glyph_chain_exec,
    glyph_facts,
    kern,
    kern_inventory,
    kernel_exec,
    kernel_io,
    output_sink,
    run_build,
    spec_load,
)
from engine.pipeline import table as table_module
from engine.pipeline.model import KernBlock, KernFollower, KernRecord, Provenance, ResolvedSpec
from engine.tools import console, intent_parity, peak_rss

REPO_ROOT = Path(__file__).resolve().parents[2]
REQUEST_FORMAT = "ams-after-tables-request/1"
ANSWER_FORMAT = "ams-after-tables/1"
SHIPPED_FORMAT = "ams-shipped-order/1"
ANSWER_KEYS = ("format", "phases")
PHASE_KEYS = ("name", "seconds", "resident", "footprint")
PHASES = ("glyph_chain", "font_intent", "readback", "kern_inventory")
# How many of `PHASES` had run to their end when a refusal of each class ended the run, as `after_tables.rs`'s **The run** and its answer's classes give them. The kern stage refuses in the chain and in the inventory.
REFUSED_AFTER: dict[str, tuple[int, ...]] = {
    "GlyphChainError": (0,),
    "KernError": (0, 3),
    "KernInternalError": (0, 3),
    "KernPlanError": (1,),
    "EmitError": (1,),
    "FontCompileError": (1,),
    "FontSourceError": (1,),
    "ReadbackRunError": (2,),
    "ReadbackError": (3,),
    "GlyphFactsError": (3,),
    "KernInventoryRefusal": (3,),
    "KernInventoryError": (3,),
}
# The files of a build directory that hold no path of their own, which the binary writes over that build's tables byte for byte.
BUILD_OUTPUTS = ("Senior-Regular.otf", run_build.BOLD_FONT, kern_inventory.KERN_INVENTORY_JSON)
READBACK_SUMMARY = "readback_summary.json"
PIPELINE_SUMMARY = "pipeline_summary.json"
# How long one watched binary may run, and the most it may hold resident, before it is killed. The binary reads the shipped font's tables, compiles, reads back and builds the inventory in under ten seconds, and its resident set, which the watchdog samples, reaches about half a gigabyte.
WATCH_SECONDS = 180.0
WATCH_RESIDENT_LIMIT = 2_000_000_000
WATCH_INTERVAL = 0.02
# The files `_run_glyph_chain` leaves, in the order they are written: the emission's file and the fonts, which the `glyph-chain` process writes before the build writes `kern.tsv`, then the build's own. `after_tables.rs`'s unit tests hold the binary to the same order by the sequence its writers record (their `WRITE_ORDER`, which `engine/test_after_tables_parity.py` holds to this one), and `python_side` holds the Python to it by what stands in the build directory at each of its writes.
WRITE_ORDER = (
    run_build.BEHAVIOR_CLASSES_JSON,
    "Senior-Regular.otf",
    run_build.BOLD_FONT,
    run_build.FEA_FILE,
    kern.KERN_TSV,
    READBACK_SUMMARY,
    kern.KERN_CLASSES_JSON,
    glyph_facts.FILE_NAME,
    kern_inventory.KERN_INVENTORY_JSON,
    PIPELINE_SUMMARY,
)
# The mini fixture's stamp, which its heads carry.
MINI_STAMP = "after-tables-parity"
# The part of a `[t]` line's tail that differs between two runs of one build: a peak.
_PEAK_TOKEN = re.compile(r"\b(rss_gb|rss_now_gb|footprint_gb)=\d+(?:\.\d+)?")


class Watched(build_exec.RunError):
    """A watchdog killed a binary: it ran too long or held too much."""


class AnswerError(build_exec.RunError):
    """The binary answered or failed other than `after_tables.rs` specifies."""


@dataclass(frozen=True)
class Doctor:
    """What a comparison changes on both sides alike, each None for this checkout's: the checkout whose glyph files and glyph-name map the compile and the intent read, the checkout whose Manual pages the kern inventory reads, and the glyph-name map the kern inventory types its kern glyphs with."""

    glyph_root: Path | None = None
    pages_root: Path | None = None
    inventory_names: Path | None = None


@dataclass(frozen=True)
class Subject:
    """One comparison's inputs: the spec, the build directory its tables lie under, their configurations and the stamp their heads carry, the commit the `[t] readback` line names, whether the shipped order is handed over and the kern inventory written, and what is doctored."""

    spec: ResolvedSpec
    tables_dir: Path
    configs: tuple[str, ...]
    inputs: str
    commit: str | None = None
    ship: bool = True
    inventory: bool = True
    doctor: Doctor = Doctor()


@dataclass(frozen=True)
class Shipped:
    """The shipped order and each configuration's context, as bytes."""

    order: bytes
    contexts: dict[str, bytes]


@dataclass
class Side:
    """What one side's run came to: the summary, or the refusal as `(class name, message)` with the kern stage's issues when it carries them; the lines it printed; the shipped order it handed over, None for none; the counts lines of its writes; for the binary's side, its answer's phases, its reaped peaks and the highest resident set the watchdog sampled; and, for the Python's side, the files that came to stand in its build directory, grouped by the write of its own before which they first stood there, in order (`appeared`)."""

    summary: dict[str, Any] | None
    refused: tuple[str, str] | None
    issues: tuple[tuple[str, str], ...] | None
    lines: list[str]
    shipped: Shipped | None
    counts: list[str]
    phases: list[dict[str, Any]] = field(default_factory=list)
    peaks: peak_rss.ReapedPeaks | None = None
    sampled: int | None = None
    appeared: list[list[str]] = field(default_factory=list)

    def ended(self) -> str:
        """How the run ended, for a line that reports it."""
        if self.refused is not None:
            return f"{self.refused[0]}: {self.refused[1]}"
        assert self.summary is not None
        return f"a summary of {self.summary['total_glyphs']} glyphs"


def output_paths(out_dir: Path) -> dict[str, str]:
    """The request's `outputs`: each file `_run_glyph_chain` writes itself, under `out_dir`."""
    out_dir = Path(out_dir)
    return {
        "kern_tsv": str(out_dir / kern.KERN_TSV),
        "readback_summary": str(out_dir / READBACK_SUMMARY),
        "kern_classes": str(out_dir / kern.KERN_CLASSES_JSON),
        "glyph_facts": str(out_dir / glyph_facts.FILE_NAME),
        "pipeline_summary": str(out_dir / PIPELINE_SUMMARY),
    }


def request_document(
    subject: Subject, out_dir: Path, *, ship: str | None, root: Path = REPO_ROOT
) -> dict[str, Any]:
    """The request `after_tables.rs` specifies for the run `_run_glyph_chain(subject.spec, …, out_dir, subject.commit, subject.inputs, tables_dir=subject.tables_dir, inventory=subject.inventory)` makes under the checkout `root`: the glyph chain's request as `run_build.crate_glyph_chain` writes it, its emission answering the plan and, with `ship`, the path the shipped order is written at, the shipped order and the contexts, and its compile over the glyph files of `subject.doctor.glyph_root` or `root`."""
    out_dir = Path(out_dir)
    doctor = subject.doctor
    glyph_root = root if doctor.glyph_root is None else doctor.glyph_root
    emit = emit_exec.emit_field(
        None,
        outputs={"behavior_classes": str(out_dir / run_build.BEHAVIOR_CLASSES_JSON)},
        answered=("emitted_order", "plan") if ship is not None else ("plan",),
        contexts=ship is not None,
    )
    chain = glyph_chain_exec.request_document(
        subject.spec,
        subject.tables_dir,
        subject.configs,
        subject.inputs,
        namer_dots=run_build.namer_dot_glyphs(),
        allow=defects.read_allow(run_build.CONTACT_ALLOW_YAML),
        emit=emit,
        compile=compile_exec.chain_field(
            out_dir / "Senior-Regular.otf",
            out_dir / run_build.BOLD_FONT,
            out_dir / run_build.FEA_FILE,
            root=glyph_root,
        ),
    )
    inventory = None
    if subject.inventory:
        pages_root = root if doctor.pages_root is None else doctor.pages_root
        names = (
            Path(root) / kern_inventory.GLYPH_NAMES.name
            if doctor.inventory_names is None
            else doctor.inventory_names
        )
        inventory = {
            "pages": [
                {"name": name, "path": str(Path(pages_root) / name)} for name in kern_inventory.MANUAL_PAGES
            ],
            "glyph_names": str(names),
            "target": str(out_dir / kern_inventory.KERN_INVENTORY_JSON),
        }
    return {
        "format": REQUEST_FORMAT,
        "chain": chain,
        "outputs": output_paths(out_dir),
        "leftover": str(out_dir / run_build.LAYOUT_BASE_LEFTOVER),
        "ship": ship,
        "commit": subject.commit,
        "root": str(glyph_root),
        "inventory": inventory,
    }


def _is_count(value: Any) -> bool:
    return type(value) is int and value >= 0


def decode_shipped(data: bytes) -> Shipped:
    """The shipped order a run wrote, as `after_tables.rs`'s **The shipped order** gives it: one line counting the bytes, then the order's and each context's. Raises `AnswerError` for bytes of another form, a count that is no count of the bytes left among them."""
    line, newline, rest = data.partition(b"\n")
    try:
        header = json.loads(line)
    except ValueError:
        header = None
    if (
        not newline
        or not isinstance(header, dict)
        or tuple(header) != ("format", "order", "contexts")
        or header["format"] != SHIPPED_FORMAT
        or not _is_count(header["order"])
        or not isinstance(header["contexts"], list)
    ):
        raise AnswerError(f"the shipped order starts with no {SHIPPED_FORMAT} line: {line[:200]!r}")
    held = len(rest)

    def take(count: int, what: str) -> bytes:
        nonlocal rest
        if count > len(rest):
            raise AnswerError(
                f"the shipped order's line counts {count} bytes of {what}, where {len(rest)} are left of the {held} after it"
            )
        taken, rest = rest[:count], rest[count:]
        return taken

    order = take(header["order"], "the order")
    contexts: dict[str, bytes] = {}
    for entry in header["contexts"]:
        if (
            not isinstance(entry, list)
            or len(entry) != 2
            or not isinstance(entry[0], str)
            or not _is_count(entry[1])
            or entry[0] in contexts
        ):
            raise AnswerError(f"the shipped order's line lists a context of another form: {entry!r}")
        contexts[entry[0]] = take(entry[1], f"the context of {entry[0]}")
    if rest:
        raise AnswerError(
            f"the shipped order holds {held} bytes after its line, where the line counts {held - len(rest)}"
        )
    return Shipped(order, contexts)


def _has_exited(process: subprocess.Popen) -> bool:
    """Whether `process` has exited, reaped or not, asked without reaping it."""
    if process.returncode is not None:
        return True
    try:
        return os.waitid(os.P_PID, process.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT) is not None
    except ChildProcessError:
        return True


class _Watchdog:
    """Watches the processes it is handed, each on a thread of its own, and kills one that runs past `seconds` or holds more than `most_bytes` resident. `highest` is the largest resident set it sampled of any, and `killed` why it killed each one it did. It never reaps a process, which its caller does as it reads its peaks (`peak_rss.reap_peaks_bytes`): it stops watching one that has exited (`_has_exited`). A resident set that does not read leaves the time limit standing."""

    def __init__(self, seconds: float, most_bytes: int) -> None:
        self.seconds = seconds
        self.most_bytes = most_bytes
        self.killed: list[str] = []
        self.highest = 0
        self._done = threading.Event()
        self._threads: list[threading.Thread] = []

    def watch(self, process: subprocess.Popen, what: str) -> None:
        def run() -> None:
            deadline = time.monotonic() + self.seconds
            while not self._done.wait(WATCH_INTERVAL):
                if _has_exited(process):
                    return
                held = peak_rss.resident_bytes(process.pid)
                self.highest = max(self.highest, held or 0)
                if held is not None and held > self.most_bytes:
                    self.killed.append(f"{what} held {held} bytes resident, past {self.most_bytes}")
                elif time.monotonic() > deadline:
                    self.killed.append(f"{what} ran past {self.seconds} seconds")
                else:
                    continue
                process.kill()
                return

        thread = threading.Thread(target=run, daemon=True)
        self._threads.append(thread)
        thread.start()

    def close(self) -> None:
        self._done.set()
        for thread in self._threads:
            thread.join()

    def check(self) -> None:
        if self.killed:
            raise Watched(f"the watchdog killed a binary: {self.killed[0]}")


@contextlib.contextmanager
def _counting(counts: Path) -> Iterator[None]:
    """Name `counts`, made empty, as the counts file of every write made inside (`output_sink.OUTPUT_COUNTS_ENV`), by this process and by the binaries it spawns."""
    counts.write_bytes(b"")
    before = os.environ.get(output_sink.OUTPUT_COUNTS_ENV)
    os.environ[output_sink.OUTPUT_COUNTS_ENV] = str(counts)
    try:
        yield
    finally:
        if before is None:
            del os.environ[output_sink.OUTPUT_COUNTS_ENV]
        else:
            os.environ[output_sink.OUTPUT_COUNTS_ENV] = before


@contextlib.contextmanager
def _replaced(module: Any, name: str, value: Any) -> Iterator[None]:
    held = getattr(module, name)
    setattr(module, name, value)
    try:
        yield
    finally:
        setattr(module, name, held)


@contextlib.contextmanager
def _doctored(doctor: Doctor, root: Path) -> Iterator[None]:
    """Run `_run_glyph_chain`'s reads through `doctor`: the compile's field and the intent's sources over its glyph checkout, a refusal naming a glyph file relative to it, and the kern inventory over its pages and its glyph-name map."""
    with contextlib.ExitStack() as stack:
        if doctor.glyph_root is not None:
            glyph_root = doctor.glyph_root
            chain_field, load_sources, senior = (
                compile_exec.chain_field,
                font_intent.load_sources,
                font_intent.senior,
            )
            stack.enter_context(
                _replaced(
                    compile_exec,
                    "chain_field",
                    lambda regular, bold, fea: chain_field(regular, bold, fea, root=glyph_root),
                )
            )
            stack.enter_context(_replaced(font_intent, "load_sources", lambda: load_sources(glyph_root)))
            stack.enter_context(
                _replaced(
                    font_intent,
                    "senior",
                    lambda records, sources, codepoints: senior(
                        records, sources, codepoints, root=glyph_root
                    ),
                )
            )
        if doctor.pages_root is not None or doctor.inventory_names is not None:
            write_inventory = kern_inventory.write_inventory
            pages_root = root if doctor.pages_root is None else doctor.pages_root
            names = (
                Path(root) / kern_inventory.GLYPH_NAMES.name
                if doctor.inventory_names is None
                else doctor.inventory_names
            )
            stack.enter_context(
                _replaced(
                    kern_inventory,
                    "write_inventory",
                    lambda spec, tables_dir, configs, inputs, out_dir, *, namer_dots: write_inventory(
                        spec,
                        tables_dir,
                        configs,
                        inputs,
                        out_dir,
                        namer_dots=namer_dots,
                        repo_root=pages_root,
                        glyph_names=names,
                    ),
                )
            )
        yield


def python_side(
    subject: Subject,
    out_dir: Path,
    counts: Path,
    *,
    root: Path = REPO_ROOT,
    seconds: float = WATCH_SECONDS,
    most_bytes: int = WATCH_RESIDENT_LIMIT,
) -> Side:
    """Run `run_build._run_glyph_chain` over `subject` into `out_dir`, its writes counted in `counts`, every binary it spawns watched, and return what it came to. Raises `Watched` for a binary a watchdog killed; any exception the chain raises is the side's refusal."""
    out_dir.mkdir(parents=True, exist_ok=True)
    handed: list[run_build.ShippedOrder] = []
    printed = io.StringIO()
    watchdog = _Watchdog(seconds, most_bytes)
    spawn = build_exec.spawn

    def watched_spawn(arguments, **rest):
        process = spawn(arguments, **rest)
        watchdog.watch(process, f"ams-build {arguments[0]}")
        return process

    # What stands in the build directory at each write the chain makes itself, when no binary of its own is running: the files new since the last look, as one group, in the order of the looks.
    known = set(files_under(out_dir))
    appeared: list[list[str]] = []
    write_output = output_sink.write_output

    def look() -> None:
        new = sorted(set(files_under(out_dir)) - known)
        if new:
            appeared.append(new)
            known.update(new)

    def watched_write(target, data, **rest):
        look()
        written = write_output(target, data, **rest)
        look()
        return written

    summary: dict[str, Any] | None = None
    refused: tuple[str, str] | None = None
    issues: tuple[tuple[str, str], ...] | None = None
    build_exec.ensure_built()
    try:
        with (
            _doctored(subject.doctor, root),
            _counting(counts),
            _replaced(build_exec, "spawn", watched_spawn),
            _replaced(output_sink, "write_output", watched_write),
            contextlib.redirect_stdout(printed),
        ):
            try:
                summary = run_build._run_glyph_chain(
                    subject.spec,
                    {config: () for config in subject.configs},
                    out_dir,
                    subject.commit,
                    subject.inputs,
                    tables_dir=subject.tables_dir,
                    inventory=subject.inventory,
                    ship=handed.append if subject.ship else None,
                )
            except Exception as error:
                refused = (type(error).__name__, str(error))
                if isinstance(error, kern.KernError):
                    issues = tuple(error.issues)
    finally:
        watchdog.close()
    watchdog.check()
    look()
    shipped = Shipped(handed[0].order, dict(handed[0].contexts)) if handed else None
    return Side(
        summary,
        refused,
        issues,
        printed.getvalue().splitlines(),
        shipped,
        counts.read_text().splitlines(),
        appeared=appeared,
    )


@dataclass(frozen=True)
class Ran:
    """One run of the binary: its exit status, what it wrote on stdout and stderr and into the shipped order's pipe, its reaped peaks, and the highest resident set the watchdog sampled."""

    returncode: int
    stdout: bytes
    stderr: str
    shipped: bytes
    peaks: peak_rss.ReapedPeaks
    sampled: int


def run_request(
    spec_dump: Path,
    request: Mapping[str, Any],
    *,
    ship: bool = False,
    flags: Sequence[str] = ("--timings",),
    seconds: float = WATCH_SECONDS,
    most_bytes: int = WATCH_RESIDENT_LIMIT,
) -> Ran:
    """Run `ams-build after-tables` over the dump at `spec_dump` and `request` with `flags`, watched, and return what it did. With `ship` the request's `ship` names a pipe this call hands the binary and drains. Raises `Watched` for a binary the watchdog killed."""
    build_exec.ensure_built()
    descriptors: list[int] = []
    watchdog = _Watchdog(seconds, most_bytes)
    try:
        asked = dict(request)
        reader = None
        if ship:
            read, write = os.pipe()
            descriptors += [read, write]
            asked["ship"] = f"/dev/fd/{write}"
            reader = os.fdopen(read, "rb")
            descriptors.remove(read)
        with tempfile.TemporaryDirectory(prefix="ams-after-tables-") as scratch:
            path = Path(scratch) / "request.json"
            path.write_text(json.dumps(asked) + "\n")
            process = build_exec.spawn(
                ["after-tables", str(spec_dump), str(path), *flags],
                stdin=subprocess.DEVNULL,
                pass_fds=descriptors,
            )
            for descriptor in descriptors:
                os.close(descriptor)
            descriptors = []
            watchdog.watch(process, "ams-build after-tables")
            drained: dict[str, bytes] = {"shipped": b""}

            def drain(name: str, stream) -> None:
                drained[name] = stream.read()

            streams = {"stdout": process.stdout, "stderr": process.stderr}
            if reader is not None:
                streams["shipped"] = reader
            threads = [
                threading.Thread(target=drain, args=(name, stream), daemon=True)
                for name, stream in streams.items()
            ]
            try:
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
                if reader is not None:
                    reader.close()
    finally:
        watchdog.close()
        for descriptor in descriptors:
            with contextlib.suppress(OSError):
                os.close(descriptor)
    watchdog.check()
    assert process.returncode is not None
    return Ran(
        process.returncode,
        drained["stdout"],
        drained["stderr"].decode(errors="replace"),
        drained["shipped"],
        peaks,
        watchdog.highest,
    )


def decode_answer(stdout: bytes, *, inventory: bool = True) -> dict[str, Any]:
    """The answer line of a run with or without a kern inventory, held to `after_tables.rs`'s specification: its format, a summary or a refusal, and the phases that ran, every one of the run's for a summary and, for a refusal, the ones its class ends the run after (`REFUSED_AFTER`). Raises `AnswerError` for any other."""
    text = stdout.decode()
    try:
        answer = json.loads(text)
    except ValueError:
        answer = None
    ending = tuple(answer)[2:] if isinstance(answer, dict) else ()
    if (
        text.count("\n") != 1
        or not text.endswith("\n")
        or not isinstance(answer, dict)
        or tuple(answer)[:2] != ANSWER_KEYS
        or answer["format"] != ANSWER_FORMAT
        or ending not in (("summary",), ("refused",))
        or not isinstance(answer["phases"], list)
    ):
        raise AnswerError(f"after-tables answered what after_tables.rs does not specify: {text[:300]!r}")
    if any(
        not isinstance(phase, dict)
        or tuple(phase) != PHASE_KEYS
        or type(phase["seconds"]) not in (int, float)
        or not all(phase[key] is None or _is_count(phase[key]) for key in ("resident", "footprint"))
        for phase in answer["phases"]
    ):
        raise AnswerError(f"after-tables answered phases of another form: {answer['phases']!r}")
    ended, expected = "a summary", (len(PHASES) if inventory else len(PHASES) - 1,)
    if "refused" in answer:
        refused = answer["refused"]
        if not (
            isinstance(refused, dict)
            and tuple(refused) in (("class", "message"), ("class", "message", "issues"))
            and isinstance(refused["class"], str)
            and refused["class"] in REFUSED_AFTER
            and isinstance(refused["message"], str)
            and ((refused["class"] == "KernError") == ("issues" in refused))
        ):
            raise AnswerError(f"after-tables answered a refusal of another form: {refused!r}")
        ended, expected = f"a {refused['class']}", REFUSED_AFTER[refused["class"]]
    elif not isinstance(answer["summary"], dict):
        raise AnswerError(f"after-tables answered a summary of another form: {answer['summary']!r}")
    names = [phase["name"] for phase in answer["phases"]]
    if names not in [list(PHASES[:count]) for count in expected]:
        raise AnswerError(f"after-tables answered {ended} after the phases {names!r}")
    return answer


def crate_side(
    subject: Subject,
    out_dir: Path,
    counts: Path,
    *,
    root: Path = REPO_ROOT,
    seconds: float = WATCH_SECONDS,
    most_bytes: int = WATCH_RESIDENT_LIMIT,
) -> Side:
    """Run `ams-build after-tables` over `subject` into `out_dir`, its writes counted in `counts`, watched, with the process's own settlement modes as `kern_inventory.write_inventory` passes them, and return what it came to. Raises `Watched` for a binary the watchdog killed and `AnswerError` for a binary that exits other than 0 or answers outside the specification."""
    out_dir.mkdir(parents=True, exist_ok=True)
    request = request_document(subject, out_dir, ship="" if subject.ship else None, root=root)
    with _counting(counts):
        ran = run_request(
            kernel_exec._spec_dump(subject.spec),
            request,
            ship=subject.ship,
            flags=(*kernel_exec.settlement_flags(), "--timings"),
            seconds=seconds,
            most_bytes=most_bytes,
        )
        counted = counts.read_text().splitlines()
    if ran.returncode != 0:
        raise AnswerError(f"the build binary exited {ran.returncode} on after-tables: {ran.stderr.strip()}")
    answer = decode_answer(ran.stdout, inventory=subject.inventory)
    refused = answer.get("refused")
    shipped = decode_shipped(ran.shipped) if ran.shipped else None
    return Side(
        answer.get("summary"),
        None if refused is None else (refused["class"], refused["message"]),
        None if refused is None or "issues" not in refused else tuple(map(tuple, refused["issues"])),
        ran.stderr.splitlines(),
        shipped,
        counted,
        answer["phases"],
        ran.peaks,
        ran.sampled,
    )


def masked(line: str) -> str:
    """A printed line with what differs between two runs of one build masked: a `[t]` line's seconds and its peak tokens."""
    timed = console.INNER_LINE.match(line)
    if timed is None:
        return line
    label, _seconds, tail = timed.groups()
    return f"[t] {label} *s" + ("" if tail is None else " " + _PEAK_TOKEN.sub(r"\1=*", tail))


def files_under(directory: Path) -> dict[str, Path]:
    """Every file under `directory`, by its path relative to it."""
    return {
        path.relative_to(directory).as_posix(): path
        for path in sorted(directory.rglob("*"))
        if path.is_file()
    }


def _signatures(directory: Path) -> dict[str, tuple[int, int]]:
    return {
        name: (os.stat(path).st_ino, os.stat(path).st_mtime_ns)
        for name, path in files_under(directory).items()
    }


def side_differences(python: Side, crate: Side) -> list[str]:
    """How two sides' runs differ in how they ended, what they printed, what they handed over and what they counted."""
    lines: list[str] = []
    if python.refused != crate.refused:
        lines.append(f"Python ended with {python.ended()}; the crate with {crate.ended()}")
    elif python.summary != crate.summary:
        lines.append("the summaries the two return differ")
    if python.issues != crate.issues:
        lines.append(f"the kern issues differ: {python.issues!r} and {crate.issues!r}")
    ours, theirs = ([masked(line) for line in side.lines] for side in (python, crate))
    if ours != theirs:
        at = next((index for index, pair in enumerate(zip(ours, theirs)) if pair[0] != pair[1]), None)
        if at is None:
            at = min(len(ours), len(theirs))
        lines.append(
            f"the printed lines differ from line {at}: {ours[at : at + 1]} in Python and {theirs[at : at + 1]} in the crate ({len(ours)} and {len(theirs)} lines)"
        )
    if python.shipped != crate.shipped:
        described = [
            (
                "none"
                if side.shipped is None
                else f"{len(side.shipped.order)} bytes and {len(side.shipped.contexts)} contexts"
            )
            for side in (python, crate)
        ]
        lines.append(f"the shipped order differs: {described[0]} in Python and {described[1]} in the crate")
    if python.counts != crate.counts:
        lines.append(f"the counted writes differ: {python.counts} in Python and {crate.counts} in the crate")
    return lines


def order_differences(appeared: Sequence[Sequence[str]]) -> list[str]:
    """How the order files came to stand in a build directory departs from `WRITE_ORDER`: a file that order does not list, and a file that stood there at an earlier write than one the order puts before it. Files that first stood there at one write are in no order among themselves."""
    place = {name: at for at, name in enumerate(WRITE_ORDER)}
    lines = [
        f"{name} is written, which the write order does not list"
        for group in appeared
        for name in group
        if name not in place
    ]
    latest: tuple[int, str] | None = None
    for group in appeared:
        listed = [name for name in group if name in place]
        if not listed:
            continue
        first = min(listed, key=place.__getitem__)
        if latest is not None and place[first] < latest[0]:
            lines.append(f"{latest[1]} is written before {first}, which the write order puts first")
        last = max(listed, key=place.__getitem__)
        if latest is None or place[last] > latest[0]:
            latest = (place[last], last)
    return lines


def file_differences(python: Path, crate: Path) -> list[str]:
    """How the files under two directories differ: a file only one holds, and a file whose bytes differ."""
    ours, theirs = files_under(python), files_under(crate)
    lines = [f"only Python wrote {name}" for name in ours if name not in theirs]
    lines += [f"only the crate wrote {name}" for name in theirs if name not in ours]
    lines += [
        f"{name} differs ({ours[name].stat().st_size} and {theirs[name].stat().st_size} bytes)"
        for name in ours
        if name in theirs and ours[name].read_bytes() != theirs[name].read_bytes()
    ]
    return lines


def refuse_overlap(read: Path, written: Path) -> None:
    """Raise `ValueError` when `read`, which a comparison only reads, and the directory `written`, which it empties, are one or either lies in the other, told by the files themselves, so a symbolic link or another case of a name hides neither. A path that does not exist holds nothing."""
    read, written = Path(read).resolve(), Path(written).resolve()
    for inner, outer in ((read, written), (written, read)):
        if outer.exists() and any(
            above.exists() and above.samefile(outer) for above in (inner, *inner.parents)
        ):
            raise ValueError(
                f"{written} is written into and emptied and {read} is only read, and {inner} lies in {outer}"
            )


@dataclass(frozen=True)
class Compared:
    """One comparison's outcome: what differs, nothing when the two sides agree; how the two ended and the files they left, for the line that reports it; and the binary's side of each run, for its phases and peaks."""

    differences: tuple[str, ...]
    agreed: str
    files: tuple[str, ...]
    python: tuple[Side, ...]
    crate: tuple[Side, ...]


def compare(
    subject: Subject,
    work: Path,
    *,
    twice: bool = False,
    root: Path = REPO_ROOT,
    prepare: Callable[[Path], None] | None = None,
) -> Compared:
    """Compare the two sides over `subject` under the directory `work`: each side runs into `work/out`, Python first, and its directory is then moved to `work/python` or `work/crate`. `prepare` is called with the empty `work/out` before each side's first run, for a comparison that starts from files already there. With `twice`, each side runs again over its own outputs before its directory is moved, and the second runs are compared as the first are, and neither side's second run may write a file anew. Raises `ValueError`, with nothing removed, when a directory it empties overlaps one the comparison reads (`refuse_overlap`)."""
    out = work / "out"
    doctor = subject.doctor
    for read in (subject.tables_dir, doctor.glyph_root, doctor.pages_root, doctor.inventory_names):
        for emptied in (out, work / "python", work / "crate"):
            if read is not None:
                refuse_overlap(read, emptied)
    work.mkdir(parents=True, exist_ok=True)
    sides: dict[str, list[Side]] = {"python": [], "crate": []}
    differences: list[str] = []
    for name, run in (("python", python_side), ("crate", crate_side)):
        for stale in (out, work / name):
            if stale.exists():
                shutil.rmtree(stale)
        out.mkdir()
        if prepare is not None:
            prepare(out)
        sides[name].append(run(subject, out, work / f"{name}-counts-1.tsv", root=root))
        if twice:
            before = _signatures(out)
            sides[name].append(run(subject, out, work / f"{name}-counts-2.tsv", root=root))
            rewritten = sorted(file for file, held in _signatures(out).items() if before.get(file) != held)
            if rewritten:
                differences.append(f"{name}'s second run wrote anew: {', '.join(rewritten)}")
        out.rename(work / name)
    for at, (python, crate) in enumerate(zip(sides["python"], sides["crate"]), 1):
        differences += [f"run {at}: {line}" for line in side_differences(python, crate)]
    differences += [f"Python's run 1: {line}" for line in order_differences(sides["python"][0].appeared)]
    differences += file_differences(work / "python", work / "crate")
    first = sides["python"][0]
    return Compared(
        tuple(differences),
        first.ended(),
        tuple(files_under(work / "python")),
        tuple(sides["python"]),
        tuple(sides["crate"]),
    )


def head_stamp(build: Path, config: str = "default") -> str:
    """The stamp `config`'s windows head under `build` carries, which every head of one build carries."""
    return intent_parity.head_stamp(build, config)


def live_subject(spec: ResolvedSpec, build: Path, *, commit: str | None = None) -> Subject:
    """The live build's comparison: every settlement configuration's tables under `build`, read only."""
    build = Path(build).resolve()
    return Subject(spec, build, tuple(conform.SETTLEMENT_CONFIGS), head_stamp(build), commit)


def kernable_mini_spec() -> ResolvedSpec:
    """The pipeline's mini fixture with ·May's x-height exit declined `safe`, so no isolated cell exits live and the kern stage resolves (`engine/test_glyph_chain_exec.py`'s `kernable_spec`); the fixture as it stands refuses the kern stage's ss10 copy of ·May, which is itself a comparison (`kern.KernInternalError`)."""
    spec = fixtures.mini_spec()
    may = spec.runes["qsMay"]
    loop = may.stances["loop"]
    exits = {
        **loop.surface.exits,
        "x-height": dataclasses.replace(loop.surface.exits["x-height"], unjoined="safe"),
    }
    stance = dataclasses.replace(loop, surface=dataclasses.replace(loop.surface, exits=exits))
    return dataclasses.replace(
        spec,
        runes={**spec.runes, "qsMay": dataclasses.replace(may, stances={**may.stances, "loop": stance})},
    )


def mini_subject(directory: Path, spec: ResolvedSpec | None = None, *, commit: str | None = None) -> Subject:
    """The comparison of a mini alphabet, `kernable_mini_spec` unless `spec` is given: its tables under every settlement configuration, built under `directory` as a build builds them (`run_build.build_tables`), compiled with this checkout's glyph files as `_run_glyph_chain` compiles every font."""
    directory.mkdir(parents=True, exist_ok=True)
    if spec is None:
        spec = kernable_mini_spec()
    run_build.build_tables(spec, directory, inputs=MINI_STAMP)
    return Subject(spec, directory.resolve(), tuple(conform.SETTLEMENT_CONFIGS), MINI_STAMP, commit)


def edit_head(build: Path, config: str, edit: Callable[[dict[str, Any]], None]) -> None:
    """Rewrite configuration `config`'s head line under `build` through `edit`, and stamp its windows head with the new head file's size and sha256, so every reader reads the edited table as a committed one."""
    head_path = table_module.windows_head_path(build, config)
    head = json.loads(head_path.read_text())
    head_file = Path(build) / head["stamps"][table_module.HEAD_FILE_STAMP]["name"]
    marker, payload = gzip.decompress(head_file.read_bytes()).decode().rstrip("\n").split("\t", 1)
    document = json.loads(payload)
    edit(document)
    packed = gzip.compress(f"{marker}\t{json.dumps(document, separators=(',', ':'))}\n".encode(), mtime=0)
    head_file.write_bytes(packed)
    head["stamps"][table_module.HEAD_FILE_STAMP] = {
        "name": head_file.name,
        "size": len(packed),
        "sha256": hashlib.sha256(packed).hexdigest(),
    }
    head_path.write_text(json.dumps(head))


def tables_copy(subject: Subject, directory: Path) -> Subject:
    """`subject` over a copy under `directory` of what the chain reads of its tables: each configuration's windows head, the head file that head names, and its join table."""
    directory.mkdir(parents=True, exist_ok=True)
    for config in subject.configs:
        head = table_module.windows_head_path(subject.tables_dir, config)
        named = json.loads(head.read_text())["stamps"][table_module.HEAD_FILE_STAMP]["name"]
        for path in (head, subject.tables_dir / named, subject.tables_dir / f"joins-{config}.tsv"):
            shutil.copyfile(path, directory / path.name)
    return dataclasses.replace(subject, tables_dir=directory.resolve())


def with_kern_record(spec: ResolvedSpec, rune: str, follower: str, **keys: Any) -> ResolvedSpec:
    """`spec` with one kern record as `rune`'s whole `kern:` block: `rune` before the family `follower`, a pixel tighter, narrowed by `keys` (`model.KernFollower`'s)."""
    record = KernRecord(
        rune=rune,
        right=KernFollower(family=(follower,), **keys),
        by=-1,
        provenance=Provenance(f"glyph_data/runes/{rune}.yaml", "kern[0]"),
    )
    doctored = dataclasses.replace(spec.runes[rune], kern=KernBlock(records=(record,)))
    return dataclasses.replace(spec, runes={**spec.runes, rune: doctored})


def glyph_checkout(directory: Path, edits: Mapping[str, str], root: Path = REPO_ROOT) -> Path:
    """A checkout under `directory` holding copies of the glyph files and the glyph-name map of `root` (`compile_exec.font_data`), each at its path there, with `edits` written over or beside them: a file's path relative to the checkout, and its text."""
    glyph_files, names = compile_exec.font_data(root)
    for path in (*glyph_files, names):
        target = directory / path.relative_to(root)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, target)
    for relative, text in edits.items():
        target = directory / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)
    return directory.resolve()


def pages_checkout(directory: Path, edits: Mapping[str, str], root: Path = REPO_ROOT) -> Path:
    """A checkout under `directory` holding copies of the Manual pages of `root` (`kern_inventory.MANUAL_PAGES`), with `edits` written over them: a page's name, and its text."""
    for name in kern_inventory.MANUAL_PAGES:
        target = directory / name
        target.parent.mkdir(parents=True, exist_ok=True)
        if name in edits:
            target.write_text(edits[name])
        elif (Path(root) / name).is_file():
            shutil.copyfile(Path(root) / name, target)
    return directory.resolve()


# The glyph file a doctored checkout adds beside the checkout's own, which merges after them.
DOCTORED_GLYPH_FILE = (Path("glyph_data") / "zzz_doctored.yaml").as_posix()
# A glyph file whose second document is a list, which the compile and the intent refuse in the same words.
LIST_DOCUMENT = (
    'glyphs:\n  uniE000.prop:\n    bitmap: ["#"]\n---\n- glyphs:\n    uniE001.prop:\n      bitmap: ["#"]\n'
)
# A glyph file whose composite names an accent no record draws, which the glyph files read and the compile refuses.
UNDRAWN_ACCENT = "glyphs:\n  uniE000.prop:\n    base: A\n    top: undrawnaccent\n"
# A glyph file whose two proportional keys name one glyph, of which the compile keeps the later and the intent refuses both.
PROPORTIONAL_TWICE = (
    'glyphs:\n  uniE000.alt.prop:\n    bitmap: ["#"]\n  uniE000.prop.alt:\n    bitmap: ["##"]\n'
)
# A Manual page whose numeric reference names a control character, which the kern inventory's words refuse on either of their readings.
UNREAD_REFERENCE = "<p>&#1;</p>\n"


def refusal_cases(base: Subject, work: Path) -> dict[str, tuple[Subject, str]]:
    """The refusals `_run_glyph_chain` raises that a doctored input reaches, over `base`, an alphabet that holds ·It and ·Tea, each as the comparison that reaches it and the class it raises, the doctored checkouts and tables written under `work`: the chain's refusal of a table it reads (`GlyphChainError`, a stamp its heads do not carry) and of a glyph file (a document that is a list), the kern stage's authoring error (`KernError`, a record that matches no break), the emission's refusal of a table (`EmitError`, a head with a rule bucket fewer than its rules), a compile refusal (`FontCompileError`, a composite whose accent no record draws), a refusal of the intent's sources (`FontSourceError`, two proportional keys of one name), the kern inventory's refusal of a Manual page (`KernInventoryRefusal`) and, for an alphabet with kern glyphs, its refusal of a kern glyph no code point types (`KernInventoryError`, a glyph-name map that names none). The refusals that depend on the alphabet's drawings, the kern stage's broken invariant and the kern lookup's refusal of a record that would move a join, are made where an alphabet reaches them (`engine/test_after_tables_parity.py`)."""
    doctored = DOCTORED_GLYPH_FILE
    folded = tables_copy(base, work / "bucket-fewer")
    edit_head(folded.tables_dir, base.configs[-1], lambda head: head["buckets"].pop())
    unnamed: dict[str, tuple[Subject, str]] = {}
    if kernel_io.kern_payload(base.spec)["kern_glyphs"]:
        names = work / "no-glyph-names" / kern_inventory.GLYPH_NAMES.name
        names.parent.mkdir(parents=True, exist_ok=True)
        names.write_text("{}\n")
        unnamed["a kern glyph the glyph-name map does not name"] = (
            dataclasses.replace(base, doctor=Doctor(inventory_names=names.resolve())),
            "KernInventoryError",
        )
    return {
        "a stamp the heads do not carry": (
            dataclasses.replace(base, inputs=f"{base.inputs}-other"),
            "GlyphChainError",
        ),
        "a glyph file's document that is a list": (
            dataclasses.replace(
                base,
                doctor=Doctor(glyph_root=glyph_checkout(work / "list-document", {doctored: LIST_DOCUMENT})),
            ),
            "GlyphChainError",
        ),
        "a kern record that matches no break": (
            dataclasses.replace(base, spec=with_kern_record(base.spec, "qsIt", "qsTea", exit="top")),
            "KernError",
        ),
        "a table the fold refuses": (folded, "EmitError"),
        "a composite whose accent no record draws": (
            dataclasses.replace(
                base,
                doctor=Doctor(glyph_root=glyph_checkout(work / "undrawn-accent", {doctored: UNDRAWN_ACCENT})),
            ),
            "FontCompileError",
        ),
        "two proportional keys of one name": (
            dataclasses.replace(
                base,
                doctor=Doctor(
                    glyph_root=glyph_checkout(work / "proportional-twice", {doctored: PROPORTIONAL_TWICE})
                ),
            ),
            "FontSourceError",
        ),
        "a Manual page reference the inventory does not read": (
            dataclasses.replace(
                base,
                doctor=Doctor(
                    pages_root=pages_checkout(
                        work / "unread-reference", {kern_inventory.MANUAL_PAGES[0]: UNREAD_REFERENCE}
                    )
                ),
            ),
            "KernInventoryRefusal",
        ),
        **unnamed,
    }


def _gb(value: int | None) -> str:
    return "unread" if value is None else f"{value / 1e9:.3f} GB"


def _report(label: str, compared: Compared, expected: str | None = None) -> bool:
    """Print one comparison's line, its differences and the binary's peaks, and return whether it failed: a difference, or an ending other than the refusal `expected`."""
    crate = compared.crate[0]
    wrong = expected is not None and (crate.refused is None or crate.refused[0] != expected)
    print(f"{label}: {'equal' if not compared.differences else 'DIFFER'}; both end with {compared.agreed}")
    if wrong:
        print(f"  the comparison reaches {compared.agreed}, where it is made to reach {expected}")
    for line in compared.differences:
        print(f"  {line}")
    print(f"  files written: {', '.join(compared.files) or 'none'}")
    for at, side in enumerate(compared.crate, 1):
        peaks = side.peaks
        phases = ", ".join(
            f"{phase['name']} {phase['seconds']:.2f}s resident {_gb(phase['resident'])} footprint {_gb(phase['footprint'])}"
            for phase in side.phases
        )
        print(
            f"  the binary's run {at}: resident peak {_gb(None if peaks is None else peaks.resident)}, footprint {_gb(None if peaks is None else peaks.footprint)}, highest sampled {_gb(side.sampled)}; phases: {phases or 'none'}"
        )
        print(f"    counted writes: {side.counts}")
    return bool(compared.differences) or wrong


def _held_to_build(made: Path, build: Path) -> bool:
    """Print whether each of `BUILD_OUTPUTS` under `made`, the binary's files, is byte for byte the one under the build directory `build`, and return whether any is not, one that either lacks among them."""
    failed = False
    for name in BUILD_OUTPUTS:
        ours, theirs = made / name, build / name
        same = ours.is_file() and theirs.is_file() and ours.read_bytes() == theirs.read_bytes()
        failed |= not same
        print(f"  live {name}: the binary's is {'byte for byte' if same else 'NOT'} the build directory's")
    return failed


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m engine.tools.after_tables_parity", description=__doc__)
    parser.add_argument("--build", type=Path, help="a copy of engine/out/build, read only")
    parser.add_argument("--out", type=Path, required=True, help="where each side's files are written")
    parser.add_argument("--mini", action="store_true", help="compare over the mini fixture too")
    parser.add_argument(
        "--refusals", action="store_true", help="compare each refusal a doctored input reaches too"
    )
    parser.add_argument(
        "--before", type=Path, help="a checkout whose table-reuse inputs this one's are held to"
    )
    options = parser.parse_args(argv)
    out = options.out.resolve()
    if options.build is not None:
        try:
            refuse_overlap(options.build, out)
        except ValueError as error:
            parser.error(f"--build and --out overlap: {error}")
    build_exec.ensure_built()
    commit = run_build.head_commit()
    failed = False
    spec = None
    if options.build is not None:
        spec = spec_load.load_default_spec()
        live = live_subject(spec, options.build, commit=commit)
        compared = compare(live, out / "live", twice=True)
        failed |= _report("live", compared)
        failed |= _held_to_build(out / "live" / "crate", options.build)
        if options.refusals:
            for label, (subject, expected) in refusal_cases(live, out / "live-doctored").items():
                work = out / "live-refusals" / re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-")
                failed |= _report(f"live, {label}", compare(subject, work), expected)
    if options.mini:
        with contextlib.redirect_stdout(io.StringIO()):
            mini = mini_subject(out / "mini-tables", commit=commit)
            unkernable = mini_subject(out / "mini-unkernable-tables", fixtures.mini_spec(), commit=commit)
        failed |= _report("mini", compare(mini, out / "mini", twice=True))
        failed |= _report(
            "mini, ·May's isolated cell exiting live",
            compare(unkernable, out / "mini-unkernable"),
            "KernInternalError",
        )
        if options.refusals:
            for label, (subject, expected) in refusal_cases(mini, out / "mini-doctored").items():
                work = out / "mini-refusals" / re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-")
                failed |= _report(f"mini, {label}", compare(subject, work), expected)
    if options.before is not None:
        moved = intent_parity.untouched(
            spec if spec is not None else fixtures.mini_spec(), options.before.resolve()
        )
        failed |= bool(moved)
        print(f"table-reuse inputs: {'unmoved' if not moved else 'MOVED'}")
        for line in moved:
            print(f"  {line}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
