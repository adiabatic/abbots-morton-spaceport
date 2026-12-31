"""Run the kernel's commands that something beside a build starts, `ams kernel <command>`, and decode their answers: the Blood package `engine/kernel-blood`. `resolve_kern` resolves the kern stage's records for the review server's kern editor, and `replay_strings` runs the string replay for the deep replay. A build starts its kernels itself (`ams build`). `kernel_threads_default` and `replay_threads_default` give the widths the artifact cycle hands it, and one run by hand reads the same variables itself (`width_of` in `engine/build-blood/build_command.blood`).

`engine/tools/ams_program.py` builds the program and holds the lock its starts take. A function here that may build runs `ams_program.ensure_built` first. One told not to build (`build` false) runs the binary a build left, and raises `ams_program.StaleError` when there is none or it does not run the code on disk (`ams_program.require_same_code`).

`resolve_kern` is the kern stage's resolution (`kern.resolve`): one `resolve-kern` process reads the spec dump, the kern request (`kernel_io.kern_request_json`) and the table's join rows, each on a pipe of its own, makes each reported configuration's view of the table, and answers every break with the configurations that reach it, then the sides and the facing pairs, or the authoring errors, or the message of an invariant of the stage that fails. It returns plain data (`ResolvedKern`), since this module does not import `kern`. Its caller says whether it may build the program first, and the review server's kern routes call it with `build` false.

`replay_strings` is the enumeration-completeness check, which every build makes at its own length (`engine/build-blood/table_gates.blood`) and `engine/tools/deep_replay.py` makes here at a greater one. A `replay-strings` process reads the settlement TSV of the table the build wrote and walks every text up to the maximum length under each named combination of the settlement sets, or only the texts naming the families the caller says changed, checking each window against the kernel's own settlement, every named combination in one process: `default` over every text, and any other over the texts in which each of its sets changes a letter. A disagreement raises `ReplayDisagreement` with the kernel's message, which names the configuration, the window and the text.

`_spec_dump` holds one dump of each live spec for every run that reads one from a file: the replay's, the draws' (`minting.draw`) and the sweeps' (`engine/tools/sweep_run_exec.py`, `engine/tools/sweep_facts_exec.py`).

Every invocation is waited for up to a limit, and one that has not answered by then is killed and raises `KernelRunError` (`_run_kernel_reaped`'s `timeout`). `resolve-kern` waits `TIMEOUT`. `replay-strings` grows with the alphabet, so its limit is derived at the call from the size of the spec's alphabet (`replay_timeout`), and is never less than `TIMEOUT`.

Every invocation's result is checked strictly against the CLI contract. Exit 2 is a usage error, which for a well-formed invocation means the subcommand is missing or the flag sets on the two sides have diverged. Any other nonzero exit is the kernel rejecting its inputs. Output on stderr after a clean exit is a failure.
"""

from __future__ import annotations

import contextlib
import json
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, Any

from engine.pipeline import kernel_io, labels, table
from engine.pipeline.model import CellId, GlyphRecord, ResolvedSpec, kern_glyph_cell
from engine.pipeline.table import DecisionTable, JoinTable
from engine.tools import ams_program
from engine.tools.cores import usable_cores
from engine.tools.peak_rss import ReapedPeaks, reap_peaks_bytes

# The word that names the kernel's commands (`blood_build.GROUPS`).
GROUP = "kernel"
# How a command of the kernel starts. A test puts a stand-in here.
COMMAND = ams_program.command(GROUP)
# What a build (`run_build.build`), gate:conform's sweep (`run_build.conform_run`) and each deep replay unit (`replay_strings`) add to the environment of their process on macOS (`_allocator_environment`), whose memos grow through doublings into tables of gigabytes. `MallocLargeCache=0` turns off the allocator's cache of freed large allocations, so a table that a memo, the enumeration's base index or its item table outgrows goes back to the system when it is freed, rather than staying resident and in the footprint until the kernel reclaims it at a time of its own choosing. The tables and a walk's counts are the same either way.
KERNEL_ALLOCATOR_ENVIRONMENT = {"MallocLargeCache": "0"}


def kernel_threads_default() -> int:
    """How many threads the table build's re-settle runs on (`engine/kernel-blood/resettle.blood`): `AMS_KERNEL_THREADS` when it is set, and otherwise the usable cores. Over the whole alphabet the re-settle takes 59 s of a 255 s build at 6 threads, and its spans are independent, so every core shortens it. A stated width is floored at one and not capped here: the cycle's `artifact_cycle.kernel_threads_budget` caps either at the usable cores. A value that is not a bare count (a typo, an empty variable) raises instead of falling back to the default, since this variable is what someone sets to keep a build out of swap, and a width they did not ask for defeats that."""
    stated = os.environ.get("AMS_KERNEL_THREADS")
    if stated is not None:
        try:
            return max(1, int(stated))
        except ValueError:
            raise RuntimeError(
                f"AMS_KERNEL_THREADS={stated!r} is not a width: it takes a bare decimal count of threads for the table build, and leaving it unset is what asks for the default."
            ) from None
    return usable_cores()


def replay_threads_default() -> int:
    """How many threads the string replay walks the combinations of the settlement sets on, in its one kernel process, which walks at most one combination a thread: `AMS_REPLAY_THREADS` when it is set, and otherwise the usable cores. The cycle's `artifact_cycle.replay_threads_budget` caps it at the usable cores. A stated width is floored at one and not capped here, and a value that is not a bare count raises, as with `AMS_KERNEL_THREADS`."""
    stated = os.environ.get("AMS_REPLAY_THREADS")
    if stated is not None:
        try:
            return max(1, int(stated))
        except ValueError:
            raise RuntimeError(
                f"AMS_REPLAY_THREADS={stated!r} is not a width: it takes a bare decimal count of threads to replay the combinations on, and leaving it unset is what asks for the default."
            ) from None
    return usable_cores()


# The least a kernel call is waited for before it is killed. A limit is there to stop a kernel that has hung, not to bound a slow one, and a call it kills records nothing. So `replay-strings`, whose time grows with the alphabet, derives its limit from it at the call (`replay_timeout`).
TIMEOUT = 1800
# The factor between the duration `replay_timeout` scales from a measurement and the limit it returns. It covers what the scaling leaves out: a slower machine, a call that shares its cores with another pool, and the growth in what a text costs as the tables grow, which the full-alphabet projection puts at up to 1.3 times. A limit set too low kills a healthy call and loses its whole work, while one set too high only delays the error a hung kernel gets, so the margin errs high.
KERNEL_TIMEOUT_MARGIN = 3
# What one text costs the replay over the 37 symbols of a 44-rune alphabet: the slowest of five walks over every text at maximum length 5, one configuration each, run at once in one `replay-strings` process at a memo ceiling of 7,340,032 windows on the 18-core M5 Pro 48 GiB MacBook Pro, 71,270,177 texts in 542.3 s (#495).
REPLAY_TEXT_SECONDS = 542.3 / 71_270_177

# One scratch dump per live spec, keyed on identity. Each entry holds the spec itself so its id cannot be reused while the entry exists. A dump costs about ten milliseconds and a couple of hundred kilobytes, which every run over the spec would otherwise pay. The cap is small because the callers that matter hold one spec, and eviction deletes the dump's directory.
_SPEC_DUMPS: OrderedDict[int, tuple[ResolvedSpec, tempfile.TemporaryDirectory | None, Path]] = OrderedDict()
_SPEC_DUMPS_CAP = 4
_SPEC_DUMPS_LOCK = threading.Lock()


def replay_timeout(*, symbols: int, max_length: int, configs: int, threads: int, last: bool) -> float:
    """How long one `replay-strings` call is waited for: `KERNEL_TIMEOUT_MARGIN` times what its walks take at `REPLAY_TEXT_SECONDS` a text, and at least `TIMEOUT`. A walk covers every text of length 1 to `max_length` over `symbols` symbols, or with `last` the texts ending in one of them; a family list only narrows that, so the limit counts every text. A call's workers each walk their configurations one after another, so it takes as many walks' time as the most configurations one worker walks: `configs` over the width, rounded up, where the width is the smallest of `threads`, `configs` and the usable cores, as the kernel caps it."""
    texts = sum(symbols ** (length - 1 if last else length) for length in range(1, max_length + 1))
    width = max(1, min(threads, configs, usable_cores()))
    rounds = -(-configs // width)
    return max(float(TIMEOUT), KERNEL_TIMEOUT_MARGIN * REPLAY_TEXT_SECONDS * texts * rounds)


class KernelRunError(ams_program.RunError):
    """The binary refused the invocation, exited nonzero, reported an error on a clean exit, or left a stream unwritten."""


def _spawn_kernel(
    arguments: list[str],
    *,
    stdin: int | None,
    env: Mapping[str, str] | None = None,
    pass_fds: Sequence[int] = (),
) -> subprocess.Popen:
    """Spawn the binary with the relink lock held shared for the spawn only, the moment a concurrent build could make the path disappear, so the caller waits without the lock and a long enumeration never blocks a build elsewhere. `stdin` is the child's standard input as `subprocess.Popen` takes it: `subprocess.PIPE` for a pipe the caller writes through `communicate`, a descriptor the child reads, or None for this process's own. With `env`, the child runs with that environment instead of this process's. `pass_fds` are the descriptors the child inherits at their own numbers (`_InheritedPipes`); `subprocess` closes every other descriptor in the child, so a child spawned beside another call's never holds that call's pipes. Raises `KernelRunError` for a missing binary."""
    try:
        return ams_program.spawn(arguments, stdin=stdin, env=env, pass_fds=pass_fds)
    except FileNotFoundError:
        raise KernelRunError(str(ams_program.missing(arguments[0]))) from None


def _no_answer(arguments: list[str], verb: str, timeout: float) -> KernelRunError:
    return KernelRunError(
        f"the kernel gave no answer within {timeout:.0f} seconds on {verb} ({' '.join(arguments)})"
    )


def _allocator_environment() -> dict[str, str] | None:
    """The environment a run whose tables grow through doublings is started with (`KERNEL_ALLOCATOR_ENVIRONMENT`): on macOS this process's environment and those variables, elsewhere None, which leaves the child this process's own."""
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


_STOP_SIGNALS = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)


@contextlib.contextmanager
def _stop_signals_interrupt() -> Iterator[None]:
    """Make SIGINT, SIGTERM and SIGHUP raise `KeyboardInterrupt` in the main thread for the length of the block, where each would otherwise end the process at once or raise it there anyway. A caller that waits on a program it started needs that (`build_exec`): a stop that reaches only this process, such as the SIGTERM the artifact cycle's driver sends a step's `uv run`, which passes it on, would otherwise end it with no cleanup and leave that program running. Only a signal at its default action or at Python's own SIGINT handler is taken over: one that is ignored stays ignored, as under `nohup`, and a handler a caller installed, such as `cycle_stop.stop_signals`', keeps doing what it does. Only the first of them raises and later ones are dropped until the block ends, because a stop sent to the process group arrives again as `uv run` forwards it and must not cut short the cleanup the first started. Only the main thread can install handlers, so on any other thread this installs none. The previous handlers are restored on exit."""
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


class ReplayDisagreement(KernelRunError):
    """`replay-strings` found a window its rules and its engine settle differently, or one the engine refuses. The message is the kernel's, naming the configuration, the window and the text it was reached in. A separate class lets the deep replay tell this finding from a kernel interface failure."""


def replay_strings(
    spec: ResolvedSpec,
    out_dir: Path,
    configs: Sequence[str],
    *,
    max_length: int,
    families: Sequence[str] | None,
    threads: int,
    memo_windows: int | None = None,
    last: str | None = None,
) -> dict[str, dict[str, int]]:
    """Replay the table's persisted rules under `out_dir` under each named combination of the settlement sets (`configs`, each `default` or set names joined by `+`) over every text up to `max_length`, in one `replay-strings` process that runs `threads` walks at once, and return `{config: {texts, windows, skipped}}` on a clean walk. Each walk takes its texts a last symbol at a time and releases its memos after each (`engine/kernel-blood/replay.blood`). With `families`, only the texts naming one of those runes are walked. With `last`, one symbol of the spec's alphabet (`labels.spec_alphabet`), only the texts ending in it are walked, as in the deep replay's units (`deep_replay.walk_units`): the walks over every symbol partition the texts between them, and `skipped` counts only the texts ending in it that `families` leaves out. It reaches the subcommand as `--last=` and the symbol's code point, and a string that is not one character raises `ValueError` before anything is spawned. Rules apply first-match with the settled left fed forward, and each window is checked against the kernel's own settlement. `windows` counts window settles: each distinct window once on a walk with no ceiling, and again each time it is met after a ceiling release. The spec is the memoized dump (`_spec_dump`).

    A walk under any combination but `default` takes only the texts in which each of its sets changes a letter, since any other text settles as it does under fewer sets, and `skipped` counts the rest.

    A disagreement or a refused window raises `ReplayDisagreement` with the kernel's message. Every other failure the CLI contract distinguishes raises `KernelRunError`, as does a clean exit whose output names a different set of configurations from the one requested. An empty `families` raises `ValueError` before anything is spawned, because the subcommand treats it as a usage error and a caller with nothing to walk has nothing to ask.

    The walk writes no file. The deep walk (`engine/tools/deep_replay.py`) passes `memo_windows`, which reaches the subcommand as `--memo-windows=`: the most windows a walk keeps memoized before it releases its memos and continues. A ceiling below one window raises `ValueError` before anything is spawned.

    On macOS the process runs with this process's environment and `KERNEL_ALLOCATOR_ENVIRONMENT` (`_allocator_environment`), so the tables the trace memo and the walk memo outgrow go back to the system as they are freed.
    """
    if families is not None and not families:
        raise ValueError("replay_strings takes a non-empty family list or None for every text")
    if last is not None and len(last) != 1:
        raise ValueError(f"replay_strings takes one symbol as the last, not {last!r}")
    if memo_windows is not None and memo_windows < 1:
        raise ValueError(f"replay_strings takes a memo ceiling of at least one window, not {memo_windows}")
    spec_path = _spec_dump(spec)
    ams_program.ensure_built()
    arguments = [
        *COMMAND,
        "replay-strings",
        str(spec_path),
        str(out_dir),
        f"--configs={','.join(configs)}",
        f"--max-length={max_length}",
        f"--threads={threads}",
    ]
    if families is not None:
        arguments.append(f"--families={','.join(families)}")
    if last is not None:
        arguments.append(f"--last=U+{ord(last):04X}")
    if memo_windows is not None:
        arguments.append(f"--memo-windows={memo_windows}")
    timeout = replay_timeout(
        symbols=len(labels.spec_alphabet(spec)),
        max_length=max_length,
        configs=len(configs),
        threads=threads,
        last=last is not None,
    )
    finished, _peaks = _run_kernel_reaped(
        arguments, "replay-strings", timeout=timeout, env=_allocator_environment()
    )
    return _replay_answer(finished, arguments, configs)


def _replay_answer(
    finished: subprocess.CompletedProcess,
    arguments: list[str],
    configs: Sequence[str],
) -> dict[str, dict[str, int]]:
    """Hold one `replay-strings` result to the CLI contract and return `{config: {texts, windows, skipped}}`. Exit 2 raises `KernelRunError` as a usage error, a disagreement or a refused window `ReplayDisagreement`, and any other failure, a clean exit that wrote to stderr, or one that answers for another set of configurations `KernelRunError`."""
    errors = finished.stderr.decode(errors="replace").strip()
    if finished.returncode == 2:
        raise KernelRunError(
            f"kernel does not support replay-strings yet, or rejected the invocation as a usage error: {errors} ({' '.join(arguments)})"
        )
    if finished.returncode != 0:
        if "replay disagreement" in errors or "the engine refused the window" in errors:
            raise ReplayDisagreement(errors)
        raise KernelRunError(f"the kernel exited {finished.returncode} on replay-strings: {errors}")
    if errors:
        raise KernelRunError(
            f"the kernel wrote to stderr on a clean replay-strings exit: {errors} ({' '.join(arguments)})"
        )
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
    return answered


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
        ams_program.require_same_code()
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
