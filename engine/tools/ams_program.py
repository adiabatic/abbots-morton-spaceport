"""Build and start `ams`, the one program every tool here runs, from the Blood packages under engine/ (`blood_build`), and say whether the binary on disk is the one its sources build. `engine/ams-blood/main.blood` gives its commands: `ams kernel`, `ams spec` and `ams sweep` each run a command of one package, and any other `ams <command>` is the font builder's.

A module for each group of commands starts them with its own arguments, limits and errors: `engine/pipeline/spec_exec.py`, `engine/pipeline/kernel_exec.py`, `engine/pipeline/build_exec.py` and `engine/tools/sweep_binary.py`. Each takes the binary, the lock and the build from here, and puts its group's word first on the command line (`blood_build.GROUPS`).

The build is a release build through `blood_build.build`, which takes no source's modification time for its content; nothing in the repository runs any other. A machine without the compiler gets a `BuildError` that says how to install it. `ensure_built` builds once a process, and every thread and caller in the process shares that build.

The module imports only the standard library and leaves of `engine/tools`, so the root conftest can import the modules that use it.
"""

from __future__ import annotations

import contextlib
import fcntl
import hashlib
import subprocess
import threading
import time
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any

from engine.tools import blood_build, build_record

REPO_ROOT = blood_build.REPO_ROOT
BINARY = blood_build.binary()
# A build replaces the binary whenever it compiles. So a build in one process can make another process's exec miss the file for an instant, and can end the first-exec scan of the file it removes: syspolicyd holds a new file's first run until its scan ends, and a scan that finds the path gone ends in a Gatekeeper termination of every process waiting on it, each an exit of -9 with empty stderr. This lock orders them: a build holds it exclusively for the whole compile and the new binary's first run (`_finish_first_exec_scan`), so no scan is in flight when the next build starts, and a start holds it shared for the spawn only, never for the run. `build_binary` is how every build in the repository goes, `make ams` among them; a bare `blood build` takes no lock and undoes this.
LOCK_PATH = blood_build.relink_lock()
# How long a build, or the first run after it, is waited for before it is killed: a limit that stops a hung process, not one that bounds a slow one.
TIMEOUT = 1800
# How many lines of a failed build's stderr the exception includes: the compiler reports the error in its last few lines.
BUILD_TAIL_LINES = 20

_BUILT = False
_BUILT_LOCK = threading.Lock()


def command(group: str) -> tuple[str, ...]:
    """What starts a command of `group`, a name of `blood_build.GROUPS`: the binary, and the word that names the group where it has one."""
    return (str(BINARY),) if group == "build" else (str(BINARY), group)


class BuildError(RuntimeError):
    """The compiler is absent or the program did not build. Distinct from a run failure, which is a binary that exists and answered badly."""


class RunError(RuntimeError):
    """The program is missing, gave no answer, or did not run as asked. Each group's own run error is a subclass."""


class MissingError(RunError):
    """There is no binary to start."""


class StaleError(RunError):
    """The binary is missing, or is not the one its sources build (`require_current`, `require_same_code`)."""


class BusyError(RunError):
    """A build held the relink lock longer than the caller waits."""


class RelinkLock:
    """The relink lock, held in `mode` (`LOCK_PATH`'s comment). `timeout`, when given, is the longest the caller waits for it, after which `BusyError` is raised."""

    def __init__(self, mode: int, timeout: float | None = None) -> None:
        self._mode = mode
        self._timeout = timeout
        self._handle = None

    def __enter__(self) -> RelinkLock:
        LOCK_PATH.parent.mkdir(parents=True, exist_ok=True)
        self._handle = LOCK_PATH.open("w")
        if self._timeout is None:
            fcntl.flock(self._handle, self._mode)
            return self
        deadline = time.monotonic() + self._timeout
        while True:
            try:
                fcntl.flock(self._handle, self._mode | fcntl.LOCK_NB)
                return self
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    self._handle.close()
                    raise BusyError(
                        f"the program is being built (a build holds {LOCK_PATH}); ask again once it ends"
                    ) from None
                time.sleep(0.05)

    def __exit__(self, *_exc: object) -> None:
        assert self._handle is not None
        fcntl.flock(self._handle, fcntl.LOCK_UN)
        self._handle.close()


def sources_digest(root: Path = REPO_ROOT) -> str:
    """The digest of what the binary is built from under `root` (`blood_build.sources_digest`)."""
    return blood_build.sources_digest(root)


def code_digest() -> str:
    """`sources_digest` without the sources' whole-line comments, which the build keys leave out."""
    return blood_build.code_digest(REPO_ROOT)


def _watched_paths() -> list[Path]:
    """The files a build watches for an edit while it compiles: the sources and `uv.lock`, which pins the HarfBuzz source."""
    return [*blood_build.source_paths(REPO_ROOT), REPO_ROOT / "uv.lock"]


def record_path() -> Path:
    """The file beside the binary that a build writes its record into (`build_record`)."""
    return build_record.record_path(BINARY)


def is_current() -> bool:
    """Whether the binary on disk is the one its sources build, comments included."""
    return build_record.current(BINARY, record_path(), sources_digest())


def runs_other_code() -> bool:
    """Whether the binary is missing, or was built from sources that differ from the ones on disk in more than comments (`build_record.same_code`): what a caller that builds nothing refuses. An edit to comments alone moves no build key, so a pass over it builds nothing."""
    return not (is_current() or build_record.same_code(BINARY, record_path(), code_digest()))


def missing(binary: Path | str = BINARY) -> MissingError:
    return MissingError(
        f"no program at {binary} — run `make ams` first, or let the caller's ensure_built() build it"
    )


def require_current() -> None:
    """Return when the binary is the one its sources build, and raise `StaleError`, naming `make ams`, when it is missing or its record names other sources or another binary. Runs no compiler, for a caller that must build nothing."""
    if not BINARY.is_file():
        raise StaleError(f"no program at {BINARY}; run `make ams`")
    if not is_current():
        raise StaleError(f"the program at {BINARY} is not the one its sources build; run `make ams`")


def require_same_code() -> None:
    """Return when the binary runs the code on disk (`runs_other_code`), and raise `StaleError` when there is none or it runs other code, read with the relink lock held shared. Runs no compiler."""
    with RelinkLock(fcntl.LOCK_SH):
        if not BINARY.is_file():
            found = f"no program at {BINARY}"
        elif runs_other_code():
            found = f"the program at {BINARY} is not the one its sources build"
        else:
            return
    raise StaleError(
        f"{found}; this caller runs the binary a build left and never builds one, so run `make ams` or a build"
    )


def _finish_first_exec_scan() -> None:
    """Run the new binary with no arguments, to which it answers with its usage and exit 2, and wait for it to exit. The process cannot exit before the file's first-exec scan ends, so the caller, which holds the relink lock exclusively, keeps every other build from replacing the file during the scan (`LOCK_PATH`). Raises `RunError` for a missing binary, a run that has not answered within `TIMEOUT`, or any other exit."""
    try:
        finished = subprocess.run([str(BINARY)], capture_output=True, timeout=TIMEOUT)
    except FileNotFoundError:
        raise missing() from None
    except subprocess.TimeoutExpired:
        raise RunError(f"the program gave no answer within {TIMEOUT} seconds on its first run") from None
    if finished.returncode != 2:
        errors = finished.stderr.decode(errors="replace").strip()
        raise RunError(f"the program exited {finished.returncode} on its first run: {errors}")


def build_binary(*, capture: bool = True) -> None:
    """Build the program in release mode, through `blood_build.build`, holding the relink lock exclusively through the build and the new binary's first run. A build that finds the binary current starts no compiler. With `capture` false, the compiler writes to this process's stdout and stderr as it runs. With `capture`, its output is held, so a line on stderr says when the program is out of date and the build may take a while."""
    try:
        with RelinkLock(fcntl.LOCK_EX):
            finished = blood_build.build(
                binary=BINARY,
                record=record_path(),
                sources=sources_digest,
                paths=_watched_paths,
                first_run=_finish_first_exec_scan,
                capture=capture,
                timeout=TIMEOUT,
                code=code_digest,
            )
    except (
        blood_build.BloodError,
        build_record.SourcesMovedError,
        build_record.NoBinaryError,
        FileNotFoundError,
        PermissionError,
    ) as error:
        raise BuildError(f"the program did not build: {error}") from None
    except subprocess.TimeoutExpired as error:
        raise BuildError(f"blood gave no answer within {TIMEOUT} seconds on {' '.join(error.cmd)}") from None
    if finished.returncode != 0:
        if not capture:
            raise BuildError(f"the program did not build (blood exited {finished.returncode})")
        errors = finished.stderr.decode(errors="replace").strip().split("\n")
        tail = "\n".join(errors[-BUILD_TAIL_LINES:])
        raise BuildError(f"the program did not build (blood exited {finished.returncode}):\n{tail}")


def ensure_built() -> None:
    """Run `build_binary` once per process and do nothing on later calls. A build that finds the binary current still costs a fraction of a second, which a suite or a stage that starts the program hundreds of times would pay each time for a binary that cannot have changed. A thread that calls it while another builds waits for that build. A caller that wants the sources looked at again calls `build_binary`."""
    global _BUILT
    if _BUILT:
        return
    with _BUILT_LOCK:
        if not _BUILT:
            build_binary()
            _BUILT = True


def ensure_current() -> None:
    """Build the program unless it is the one its sources build now, however early this process last looked (`ensure_built` looks once, and loading the runes calls it). A caller that records what the program makes under a key over its sources calls this once it has taken the key: an edit saved before the key is then in the program, and one saved after it moves the key by the time the record is settled."""
    global _BUILT
    build_binary()
    _BUILT = True


def adopt_parent_build() -> None:
    """Make `ensure_built` do nothing in this process: for a process whose parent ran `ensure_built` before starting it, an xdist worker of the font suite (the root conftest's `pytest_configure`), so the workers do not each look at the sources under the relink lock, and for a caller that has found the binary current (`require_current`) and must build nothing, the accept's dry run (`accept.run`). A rebuild by another process after that still waits on a spawn's shared lock, as it does after a process's own `ensure_built`."""
    global _BUILT
    _BUILT = True


def binary_sha256() -> str:
    """The sha256 of the binary's bytes, read with the relink lock held shared, so a build elsewhere cannot replace the file while it is read. A table build compares it with the program it starts its kernels from. Raises `MissingError` for a missing binary."""
    try:
        with RelinkLock(fcntl.LOCK_SH), BINARY.open("rb") as handle:
            return hashlib.file_digest(handle, "sha256").hexdigest()
    except FileNotFoundError:
        raise missing() from None


def compiler_sha256() -> str:
    """The digest of the C compiler that Blood linked the binary with, from its record (`build_record.compiler`), read with the relink lock held shared, since a build deletes the record before it compiles and writes it once the new binary has run. No lock pins that compiler, so what it makes can change while no source moves; a key over what the program writes names it beside the sources. Raises `StaleError` where no record names one."""
    with RelinkLock(fcntl.LOCK_SH):
        found = build_record.compiler(BINARY, record_path())
    if found is None:
        raise StaleError(
            f"no build recorded the C compiler of the program at {BINARY}; delete it and run `make ams`"
        )
    return found


@contextlib.contextmanager
def spawn_held(lock_timeout: float | None = None) -> Iterator[None]:
    """Hold the relink lock shared for a spawn of the program: the caller starts the process inside, and the lock goes once it is started, so a build waits only for the fork and the exec and the process never holds it. `lock_timeout`, when given, is the longest the caller waits while a build holds it, after which `BusyError` is raised."""
    with RelinkLock(fcntl.LOCK_SH, lock_timeout):
        yield


def spawn(
    command: Sequence[str],
    *,
    stdin: int | None,
    stderr: int = subprocess.PIPE,
    env: Mapping[str, str] | None = None,
    pass_fds: Sequence[int] = (),
    lock_timeout: float | None = None,
    same_code: bool = False,
) -> subprocess.Popen[Any]:
    """Start `command`, the program and its arguments, with its stdout on a pipe, holding the relink lock shared for the spawn only (`spawn_held`), so a caller waits on the process without the lock and a long run never blocks a build elsewhere. `stdin` is the child's standard input as `subprocess.Popen` takes it. With `env`, the child runs with that environment instead of this process's. `pass_fds` are the descriptors the child inherits at their own numbers; `subprocess` closes every other one. With `same_code`, for a caller that builds nothing, a binary that runs other code than the code on disk (`runs_other_code`) is refused with `StaleError`. Raises `FileNotFoundError` for a missing binary, which each group's module turns into its own error."""
    with spawn_held(lock_timeout):
        if same_code and BINARY.is_file() and runs_other_code():
            raise StaleError(f"the program at {BINARY} is not the one its sources build; run `make ams`")
        return subprocess.Popen(
            list(command),
            stdin=stdin,
            stdout=subprocess.PIPE,
            stderr=stderr,
            env=env,
            pass_fds=tuple(pass_fds),
        )


def main() -> None:
    """`make ams`: build the program with the compiler's own output on the terminal, and report a failed build in one line instead of a traceback."""
    try:
        build_binary(capture=False)
    except (BuildError, RunError) as error:
        raise SystemExit(str(error)) from None


if __name__ == "__main__":
    main()
