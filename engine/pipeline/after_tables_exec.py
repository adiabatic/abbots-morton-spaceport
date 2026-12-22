"""Run `ams-build after-tables` (`engine/build-rs/src/after_tables.rs`, whose module docs specify the request, the run, the files, the lines and the answer), everything a build does once its tables are written, in one process of the build crate: the glyph chain with its emission and its compile of Senior Regular and Bold, read-back of the two fonts, and the kern inventory. A bare build, a `--kern-only` pass and the accept's remake run it (`run_build._run_glyph_chain`).

`request_document` writes the request: the glyph chain's (`glyph_chain_exec.request_document`) with the build's emission and the compile of the whole Senior, the path of every file the run writes under the build directory, the layout-base leftover it removes, the commit its `[t] readback` line names, the checkout the glyph files lie under, and the kern inventory's section for a run that keeps or writes one. `run` writes it beside the spec's dump (`kernel_exec._spec_dump`), spawns the process with this process's settlement modes on its command line and the kernel verbs' allocator environment (`kernel_exec._allocator_environment`, `MallocLargeCache=0` on macOS, without which the process keeps the pages its earlier phases freed, and more of them resident), and reads its three pipes at once, each on a thread of its own so the process never waits on this one:

- **stdout**, the answer's one line, decoded by `decode_answer`, which refuses anything the module docs do not specify.
- **stderr**, whose `[phase]`, `[t]` and `[warn]` lines go to `say` as they come. Any other line is held for the message of a failure, and is a failure of its own beside a clean exit.
- **The shipped order**, when `ship` is given, through a pipe the process inherits: the line that counts the bytes, then as many bytes as it counts. `ship` is called with the order (`ShippedOrder`) as soon as the counted bytes are in, while the process goes on to read-back, so the shipped-order walks run beside it. No byte at all at the end of the pipe means the run handed none over.

**The process has one owner**, an `_Exchange`, from its spawn until it is reaped. A process that has not answered and exited, its pipes ended, within `timeout` seconds of its spawn is killed, and so is one whose run ends for any other reason, an interrupt or an error of `say` or `ship` among them. What is left after a kill, the process's end, its readers' and a last call of `ship`, is waited for no longer than `_DRAIN_SECONDS` at each step.

**`ship` is called exactly once, whatever happens**, with the order or with None, so what waits for the order never waits on a run that ended without one: None as soon as the pipe ends empty, and before `run` raises for any failure ahead of the hand-off, the spawn's among them. It is called on a thread of its own, so one that does not return holds `run` no longer than those bounds.

**What it raises.** The first error is the one raised; one that comes of reporting it is a note on it. A refusal the process answers is the exception its class names (`REFUSALS`, and `kern.KernError` with the authoring errors): an error of the sources, which a build records red with its message (`REFUSED`). Everything else is `AfterTablesRunError`, a failure of the run and of no source, which propagates: an exit other than 0, exit 1 (a request or a file of its own the process cannot use) among them, a signal, no answer within the timeout, an answer or a shipped order outside the specification, an order handed over by a run that ends before its emission gives one, and no order from a run that ends after it. An error of `say` or `ship` is raised as it is. A run that ends with no answer, whatever ended it, once its `[phase] readback` line is out and before its `[t] readback` line leaves `readback_exec.failure_summary` in place of `readback_summary.json`, with the failure under `error`, so a run that ends inside read-back never leaves an earlier build's summary beside its font; one that ends before that line leaves the summary that was there. The process writes the summary of a font it refuses itself.
"""

from __future__ import annotations

import contextlib
import json
import math
import os
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Any

from engine.pipeline import (
    build_exec,
    compile_exec,
    emit_gpos,
    emit_gsub,
    glyph_chain_exec,
    glyph_facts,
    kern,
    kern_inventory,
    kernel_exec,
    output_sink,
    readback,
    readback_exec,
)
from engine.pipeline.model import CellId, GlyphRecord, ResolvedSpec
from engine.tools import console
from engine.tools.peak_rss import ReapedPeaks, reap_peaks_bytes

REPO_ROOT = Path(__file__).resolve().parents[2]
REQUEST_FORMAT = "ams-after-tables-request/1"
ANSWER_FORMAT = "ams-after-tables/1"
SHIPPED_FORMAT = "ams-shipped-order/1"
REGULAR_FONT = "Senior-Regular.otf"
BOLD_FONT = "Senior-Bold.otf"
FEA_FILE = "Senior.fea"
# A file nothing writes or reads beside Senior: a kept GDEF and GSUB's key, which a build directory of a checkout may still hold and the run removes once it has compiled the fonts, so no reader takes it for one that describes them.
LAYOUT_BASE_LEFTOVER = "Senior-Regular.layout-base.json"
# The behavior-class record the emission writes beside the font, which `artifact_cycle.BEHAVIOR_CLASSES` reads.
BEHAVIOR_CLASSES_JSON = "behavior_classes.json"
READBACK_SUMMARY = "readback_summary.json"
PIPELINE_SUMMARY = "pipeline_summary.json"
# The texts an emission can write or answer, each named in a request's `emit.outputs` (`engine/build-rs/src/emit.rs`).
EMITTED = ("substitution", "cursive", "kern", "behavior_classes", "emitted_order", "plan")
ANSWER_KEYS = ("format", "phases")
PHASE_KEYS = ("name", "seconds", "resident", "footprint")
PHASES = ("glyph_chain", "font_intent", "readback", "kern_inventory")
# The keys of the answer's summary, `pipeline_summary.json`'s, in that file's order.
SUMMARY_KEYS = (
    "configs",
    "rules_per_config",
    "settled_cell_glyphs",
    "total_glyphs",
    "gsub_rule_count",
    "kern_facing_pairs",
    "kern_rules",
    *glyph_chain_exec.DEFECT_SUMMARY_KEYS,
    "variation_sequences",
    "font",
    "bold_font",
)
# The exception each class of an answer's refusal is raised as, with its message; `kern.KernError` is made from its issues instead.
REFUSALS: dict[str, type[Exception]] = {
    "GlyphChainError": glyph_chain_exec.GlyphChainError,
    "KernInternalError": kern.KernInternalError,
    "KernPlanError": emit_gpos.KernPlanError,
    "EmitError": emit_gsub.EmitError,
    "FontCompileError": compile_exec.FontCompileError,
    "FontSourceError": readback.FontSourceError,
    "ReadbackRunError": readback_exec.ReadbackRunError,
    "ReadbackError": readback.ReadbackError,
    "GlyphFactsError": glyph_facts.GlyphFactsError,
    "KernInventoryRefusal": kern_inventory.KernInventoryRefusal,
    "KernInventoryError": kern_inventory.KernInventoryError,
}
# What a refusal raises, for a caller that records one red with its message.
REFUSED: tuple[type[Exception], ...] = (kern.KernError, *REFUSALS.values())
# How many of `PHASES` have run to their end when a refusal of each class ends the run. The kern stage refuses in the chain and in the inventory.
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
# The refusals the kern inventory's phase ends with, once the three before it have ended: a run asked for no inventory answers none of them there.
INVENTORY_REFUSALS = ("KernError", "KernInternalError", "KernInventoryRefusal", "KernInventoryError")
# The refusals of the emission, which come once the chain's phase has ended and before the shipped order is handed over.
EMISSION_REFUSALS = ("KernPlanError", "EmitError")
# The prefixes of the lines the process writes on stderr as it runs (`engine/tools/console.py`'s protocol).
FORWARDED = (console.PHASE, console.TIMING, console.WARN)
# How long the process may take from its spawn to its exit before it is killed. Over the shipped font's tables it takes under ten seconds (its `[t]` lines), so this stops a process that has hung, not a slow one, with room for a loaded machine.
TIMEOUT = 900
# The longest line a shipped order may start with, and the most bytes it may count for one text: bounds on what a broken line can make this process hold, far above any order's.
SHIPPED_LINE_BYTES = 1 << 16
SHIPPED_TEXT_BYTES = 1 << 30
# How long each thing left after a failure is waited for: the killed process, its readers, whose pipes close with it unless something else holds them open, and a last call of `ship`.
_DRAIN_SECONDS = 10.0


class AfterTablesRunError(build_exec.RunError):
    """The process failed other than by refusing its input, or answered what its module docs do not specify."""


class ShortOrderError(AfterTablesRunError):
    """The shipped order's pipe ended before the bytes its line counts: the process that wrote it stopped in the middle."""


@dataclass(frozen=True)
class ShippedOrder:
    """What the shipped-order walks read, as the build crate's emission writes it (engine/build-rs/src/emit.rs): the shipped settlement order, a settlement TSV with one line a row in the order the settlement lookup ships them (`emitted_order_tsv` in engine/build-rs/src/emit_gsub.rs), and each configuration's label context (`emitted_context_tsv` there), in table order, each as the bytes `kernel_exec.replay_emitted` hands the crate."""

    order: bytes
    contexts: dict[str, bytes]


@dataclass(frozen=True)
class Phase:
    """One phase that ran to its end: its seconds, and the process's resident peak and peak footprint in bytes when it ended, each None where it could not be read. A peak is the process's highest so far, so it is no phase's own: a later phase that holds less reads the one before it."""

    name: str
    seconds: float
    resident: int | None
    footprint: int | None


@dataclass(frozen=True)
class Answer:
    """What a run that wrote everything came to: the object `pipeline_summary.json` holds, its phases, and the reaped process's peaks."""

    summary: dict[str, Any]
    phases: tuple[Phase, ...]
    peaks: ReapedPeaks


def request_document(
    spec: ResolvedSpec,
    tables_dir: Path,
    configs: Sequence[str],
    inputs: str,
    out_dir: Path,
    *,
    namer_dots: Mapping[CellId, GlyphRecord],
    allow: Collection[str],
    commit: str | None,
    inventory: bool,
    ship: str | None,
    root: Path = REPO_ROOT,
) -> dict[str, Any]:
    """The request over `configs`' tables under `tables_dir`, stamped `inputs`, for a run that writes under `out_dir`, as the module docstring says: the namer dot's drawings `namer_dots` and the reviewed contact allow-list `allow`, which the glyph chain's request carries; `commit`, or None for a run that names none; with `inventory`, the kern inventory kept or written; and `ship`, the path the shipped order is written at, or None for a run that hands none over. The glyph files, the glyph-name map and the Manual pages are the checkout `root`'s."""
    out_dir, root = Path(out_dir), Path(root)
    glyph_files, names = compile_exec.font_data(root)
    outputs = {**dict.fromkeys(EMITTED), "behavior_classes": str(out_dir / BEHAVIOR_CLASSES_JSON)}
    chain = glyph_chain_exec.request_document(
        spec,
        tables_dir,
        configs,
        inputs,
        namer_dots=namer_dots,
        allow=allow,
        emit={
            # Null, so the run takes the namer dot's mid-word glyphs from the compile's glyph files.
            "midword": None,
            "outputs": outputs,
            "answered": ["plan"] if ship is None else ["emitted_order", "plan"],
            "contexts": ship is not None,
        },
        compile={
            "glyph_files": [str(path) for path in glyph_files],
            "glyph_names": str(names),
            "outputs": {"regular": str(out_dir / REGULAR_FONT), "bold": str(out_dir / BOLD_FONT)},
            "fea": str(out_dir / FEA_FILE),
        },
    )
    return {
        "format": REQUEST_FORMAT,
        "chain": chain,
        "outputs": {
            "kern_tsv": str(out_dir / kern.KERN_TSV),
            "readback_summary": str(out_dir / READBACK_SUMMARY),
            "kern_classes": str(out_dir / kern.KERN_CLASSES_JSON),
            "glyph_facts": str(out_dir / glyph_facts.FILE_NAME),
            "pipeline_summary": str(out_dir / PIPELINE_SUMMARY),
        },
        "leftover": str(out_dir / LAYOUT_BASE_LEFTOVER),
        "ship": ship,
        "commit": commit,
        "root": str(root),
        "inventory": (
            {
                "pages": [{"name": name, "path": str(root / name)} for name in kern_inventory.MANUAL_PAGES],
                "glyph_names": str(root / kern_inventory.GLYPH_NAMES.name),
                "target": str(out_dir / kern_inventory.KERN_INVENTORY_JSON),
            }
            if inventory
            else None
        ),
    }


def _is_count(value: Any) -> bool:
    return type(value) is int and value >= 0


def _refuse(what: str, value: object) -> AfterTablesRunError:
    return AfterTablesRunError(
        f"after-tables answered {what} that is not what after_tables.rs specifies: {value!r:.300}"
    )


def _shipped_counts(line: bytes, configs: Sequence[str]) -> tuple[int, dict[str, int]]:
    """The order's byte count and each context's, from the line a shipped order over `configs`' tables starts with."""
    try:
        header = (
            json.loads(line, object_pairs_hook=glyph_chain_exec.unique_fields)
            if line.endswith(b"\n")
            else None
        )
    except ValueError:
        header = None
    if (
        not isinstance(header, dict)
        or tuple(header) != ("format", "order", "contexts")
        or header["format"] != SHIPPED_FORMAT
        or not isinstance(header["contexts"], list)
        or not all(isinstance(entry, list) and len(entry) == 2 for entry in header["contexts"])
        or [config for config, _count in header["contexts"]] != list(configs)
        or not all(
            _is_count(count) and count <= SHIPPED_TEXT_BYTES
            for count in (header["order"], *(count for _config, count in header["contexts"]))
        )
    ):
        raise AfterTablesRunError(
            f"the shipped order starts with no {SHIPPED_FORMAT} line over {', '.join(configs)}: {line[:200]!r}"
        )
    return header["order"], dict(header["contexts"])


def read_shipped(stream: IO[bytes], configs: Sequence[str]) -> ShippedOrder | None:
    """The shipped order over `configs`' tables from `stream`, as after_tables.rs's **The shipped order** gives it: one line that counts the bytes, then the order's and each context's, read by their counts without waiting for the end of the stream; or None for a stream that ends with no byte. Raises `AfterTablesRunError` for a line of another form or over other configurations, and `ShortOrderError` for a stream that ends inside the line or short of its counts."""
    line = stream.readline(SHIPPED_LINE_BYTES)
    if not line:
        return None
    if not line.endswith(b"\n") and len(line) < SHIPPED_LINE_BYTES:
        raise ShortOrderError(f"the shipped order ends inside its first line: {line[:200]!r}")
    order, contexts = _shipped_counts(line, configs)

    def take(count: int, what: str) -> bytes:
        taken = stream.read(count)
        if len(taken) != count:
            raise ShortOrderError(
                f"the shipped order's line counts {count} bytes of {what}, where the stream ends after {len(taken)}"
            )
        return taken

    return ShippedOrder(
        take(order, "the order"),
        {config: take(count, f"the context of {config}") for config, count in contexts.items()},
    )


def _decoded_summary(summary: Any, configs: Sequence[str], out_dir: Path) -> dict[str, Any]:
    if not isinstance(summary, dict) or tuple(summary) != SUMMARY_KEYS:
        raise _refuse("a summary", summary)
    try:
        glyph_chain_exec.decode_summary({key: summary[key] for key in glyph_chain_exec.SUMMARY_KEYS})
    except glyph_chain_exec.GlyphChainAnswerError as error:
        raise AfterTablesRunError(f"after-tables answered a summary of another form: {error}") from None
    if (
        summary["configs"] != list(configs)
        or not all(_is_count(summary[key]) for key in ("gsub_rule_count", "kern_rules"))
        or summary["font"] != str(out_dir / REGULAR_FONT)
        or summary["bold_font"] != str(out_dir / BOLD_FONT)
    ):
        raise _refuse("a summary of another run", summary)
    return summary


def _decoded_refusal(refused: Any) -> tuple[str, Exception]:
    """A refusal's class and the exception it is raised as."""
    if not isinstance(refused, dict):
        raise _refuse("a refusal", refused)
    name, message, issues = (refused.get(key) for key in ("class", "message", "issues"))
    keys = ("class", "message", "issues") if name == "KernError" else ("class", "message")
    if not isinstance(name, str) or not isinstance(message, str):
        raise _refuse("a refusal", refused)
    if name not in REFUSED_AFTER or tuple(refused) != keys:
        raise _refuse("a refusal", refused)
    if name != "KernError":
        return name, REFUSALS[name](message)
    if (
        not isinstance(issues, list)
        or not issues
        or not all(
            isinstance(issue, list) and len(issue) == 2 and all(isinstance(part, str) for part in issue)
            for issue in issues
        )
    ):
        raise _refuse("kern issues", issues)
    return name, kern.KernError([(code, text) for code, text in issues])


def decode_answer(
    stdout: bytes, configs: Sequence[str], out_dir: Path, *, inventory: bool
) -> tuple[tuple[Phase, ...], dict[str, Any] | None, tuple[str, Exception] | None]:
    """The answer line of a run over `configs`' tables into `out_dir`, with or without a kern inventory: the phases that ran, and its summary, or its refusal as the class and the exception it is raised as. Raises `AfterTablesRunError` for a line after_tables.rs does not specify, one with a field twice and one whose phases are not the ones its ending comes after among them: every phase of the run for a summary, and the ones `REFUSED_AFTER` gives for a refusal, less the inventory's (`INVENTORY_REFUSALS`) in a run without one."""
    text = stdout.decode(errors="replace")
    try:
        answer = json.loads(text, object_pairs_hook=glyph_chain_exec.unique_fields)
    except ValueError:
        answer = None
    if (
        text.count("\n") != 1
        or not text.endswith("\n")
        or not isinstance(answer, dict)
        or tuple(answer) not in ((*ANSWER_KEYS, "summary"), (*ANSWER_KEYS, "refused"))
        or answer["format"] != ANSWER_FORMAT
        or not isinstance(answer["phases"], list)
    ):
        raise _refuse("a line", text)
    for phase in answer["phases"]:
        if (
            not isinstance(phase, dict)
            or tuple(phase) != PHASE_KEYS
            or type(phase["seconds"]) not in (int, float)
            or not 0 <= phase["seconds"] < math.inf
            or not all(phase[key] is None or _is_count(phase[key]) for key in ("resident", "footprint"))
        ):
            raise _refuse("a phase", phase)
    phases = tuple(Phase(**phase) for phase in answer["phases"])
    whole = len(PHASES) if inventory else len(PHASES) - 1
    summary, refused = None, None
    if "summary" in answer:
        summary = _decoded_summary(answer["summary"], configs, out_dir)
        ended, after = "a summary", (whole,)
    else:
        refused = _decoded_refusal(answer["refused"])
        ended, after = f"a {refused[0]}", REFUSED_AFTER[refused[0]]
        if not inventory and refused[0] in INVENTORY_REFUSALS:
            after = tuple(count for count in after if count < whole)
    names = [phase.name for phase in phases]
    if names not in [list(PHASES[:count]) for count in after]:
        raise AfterTablesRunError(f"after-tables answered {ended} after the phases {names!r}")
    return phases, summary, refused


class _Handoff:
    """Calls `ship` once: with what the first `give` is handed, and never again."""

    def __init__(self, ship: Callable[[ShippedOrder | None], None] | None) -> None:
        self._ship = ship
        self._lock = threading.Lock()
        self._given = False

    def give(self, order: ShippedOrder | None) -> None:
        with self._lock:
            if self._given:
                return
            self._given = True
        if self._ship is not None:
            self._ship(order)

    def withhold(self, error: BaseException) -> None:
        """Give None for a run that `error` ended, on a thread waited for no longer than `_DRAIN_SECONDS`. What `ship` raises is a note on `error`, which is the failure to report."""

        def work() -> None:
            try:
                self.give(None)
            except BaseException as failed:
                error.add_note(f"`ship` failed when told there is no shipped order: {failed!r}")

        thread = threading.Thread(target=work, daemon=True, name="after-tables")
        thread.start()
        thread.join(_DRAIN_SECONDS)


class _Exchange:
    """The owner of one process, its pipes and the thread that reads each, and what they read: the answer's bytes (`stdout`), the stderr lines that are no console line (`held`), whether the shipped order came whole (`handed`), and whether its lines say it is inside read-back (`reading_back`).

    `start` spawns the process and `finish` waits for its end. Leaving the context, however the run went, kills a process that is not reaped and waits for it and its readers, each wait bounded. A stream is closed by the thread that reads it, since a close waits for a read another thread has under way, so a reader still waiting on a pipe that something else holds open is left behind with it.

    A reader that fails, as `say` or `ship` may, or over an order of another form, leaves its exception in `failure` and kills the process (`stopped`), since nothing it answers can stand; one whose order ends short kills nothing, since the process that wrote it is ending and its exit says why.
    """

    def __init__(
        self, configs: Sequence[str], handoff: _Handoff, say: Callable[[str], None], timeout: float
    ) -> None:
        self.stdout = b""
        self.held: list[str] = []
        self.handed = False
        self.reading_back = False
        self.failure: BaseException | None = None
        self.stopped = False
        self._configs = configs
        self._handoff = handoff
        self._say = say
        self._timeout = timeout
        self._process: subprocess.Popen | None = None
        self._deadline = math.inf
        self._order: IO[bytes] | None = None
        self._sink: IO[bytes] | None = None
        self._readers: dict[IO[bytes], threading.Thread] = {}

    def __enter__(self) -> _Exchange:
        return self

    def order_pipe(self) -> str:
        """Make the pipe the shipped order comes through, whose write end the process inherits, and return the path it writes the order at."""
        order, sink = os.pipe()
        self._order, self._sink = os.fdopen(order, "rb"), os.fdopen(sink, "wb", buffering=0)
        return f"/dev/fd/{sink}"

    def _streams(self) -> list[tuple[Callable[[IO[bytes]], None], IO[bytes]]]:
        """Each pipe there is to read, with what reads it."""
        streams: list[tuple[Callable[[IO[bytes]], None], IO[bytes]]] = []
        if self._order is not None:
            streams.append((self._read_order, self._order))
        if self._process is not None:
            assert self._process.stdout is not None and self._process.stderr is not None
            streams += [
                (self._read_stdout, self._process.stdout),
                (self._read_stderr, self._process.stderr),
            ]
        return streams

    def start(self, arguments: Sequence[str]) -> None:
        """Spawn the binary with `arguments`, start its clock, and start reading what it writes."""
        self._process = build_exec.spawn(
            arguments,
            stdin=subprocess.DEVNULL,
            pass_fds=() if self._sink is None else (self._sink.fileno(),),
            env=kernel_exec._allocator_environment(),
        )
        self._deadline = time.monotonic() + self._timeout
        if self._sink is not None:
            self._sink.close()
        for read, stream in self._streams():
            self._readers[stream] = self._reader(self._process, read, stream)
            self._readers[stream].start()

    def finish(self) -> ReapedPeaks:
        """Wait for the process to exit and its pipes to end, and return its reaped peaks, or raise what stopped it short of an answer: the failure of a reader that killed it, no exit within the timeout, an exit other than 0, a pipe that has not ended by then, an order cut short, or a line on stderr beside a clean exit."""
        process = self._process
        assert process is not None
        late = AfterTablesRunError(
            f"the build binary gave no answer within {self._timeout:g} seconds on after-tables"
        )
        for reader in self._readers.values():
            reader.join(max(0.0, self._deadline - time.monotonic()))
        exited = build_exec.exited_by(process, self._deadline)
        if self.stopped and self.failure is not None:
            raise self.failure
        if not exited:
            raise late
        peaks = reap_peaks_bytes(process)
        if process.returncode is None:
            process.wait()
        errors = "\n".join(self.held).strip().removeprefix("ams-build: ")
        if process.returncode != 0:
            raise AfterTablesRunError(
                f"the build binary exited {process.returncode} on after-tables: {errors}"
            )
        if any(reader.is_alive() for reader in self._readers.values()):
            raise late
        if self.failure is not None:
            raise self.failure
        if self.held:
            raise AfterTablesRunError(
                f"the build binary wrote to stderr on a clean after-tables exit: {errors}"
            )
        return peaks

    def __exit__(self, *_exc: object) -> None:
        if self._process is not None:
            self._process.kill()
            with contextlib.suppress(subprocess.TimeoutExpired):
                self._process.wait(_DRAIN_SECONDS)
        if self._sink is not None:
            self._sink.close()
        drained = time.monotonic() + _DRAIN_SECONDS
        for _read, stream in self._streams():
            reader = self._readers.get(stream)
            if reader is None or reader.ident is None:
                stream.close()
            else:
                reader.join(max(0.0, drained - time.monotonic()))

    def _reader(
        self, process: subprocess.Popen, read: Callable[[IO[bytes]], None], stream: IO[bytes]
    ) -> threading.Thread:
        """The thread that runs `read` over `stream` and closes it."""

        def work() -> None:
            try:
                read(stream)
            except BaseException as error:
                if self.failure is None:
                    self.failure = error
                if not isinstance(error, ShortOrderError):
                    self.stopped = True
                    process.kill()
            finally:
                stream.close()

        return threading.Thread(target=work, daemon=True, name="after-tables")

    def _read_stdout(self, stream: IO[bytes]) -> None:
        self.stdout = stream.read()

    def _read_stderr(self, stream: IO[bytes]) -> None:
        for raw in stream:
            line = raw.decode(errors="replace").rstrip("\n")
            if not line.startswith(FORWARDED):
                self.held.append(line)
                continue
            if line == f"{console.PHASE}readback":
                self.reading_back = True
            elif line.startswith(f"{console.TIMING}readback "):
                self.reading_back = False
            self._say(line)

    def _read_order(self, stream: IO[bytes]) -> None:
        order = read_shipped(stream, self._configs)
        self.handed = order is not None
        self._handoff.give(order)
        del order
        if stream.read(1):
            raise AfterTablesRunError("the shipped order holds more bytes than its line counts")


def _leave_failure(out_dir: Path, error: BaseException) -> None:
    """Write `readback_exec.failure_summary` for a run that `error` ended inside read-back with no answer. A summary that cannot be written, as when that is what stopped the run, is noted on `error`, which is the failure to report."""
    if isinstance(error, AfterTablesRunError):
        failure = error
    else:
        failure = AfterTablesRunError(f"the run was stopped inside read-back by {error!r}")
    try:
        output_sink.write_output(
            out_dir / READBACK_SUMMARY,
            readback_exec.failure_summary(out_dir / REGULAR_FONT, failure),
            keep_if_equal=True,
        )
    except OSError as unwritten:
        error.add_note(f"{out_dir / READBACK_SUMMARY} could not be written: {unwritten}")


def run(
    spec: ResolvedSpec,
    tables_dir: Path,
    configs: Sequence[str],
    inputs: str,
    out_dir: Path,
    *,
    namer_dots: Mapping[CellId, GlyphRecord],
    allow: Collection[str],
    commit: str | None = None,
    inventory: bool = False,
    ship: Callable[[ShippedOrder | None], None] | None = None,
    say: Callable[[str], None] = console.say,
    root: Path = REPO_ROOT,
    timeout: float = TIMEOUT,
) -> Answer:
    """Run the process over `configs`' tables under `tables_dir`, stamped `inputs`, into the directory `out_dir`, and return what it came to, as the module docstring says. The arguments are `request_document`'s, but for `ship`, which is called with the shipped order, `say`, which is called with each console line as it comes, both on threads of this call's own, and `timeout`, in seconds."""
    out_dir = Path(out_dir)
    handoff = _Handoff(ship)
    exchange = _Exchange(configs, handoff, say, timeout)
    try:
        build_exec.ensure_built()
        dump = kernel_exec._spec_dump(spec)
        with tempfile.TemporaryDirectory() as scratch, exchange:
            request = request_document(
                spec,
                tables_dir,
                configs,
                inputs,
                out_dir,
                namer_dots=namer_dots,
                allow=allow,
                commit=commit,
                inventory=inventory,
                ship=None if ship is None else exchange.order_pipe(),
                root=root,
            )
            path = Path(scratch) / "request.json"
            path.write_text(json.dumps(request) + "\n")
            exchange.start(
                ["after-tables", str(dump), str(path), *kernel_exec.settlement_flags(), "--timings"]
            )
            peaks = exchange.finish()
        phases, summary, refused = decode_answer(exchange.stdout, configs, out_dir, inventory=inventory)
        shipped = bool(phases) and (refused is None or refused[0] not in EMISSION_REFUSALS)
        if ship is not None and exchange.handed != shipped:
            raise AfterTablesRunError(
                f"after-tables handed {'a' if exchange.handed else 'no'} shipped order over in a run that ended with {'a summary' if refused is None else refused[0]}"
            )
    except BaseException as error:
        if exchange.reading_back:
            _leave_failure(out_dir, error)
        handoff.withhold(error)
        raise
    if refused is not None:
        raise refused[1]
    assert summary is not None
    return Answer(summary, phases, peaks)
