"""Build and run `ams-build`, the binary that makes a build, which links the kernel's code and settles in process: the Blood package `engine/build-blood`, or the Rust crate `engine/build-rs` (`engine/tools/programs.py` says which). The opening comment of `engine/build-blood/main.blood` lists the subcommands, each with the file whose opening comment gives its request and its answer.

The binary is built and spawned under the discipline `kernel_exec.LOCK_PATH`'s comment describes for the kernel, with a lock of its own: `cargo_build` holds the lock exclusively through the compile and the new binary's first run, building through `blood_build.build` or `crate_build.build`, neither of which takes a source's modification time for its content, and `spawn` holds it shared for the spawn only, or, for a caller that must not wait out a build (the review app's live kern preview), refuses at once while a build holds it (`RelinkingError`), or when the binary is not the one its sources build (`StaleError`). `run` returns a clean run's stdout and raises on any other exit; `invoke` returns the exit status, stdout and stderr whatever they are. `run_command_line` is the command lines' path: `python -m engine.pipeline.explain` and `engine/tools/probe.py` are the binary's subcommands over the rune files' dump. `engine/pipeline/after_tables_exec.py` runs `after-tables`, and `engine/pipeline/glyph_chain_exec.py` `glyph-chain`, through `spawn`, and each decodes its answer.

The module lives under `engine/pipeline`, in the tables' stamp (`fingerprint.pipeline_code_paths`), because every build runs the binary's after-tables run through it.
"""

from __future__ import annotations

import fcntl
import os
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import IO

from engine.pipeline import kernel_exec
from engine.tools import blood_build, crate_build, programs
from engine.tools.peak_rss import ReapedPeaks, reap_peaks_bytes

REPO_ROOT = Path(__file__).resolve().parents[2]
MANIFEST = REPO_ROOT / "engine" / "build-rs" / "Cargo.toml"
# Whether this module builds and runs the Blood program, settled as it loads with the two paths below, so they, the sources and the build never disagree.
BLOOD = programs.blood()
PACKAGE = "ams-build"
BINARY = blood_build.binary(PACKAGE, MANIFEST.parent / "target" / "release" / PACKAGE)
LOCK_PATH = blood_build.relink_lock(PACKAGE, MANIFEST.parent / "target" / f".{PACKAGE}-relink.lock")
# How long a build, the first run after it, or a run is waited for before it is killed: a limit that stops a hung process, not one that bounds a slow one.
TIMEOUT = 1800
BUILD_TAIL_LINES = 20
# The crate, the repository's crates it links, each with its directory, and what the binary is built from, as paths under the repository root (`crate_build.build`).
LINKED = {"ams-kernel": "engine/kernel-rs", "ams-spec": "engine/spec-rs"}
SOURCE_FILES = (
    "engine/build-rs/Cargo.toml",
    "engine/build-rs/Cargo.lock",
    "engine/kernel-rs/Cargo.toml",
    "engine/spec-rs/Cargo.toml",
)
SOURCE_TREES = ("engine/build-rs/src", "engine/kernel-rs/src", "engine/spec-rs/src")

_BUILT = False


class CompileError(RuntimeError):
    """The compiler is absent or the binary did not build."""


class RunError(RuntimeError):
    """The binary is missing, gave no answer, or exited with an error."""


class RelinkingError(RunError):
    """A build of the binary holds the relink lock, and the caller asked not to wait for it."""


class StaleError(RunError):
    """The binary is not the one its sources build, and the caller builds nothing (`spawn` without `wait_for_relink`)."""


class _RelinkLock:
    def __init__(self, mode: int) -> None:
        self._mode = mode
        self._handle = None

    def __enter__(self):
        LOCK_PATH.parent.mkdir(parents=True, exist_ok=True)
        self._handle = LOCK_PATH.open("w")
        try:
            fcntl.flock(self._handle, self._mode)
        except BlockingIOError:
            self._handle.close()
            raise RelinkingError("a build of the build binary is relinking it") from None
        return self

    def __exit__(self, *_exc) -> None:
        assert self._handle is not None
        fcntl.flock(self._handle, fcntl.LOCK_UN)
        self._handle.close()


def _no_binary() -> RunError:
    return RunError(
        f"no build binary at {BINARY} — run `make build-build` first, or let the caller's cargo_build() build it"
    )


def _finish_first_exec_scan() -> None:
    """Run the new binary with no arguments, to which it answers with its usage and exit 2, and wait for it to exit, so the file's first-exec scan has ended before the caller releases the lock (`kernel_exec._finish_first_exec_scan`)."""
    try:
        finished = subprocess.run([str(BINARY)], capture_output=True, timeout=TIMEOUT)
    except FileNotFoundError:
        raise _no_binary() from None
    except subprocess.TimeoutExpired:
        raise RunError(f"the build binary gave no answer within {TIMEOUT} seconds on its first run") from None
    if finished.returncode != 2:
        errors = finished.stderr.decode(errors="replace").strip()
        raise RunError(f"the build binary exited {finished.returncode} on its first run: {errors}")


def _source_paths() -> list[Path]:
    if BLOOD:
        return blood_build.source_paths(REPO_ROOT, PACKAGE)
    return crate_build.source_paths(REPO_ROOT, SOURCE_FILES, SOURCE_TREES)


def sources_digest() -> str:
    """The digest of what the binary is built from: the manifest, lock and sources of the crate, and the manifests and sources of the kernel and spec crates it links."""
    if BLOOD:
        return blood_build.sources_digest(REPO_ROOT, PACKAGE)
    return crate_build.digest(REPO_ROOT, _source_paths())


def binary_stale() -> bool:
    """Whether the binary is missing, or is not the one its sources build, as the record a build left beside it says (`crate_build.current`)."""
    return not crate_build.current(BINARY, crate_build.record_path(BINARY), sources_digest())


def code_digest() -> str:
    """`sources_digest` without the sources' whole-line comments, which the build keys leave out."""
    if BLOOD:
        return blood_build.code_digest(REPO_ROOT, PACKAGE)
    return crate_build.digest(REPO_ROOT, _source_paths(), code=True)


def runs_other_code() -> bool:
    """Whether the binary is missing, or was built from sources that differ from the ones on disk in more than comments (`crate_build.same_code`): what a caller that builds nothing refuses. An edit to comments alone moves no build key, so a pass over it builds no binary."""
    # Sources that have not moved at all hold no other code, and hashing their files whole takes a fraction of the time that leaving their comments out does; the review app's kern preview asks this before every run.
    return binary_stale() and not crate_build.same_code(
        BINARY, crate_build.record_path(BINARY), code_digest()
    )


def cargo_build(*, capture: bool = True) -> None:
    """Build the binary in release mode, from the package (`blood_build.build`) or from the crate (`crate_build.build`), holding the relink lock exclusively through the build and the new binary's first run. With `capture` false, the compiler writes to this process's stdout and stderr as it runs, and a failure's exception quotes none of it. With `capture`, its output is held, so a line on stderr says when the binary is out of date (`binary_stale`) and the build may take a while."""
    try:
        with _RelinkLock(fcntl.LOCK_EX):
            if capture and binary_stale():
                home = "engine/build-blood" if BLOOD else MANIFEST.parent.relative_to(REPO_ROOT)
                sys.stderr.write(f"ams-build: compiling {home} in release mode\n")
                sys.stderr.flush()
            finished = blood_build.builder(BLOOD)(
                manifest=MANIFEST,
                binary=BINARY,
                record=crate_build.record_path(BINARY),
                package=PACKAGE,
                linked={name: REPO_ROOT / directory for name, directory in LINKED.items()},
                sources=sources_digest,
                paths=_source_paths,
                first_run=_finish_first_exec_scan,
                capture=capture,
                timeout=TIMEOUT,
                code=code_digest,
            )
    except (
        blood_build.BloodError,
        crate_build.SourcesMovedError,
        crate_build.NoBinaryError,
        PermissionError,
    ) as error:
        raise CompileError(f"the build binary did not build: {error}") from None
    except FileNotFoundError:
        raise CompileError(
            "no cargo on PATH — install the Rust toolchain (https://rustup.rs) to build the build binary"
        ) from None
    except subprocess.TimeoutExpired as error:
        raise CompileError(
            f"{programs.compiler(BLOOD)} gave no answer within {TIMEOUT} seconds on {' '.join(error.cmd)}"
        ) from None
    if finished.returncode != 0:
        if not capture:
            raise CompileError(
                f"the build binary did not build ({programs.compiler(BLOOD)} exited {finished.returncode})"
            )
        errors = finished.stderr.decode(errors="replace").strip().split("\n")
        tail = "\n".join(errors[-BUILD_TAIL_LINES:])
        raise CompileError(
            f"the build binary did not build ({programs.compiler(BLOOD)} exited {finished.returncode}):\n{tail}"
        )


def ensure_built() -> None:
    """Run `cargo_build` once per process and do nothing on later calls."""
    global _BUILT
    if _BUILT:
        return
    cargo_build()
    _BUILT = True


def spawn(
    arguments: Sequence[str],
    *,
    stdin: int | None,
    pass_fds: Sequence[int] = (),
    wait_for_relink: bool = True,
    env: Mapping[str, str] | None = None,
) -> subprocess.Popen:
    """Spawn the binary with `arguments`, holding the relink lock shared for the spawn only, so a caller waits on the process without the lock. The binary inherits the descriptors `pass_fds` names at their own numbers, and runs in the environment `env`, or in this process's own when it is None. Raises `RunError` for a missing binary, and, without `wait_for_relink`, which is for a caller that builds nothing, `RelinkingError` at once while a build holds the lock and `StaleError` for a binary that is not the one its sources build, comments aside (`runs_other_code`)."""
    try:
        with _RelinkLock(fcntl.LOCK_SH if wait_for_relink else fcntl.LOCK_SH | fcntl.LOCK_NB):
            if not wait_for_relink and BINARY.is_file() and runs_other_code():
                raise StaleError(
                    f"the build binary at {BINARY} is not the one its sources build; run `make build-build` or a build"
                )
            return subprocess.Popen(
                [str(BINARY), *arguments],
                stdin=stdin,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                pass_fds=tuple(pass_fds),
                env=env,
            )
    except FileNotFoundError:
        raise _no_binary() from None


def exited_by(process: subprocess.Popen, deadline: float) -> bool:
    """Whether `process` has exited by `deadline` (a `time.monotonic` value), waited for without reaping it, so `peak_rss.reap_peaks_bytes` can still read its peaks: the bound a caller that reads the binary's pipes on threads and reaps it for its peaks puts on the exit as well as on the reads, so a binary that closes its pipes and keeps running, or answers and lingers, holds it no longer than one that keeps them open. Without `os.waitid` it is reaped here, and its peaks are not read."""
    if not hasattr(os, "waitid"):
        try:
            process.wait(max(0.0, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            return False
        return True
    while True:
        try:
            if os.waitid(os.P_PID, process.pid, os.WEXITED | os.WNOWAIT | os.WNOHANG) is not None:
                return True
        except ChildProcessError:
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.01)


def invoke(
    arguments: Sequence[str], *, timeout: float = TIMEOUT, wait_for_relink: bool = True
) -> subprocess.CompletedProcess[bytes]:
    """Run the binary to completion with no standard input and return its exit status, stdout and stderr, whatever the status. Raises `RunError` for a missing binary or a call that has not answered within `timeout`, after killing it, and what `spawn` raises without `wait_for_relink`."""
    process = spawn(arguments, stdin=subprocess.DEVNULL, wait_for_relink=wait_for_relink)
    try:
        stdout, stderr = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        process.kill()
        process.communicate()
        raise RunError(
            f"the build binary gave no answer within {timeout:.0f} seconds on {' '.join(arguments)}"
        ) from None
    return subprocess.CompletedProcess([str(BINARY), *arguments], process.returncode, stdout, stderr)


def run(arguments: Sequence[str], *, timeout: float = TIMEOUT) -> bytes:
    """Run the binary to completion and return its stdout. Raises `RunError` as `invoke` does, and for a nonzero exit, with the binary's stderr in the message."""
    finished = invoke(arguments, timeout=timeout)
    if finished.returncode != 0:
        errors = finished.stderr.decode(errors="replace").strip()
        raise RunError(f"the build binary exited {finished.returncode} on {arguments[0]}: {errors}")
    return finished.stdout


# The start of the line a failed run ends its stderr with.
ERROR_PREFIX = "ams-build: "
# How long `follow` waits for its readers of a process that has ended, whose pipes close with it unless something else holds them open.
DRAIN_SECONDS = 10.0


@dataclass(frozen=True)
class Followed:
    """A run `follow` waited out: its exit status, its stdout, the message it ended its stderr with, less the binary's name, or nothing, and the reaped process's peaks."""

    status: int
    stdout: bytes
    message: str
    peaks: ReapedPeaks


def follow(
    arguments: Sequence[str],
    *,
    say: Callable[[str], None],
    timeout: float,
    grace: float,
    env: Mapping[str, str] | None = None,
    pass_fds: Sequence[int] = (),
    error: type[RunError] = RunError,
) -> Followed:
    """Run the binary to its end, handing `say` each line it writes on stderr as it comes, on a thread of this call's own, up to the line that starts its error message (`ERROR_PREFIX`), and return how it ended, whatever the status. It is how the subcommands that start kernels and replace a build's files are run (`build-tables` and `run`), and the one that makes the fonts alone (`after-tables`), so a run that has to be stopped is stopped with a SIGTERM, on which the binary kills its kernels, takes back what no longer describes the build and exits (`engine/build-blood/run_watch.blood`, **The rule for a stop.**), and is killed only when it is still there `grace` seconds later. The binary inherits the descriptors `pass_fds` names.

    It is stopped when it has not ended within `timeout` seconds, which raises `error`, as does a run that has ended while something it started holds its pipes open `DRAIN_SECONDS` later; when `say` raises, whose exception is raised here; and when this process is told to stop, by a SIGINT, a SIGTERM or a SIGHUP, each of which raises `KeyboardInterrupt` in the main thread for the length of the call (`kernel_exec._stop_signals_interrupt`), so a stop that reaches this process alone leaves no build running, one that arrives while a run is being stopped for another reason among them.
    """
    failures: list[BaseException] = []
    held: list[str] = []
    saying = threading.Event()
    answered: list[bytes] = []

    def read_stdout(stream: IO[bytes]) -> None:
        answered.append(stream.read())

    def read_stderr(stream: IO[bytes]) -> None:
        for raw in stream:
            line = raw.decode(errors="replace").rstrip("\n")
            if held or line.startswith(ERROR_PREFIX):
                held.append(line)
                continue
            if failures:
                continue
            saying.set()
            try:
                say(line)
            except BaseException as raised:
                failures.append(raised)
            saying.clear()

    readers: dict[IO[bytes], threading.Thread] = {}
    process: subprocess.Popen | None = None
    with kernel_exec._stop_signals_interrupt():
        try:
            process = spawn(arguments, stdin=subprocess.DEVNULL, pass_fds=pass_fds, env=env)
            deadline = time.monotonic() + timeout
            assert process.stdout is not None and process.stderr is not None
            for read, stream in ((read_stdout, process.stdout), (read_stderr, process.stderr)):
                readers[stream] = threading.Thread(target=read, args=(stream,), daemon=True)
                readers[stream].start()
            drained: float | None = None
            for reader in readers.values():
                # A step at a time, so a caller whose `say` has failed is not held by a process that does not stop, nor by one that has ended and whose pipes something it started holds open.
                while (
                    reader.is_alive()
                    and not failures
                    and time.monotonic() < min(deadline, drained or deadline)
                ):
                    reader.join(min(0.25, max(0.0, deadline - time.monotonic())))
                    if saying.is_set():
                        # What a line waits for is this process's own reader, as a terminal its user has paused.
                        drained = None
                    elif drained is None and exited_by(process, 0.0):
                        drained = time.monotonic() + DRAIN_SECONDS
            if failures:
                raise failures[0]
            if drained is not None and drained <= time.monotonic() < deadline:
                raise error(
                    f"the build binary ended on {arguments[0]}, and something it started still holds its output open"
                )
            exited = exited_by(process, deadline)
            if not exited or any(reader.is_alive() for reader in readers.values()):
                raise error(f"the build binary gave no answer within {timeout:.0f} seconds on {arguments[0]}")
            peaks = reap_peaks_bytes(process)
            if process.returncode is None:
                process.wait()
        except BaseException:
            if process is not None:
                try:
                    process.terminate()
                    exited_by(process, time.monotonic() + grace)
                finally:
                    # Reached by a stop that lands in the wait above too. A process that has exited is not touched.
                    process.kill()
                    process.wait()
            raise
        finally:
            if process is not None:
                drained = time.monotonic() + DRAIN_SECONDS
                for stream in (process.stdout, process.stderr):
                    assert stream is not None
                    reader = readers.get(stream)
                    if reader is not None and reader.ident is not None:
                        reader.join(max(0.0, drained - time.monotonic()))
                    # A close waits for a read another thread has under way, so a stream something else holds open is left to its reader.
                    if reader is None or not reader.is_alive():
                        stream.close()
    assert process is not None and process.returncode is not None
    return Followed(
        process.returncode, answered[0], "\n".join(held).strip().removeprefix(ERROR_PREFIX), peaks
    )


HELP_FLAGS = frozenset(("-h", "--help"))


def run_command_line(
    subcommand: str,
    arguments: Sequence[str] | None,
    spec_dump: Callable[[], bytes],
    usage: str,
    help_text: str,
) -> int:
    """A command line over `ams-build <subcommand>`: run it on the spec dump `spec_dump` returns (`kernel_io.spec_bytes`'s bytes, which `spec_load.default_dump` takes from the spec loader) and return the exit status the command line exits with. `arguments` default to this process's command line.

    - With `-h` or `--help` among the arguments, `usage` and `help_text` go to stdout, and nothing is loaded or run; the status is 0.
    - Otherwise the binary runs as `ams-build <subcommand> <dump> <mode flags> <arguments>`. The dump is written to a file in a scratch directory removed when the run ends, and the mode flags are the ones this process's `AMS_SIMULATED_PROSPECT` and `AMS_FOLLOWER_PREFER_SLOTS` ask for (`kernel_exec.settlement_flags`).
    - A usage mistake, the binary's exit 2, writes the line the binary names it with, if it gave one, and then `usage`, in place of the binary's usage, which names a binary and a `<spec>` the person did not type.
    - A binary killed by a signal writes `ams-build: killed by signal <N>` and no stdout; the status is 128 plus the signal's number, as a shell gives it.
    - Any other run writes the binary's stdout and stderr as they are and exits as it exited.
    """
    given = list(sys.argv[1:] if arguments is None else arguments)
    if HELP_FLAGS & set(given):
        sys.stdout.write(f"{usage}\n{help_text}")
        sys.stdout.flush()
        return 0
    dump_bytes = spec_dump()
    ensure_built()
    with tempfile.TemporaryDirectory() as scratch:
        dump = Path(scratch) / "spec.json"
        dump.write_bytes(dump_bytes)
        finished = invoke([subcommand, str(dump), *kernel_exec.settlement_flags(), *given])
    if finished.returncode < 0:
        signal = -finished.returncode
        sys.stderr.write(f"ams-build: killed by signal {signal}\n")
        sys.stderr.flush()
        return 128 + signal
    if finished.returncode == 2:
        first = finished.stderr.decode().split("\n", 1)[0]
        reason = f"{first}\n" if first.startswith("ams-build: ") else ""
        sys.stderr.write(f"{reason}{usage}\n")
        sys.stderr.flush()
        return 2
    sys.stdout.write(finished.stdout.decode())
    sys.stdout.flush()
    sys.stderr.write(finished.stderr.decode())
    sys.stderr.flush()
    return finished.returncode


def main() -> None:
    """`make build-build`: build the binary with the compiler's own output on the terminal, and report a failed build in one line instead of a traceback."""
    try:
        cargo_build(capture=False)
    except (CompileError, RunError) as error:
        raise SystemExit(str(error)) from None


if __name__ == "__main__":
    main()
