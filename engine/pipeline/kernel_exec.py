"""Run the kernel's commands that something beside a build starts, `ams kernel <command>`, and decode their answers: the Blood package `engine/kernel-blood`. `resolve_kern` resolves the kern stage's records for the review server's kern editor. A build and the deep replay start their kernels themselves (`ams build`, `ams replay`).

`engine/tools/ams_program.py` has the program compiled and starts it. A function here that may have it compiled runs `ams_program.ensure_built` first. One told not to (`build` false) runs the binary on disk, and raises `ams_program.StaleError` when there is none or it is not the one its sources make (`ams_program.require_current`).

`resolve_kern` is the kern stage's resolution (`kern.resolve`): one `resolve-kern` process reads the spec dump, the kern request (`kernel_io.kern_request_json`) and the table's join rows, each on a pipe of its own, makes each reported configuration's view of the table, and answers every break with the configurations that reach it, then the sides and the facing pairs, or the authoring errors, or the message of an invariant of the stage that fails. It returns plain data (`ResolvedKern`), since this module does not import `kern`. Its caller says whether it may build the program first, and the review server's kern routes call it with `build` false.

`_spec_dump` holds one dump of each live spec for every run that reads one from a file, as the draws' do (`minting.draw`).

Every invocation is waited for up to a limit, and one that has not answered by then is killed and raises `KernelRunError` (`_run_kernel_reaped`'s `timeout`).

Every invocation's result is checked strictly against the CLI contract. Exit 2 is a usage error, which for a well-formed invocation means the subcommand is missing or the flag sets on the two sides have diverged. Any other nonzero exit is the kernel rejecting its inputs. Output on stderr after a clean exit is a failure.
"""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, Any

from engine.pipeline import kernel_io, table
from engine.pipeline.model import CellId, GlyphRecord, ResolvedSpec, kern_glyph_cell
from engine.pipeline.table import DecisionTable, JoinTable
from engine.tools import ams_program
from engine.tools.peak_rss import ReapedPeaks, reap_peaks_bytes

# The word that names the kernel's commands (`ams_program.command`).
GROUP = "kernel"
# How a command of the kernel starts. A test puts a stand-in here.
COMMAND = ams_program.command(GROUP)


# How long a kernel call is waited for before it is killed: a limit that stops a kernel that has hung, not one that bounds a slow one.
TIMEOUT = 1800

# One scratch dump per live spec, keyed on identity. Each entry holds the spec itself so its id cannot be reused while the entry exists. A dump costs about ten milliseconds and a couple of hundred kilobytes, which every run over the spec would otherwise pay. The cap is small because the callers that matter hold one spec, and eviction deletes the dump's directory.
_SPEC_DUMPS: OrderedDict[int, tuple[ResolvedSpec, tempfile.TemporaryDirectory | None, Path]] = OrderedDict()
_SPEC_DUMPS_CAP = 4
_SPEC_DUMPS_LOCK = threading.Lock()


class KernelRunError(ams_program.RunError):
    """The binary refused the invocation, exited nonzero, reported an error on a clean exit, or left a stream unwritten."""


def _spawn_kernel(
    arguments: list[str],
    *,
    stdin: int | None,
    env: Mapping[str, str] | None = None,
    pass_fds: Sequence[int] = (),
) -> subprocess.Popen:
    """Spawn the binary. `stdin` is the child's standard input as `subprocess.Popen` takes it: `subprocess.PIPE` for a pipe the caller writes through `communicate`, a descriptor the child reads, or None for this process's own. With `env`, the child runs with that environment instead of this process's. `pass_fds` are the descriptors the child inherits at their own numbers (`_InheritedPipes`); `subprocess` closes every other descriptor in the child, so a child spawned beside another call's never holds that call's pipes. Raises `KernelRunError` for a missing binary."""
    try:
        return ams_program.spawn(arguments, stdin=stdin, env=env, pass_fds=pass_fds)
    except FileNotFoundError:
        raise KernelRunError(str(ams_program.missing(arguments[0]))) from None


def _no_answer(arguments: list[str], verb: str, timeout: float) -> KernelRunError:
    return KernelRunError(
        f"the kernel gave no answer within {timeout:.0f} seconds on {verb} ({' '.join(arguments)})"
    )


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

    `_run_kernel_reaped` runs it. This process closes its read ends right after the spawn, and after a failed spawn too (`close_read_ends`): a read end it kept would keep a child that exits early from breaking the pipe, and the writer would block for good. Then one daemon thread a pipe writes its input and closes the write end (`start`), so a writer an interrupted call leaves never holds the interpreter open. Each writer takes its write end from this object under a lock as it begins, so every write end has one owner, the writer that took it or this object, and only its owner closes it. A broken pipe ends a writer quietly, since the child has exited or closed the pipe, and the child's exit status says why; Python ignores SIGPIPE, so the write raises `BrokenPipeError` instead of ending the process. Once the child is reaped, every writer is joined (`finish`): a writer that failed any other way fails the call, and a child that exited 0 must not have broken any input's pipe, so every writer wrote all of its input into its pipe. That checks what was written, not what the child read: an input that fits in a pipe's buffer is written whole whether or not the child reads it. A wait that ends in an exception kills and reaps the child, then closes every write end no writer has taken and joins every writer that took one (`abort`), so none is left blocked and no writer outlives the call; a writer whose start the exception cut short before it took its write end finds it closed and ends without writing. As a context manager it closes, on exit, every descriptor no writer has taken over, so a call that never spawns leaks none.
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
) -> tuple[subprocess.CompletedProcess, ReapedPeaks]:
    """Run the binary to completion (`_spawn_kernel`), with the child's inputs on inherited pipes or none, waiting at most `timeout` seconds, and return beside its exit code and output the child process's own resident peak and peak footprint in bytes (`peak_rss.reap_peaks_bytes`), either None where it cannot be read. `communicate` reaps the child with `waitpid`, which discards its resource usage and its footprint, so this drains each pipe on a thread of its own and, once both are closed, waits for the child's exit, reads its peak footprint and reaps it with `os.wait4`. The kernel starts no process of its own, so both figures are the kernel's. `env` is the child's environment, as `_spawn_kernel` takes it. With `pipes`, the child inherits their read ends and their writers run while it does, and once it is reaped they are joined and checked (`_InheritedPipes`); without them, it inherits this process's standard input. Raises `KernelRunError` for a missing binary, for a timeout after killing the child, or for an input whose writer failed, or whose pipe broke under a child that exited 0. An interrupt while it waits kills and reaps the child before it propagates, and then closes every write end no writer has taken and joins the writers (`_InheritedPipes.abort`), so no kernel process outlives its caller's cleanup, and no writer outlives the call."""
    try:
        process = _spawn_kernel(
            arguments,
            stdin=pipes.stdin if pipes is not None else None,
            env=env,
            pass_fds=pipes.pass_fds if pipes is not None else (),
        )
    finally:
        if pipes is not None:
            pipes.close_read_ends()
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


def _spec_dump(spec: ResolvedSpec) -> Path:
    """The path of this spec's `spec.json`, dumped once per spec identity per process. Every run over a spec reads the same file, so a caller that runs a hundred of them writes it once. The entry holds the spec so its `id` cannot be reused while the dump stands for it, and holds the `TemporaryDirectory` so eviction removes the file instead of garbage collection."""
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


KERN_BREAKS_KEYS = frozenset({"configs", "sets", "breaks"})
"""The keys of the breaks that open a `resolve-kern` answer: the configurations, the distinct configuration lists, and the breaks."""

CellPair = tuple[CellId, CellId]


@dataclass(frozen=True)
class KernBreaks:
    """The breaks a `resolve-kern` answer opens with (`ResolvedKern.breaks`): the configurations the breaks name (`configs`: the reported configurations, then the table whole, `table.TABLE`, then each overlay configuration), and every break in the kernel's merged order with its configurations in the order they reach it (`merged`)."""

    configs: tuple[str, ...] = ()
    merged: dict[CellPair, tuple[str, ...]] = field(default_factory=dict)


KernTableInput = tuple[DecisionTable, JoinTable]
"""The table as `resolve_kern` takes it: its decision table, of which only the beside lists, the sets and their masks are read, and its join table."""


def _kern_table(joins_path: str, pair: KernTableInput) -> kernel_io.KernTable:
    """The table `pair` as the kern request names it (`kernel_io.KernTable`): the join TSV of its join table at `joins_path`, the labels its windows head lists beside each boundary by key (`table.BESIDE_KEYS`), none for a key the head lacks, the head's sets (`Combinations.sets`), and the head's masks for each key, which run parallel to the labels sorted. The kernel refuses a request whose sets differ from the join TSV's, so a head and a join table of two builds do not meet."""
    decision, _joins = pair
    return kernel_io.KernTable(
        joins=joins_path,
        beside={key: getattr(decision, key) or frozenset() for key in table.BESIDE_KEYS},
        sets=decision.combinations.sets,
        masks={key: decision.combinations.beside.get(key, ()) for key in table.BESIDE_KEYS},
    )


def _kern_output(
    spec: ResolvedSpec,
    cells: Sequence[tuple[CellId, GlyphRecord]],
    realized: Sequence[tuple[CellId, GlyphRecord]],
    configs: Sequence[str],
    pair: KernTableInput,
    ss10: Sequence[tuple[str, int]],
    *,
    build: bool,
) -> bytes:
    """Run `resolve-kern` over one kern request as `resolve_kern` says, and return its standard output. A failure the CLI contract distinguishes raises `KernelRunError`."""
    if build:
        ams_program.ensure_built()
    else:
        ams_program.require_current()
    request: list[bytes] = []

    def write_request(descriptor: int) -> None:
        _write_all(descriptor, memoryview(request[0]))

    inputs: dict[str, Callable[[int], None]] = {
        "spec": _feed_bytes(kernel_io.spec_bytes(spec)),
        "request": write_request,
        "joins": _feed_bytes(table.join_tsv(pair[1]).encode()),
    }
    with _InheritedPipes(inputs, stdin="request") as pipes:
        request.append(
            kernel_io.kern_request_bytes(
                spec,
                cells,
                realized,
                configs,
                _kern_table(pipes.path("joins"), pair),
                ss10,
            )
        )
        arguments = [*COMMAND, "resolve-kern", pipes.path("spec"), "-"]
        finished, _peaks = _run_kernel_reaped(arguments, "resolve-kern", timeout=TIMEOUT, pipes=pipes)
    errors = finished.stderr.decode(errors="replace").strip()
    if finished.returncode == 2:
        raise KernelRunError(
            f"kernel does not support resolve-kern yet, or rejected the invocation as a usage error: {errors} ({' '.join(arguments)})"
        )
    if finished.returncode != 0:
        raise KernelRunError(f"the kernel exited {finished.returncode} on resolve-kern: {errors}")
    if errors:
        raise KernelRunError(f"the kernel wrote to stderr on a clean resolve-kern exit: {errors}")
    return finished.stdout


def kern_cells(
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


def _issues_of(answer: Mapping[str, Any]) -> tuple[tuple[str, ...], tuple[tuple[str, str], ...]]:
    """The configurations and the authoring errors of a `{"configs": [...], "issues": [[code, message], ...]}` answer: distinct names, and nonempty `[code, message]` pairs. Anything else raises `KernelRunError`."""
    configs, issues = answer["configs"], answer["issues"]
    if (
        not isinstance(configs, list)
        or not all(isinstance(config, str) for config in configs)
        or len(set(configs)) != len(configs)
    ):
        raise KernelRunError(f"resolve-kern named its configurations {configs!r:.200}, not distinct names")
    if (
        not isinstance(issues, list)
        or not issues
        or not all(
            isinstance(issue, list) and len(issue) == 2 and all(isinstance(part, str) for part in issue)
            for issue in issues
        )
    ):
        raise KernelRunError(
            f"resolve-kern answered issues that are not [code, message] pairs: {issues!r:.200}"
        )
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


def _kern_breaks_of(answer: Mapping[str, Any], cells: Sequence[CellId]) -> _DecodedBreaks:
    """Decode the `configs`, `sets` and `breaks` of a `resolve-kern` answer over the cells its indexes count through: the configurations distinct names, the configuration lists indexes into them with the empty list first, and each break two of the cells and a nonempty one of the lists, no break twice. Anything else raises `KernelRunError`."""
    if not all(isinstance(answer[key], list) for key in KERN_BREAKS_KEYS):
        raise KernelRunError("resolve-kern answered configs, sets and breaks that are not all lists")
    configs = answer["configs"]
    if not all(isinstance(config, str) for config in configs) or len(set(configs)) != len(configs):
        raise KernelRunError(f"resolve-kern named its configurations {configs[:20]!r}, not distinct names")
    try:
        if answer["sets"][:1] != [[]] or any(min(members, default=0) < 0 for members in answer["sets"]):
            raise IndexError
        sets = [tuple(configs[index] for index in members) for members in answer["sets"]]
    except IndexError, TypeError:
        raise KernelRunError(
            "resolve-kern answered configuration lists that are not indexes into its configurations, the empty list first"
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
            f"resolve-kern answered a break that is not two of its {len(cells)} cells and a nonempty one of its {len(sets)} configuration lists: {row!r}"
        ) from None
    if len(merged) != len(answer["breaks"]):
        raise KernelRunError("resolve-kern answered a break twice")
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


def resolution_of(spec: ResolvedSpec, answer: Mapping[str, Any], cells_of: Sequence[CellId]) -> ResolvedKern:
    """The resolution `answer` holds, an object of `RESOLVE_KERN_KEYS`, over the cells its indexes count through (`kern_cells`): the breaks (`_kern_breaks_of`), each side `[rune, facing, stance, state, bitmap, mixed]`, each cell's leading and following side once, and each facing pair `[leading side, following side, by, deciders, configs, members]` over the sides, the spec's kern records, the configuration lists and the breaks. Anything else raises `KernelRunError`."""
    decoded = _kern_breaks_of(answer, cells_of)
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


def resolve_kern(
    spec: ResolvedSpec,
    cells: Sequence[tuple[CellId, GlyphRecord]],
    realized: Sequence[tuple[CellId, GlyphRecord]],
    configs: Sequence[str],
    pair: KernTableInput,
    ss10: Sequence[tuple[str, int]],
    *,
    build: bool = True,
) -> ResolvedKern:
    """Resolve the spec's kern records with the kernel's `resolve-kern` subcommand (`engine/kernel-blood/kern_pairs.blood`) and return the answer as plain data (`ResolvedKern`), which `kern.resolve` decodes into a `kern.KernResolution`. `cells` are the minted cells with their glyph records, in the order of the stage's glyph mapping; `realized` the overlay source cells the stage realized; `configs` the configuration tokens kern.tsv reports, each of which the kernel makes its view of the table for; `pair` the table as `(decision, joins)`; and `ss10` each letter's copy with its source cell's index, counting through `cells` and then `realized`. One process reads the spec dump (`kernel_io.spec_bytes`), the kern request (`kernel_io.kern_request_bytes`, on its standard input) and the table's join rows (`table.join_tsv`), each through a pipe it inherits (`_InheritedPipes`), so nothing reaches the disk, and it reads every one to its end before it answers. A cell index in the answer counts through `cells`, `realized` and then the spec's kern glyphs in their order, each standing for its own cell (`model.kern_glyph_cell`).

    With `build` false it runs the binary already built and no compiler, raising `ams_program.StaleError` when there is none or it does not run the code on disk. A failure the CLI contract distinguishes, or an answer that is not a resolution of these cells, the authoring errors, or an internal error's message, raises `KernelRunError`.
    """
    stdout = _kern_output(spec, cells, realized, configs, pair, ss10, build=build)
    try:
        answer = json.loads(stdout)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise KernelRunError(f"the kernel's resolve-kern answer is not JSON: {error}") from None
    internal = _internal_of(answer)
    if internal is not None:
        return ResolvedKern(internal=internal)
    if isinstance(answer, dict) and answer.keys() == {"configs", "issues"}:
        configs, issues = _issues_of(answer)
        return ResolvedKern(breaks=KernBreaks(configs=configs), issues=issues)
    if not isinstance(answer, dict) or answer.keys() != RESOLVE_KERN_KEYS:
        raise KernelRunError(
            f"resolve-kern answered {stdout[:200]!r} where one resolution, {{configs, issues}} or {{internal}} object was asked for"
        )
    return resolution_of(spec, answer, kern_cells(spec, cells, realized))
