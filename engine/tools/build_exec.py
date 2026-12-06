"""Build and run `ams-build` (`engine/build-rs`), the Rust binary of the build crate, which links the kernel crate by path and settles in process. Its `main.rs` lists the subcommands and what each reads and writes.

The binary is built and spawned under the discipline `kernel_exec.LOCK_PATH`'s comment describes for the kernel, with a lock of its own: `cargo_build` holds the lock exclusively through `cargo build` and the new binary's first run, and `spawn` holds it shared for the spawn only. `run` returns a clean run's stdout and raises on any other exit; `invoke` returns the exit status, stdout and stderr whatever they are, for a caller that holds them against another implementation's.

The module lives under `engine/tools` because the build does not run the binary: a module under `engine/pipeline` is in the tables' stamp (`fingerprint.pipeline_code_paths`).
"""

from __future__ import annotations

import fcntl
import subprocess
from collections.abc import Sequence
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
MANIFEST = REPO_ROOT / "engine" / "build-rs" / "Cargo.toml"
BINARY = MANIFEST.parent / "target" / "release" / "ams-build"
LOCK_PATH = MANIFEST.parent / "target" / ".ams-build-relink.lock"
# How long a build, the first run after it, or a run is waited for before it is killed: a limit that stops a hung process, not one that bounds a slow one.
TIMEOUT = 1800
BUILD_TAIL_LINES = 20

_BUILT = False


class CompileError(RuntimeError):
    """`cargo` is absent or the crate did not build."""


class RunError(RuntimeError):
    """The binary is missing, gave no answer, or exited with an error."""


class _RelinkLock:
    def __init__(self, mode: int) -> None:
        self._mode = mode
        self._handle = None

    def __enter__(self):
        LOCK_PATH.parent.mkdir(parents=True, exist_ok=True)
        self._handle = LOCK_PATH.open("w")
        fcntl.flock(self._handle, self._mode)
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


def cargo_build(*, capture: bool = True) -> None:
    """Build the binary in release mode, holding the relink lock exclusively through the build and the new binary's first run. With `capture` false, cargo writes to this process's stdout and stderr as it runs, and a failure's exception quotes none of it."""
    arguments = ["cargo", "build", "--release", "--manifest-path", str(MANIFEST)]
    try:
        with _RelinkLock(fcntl.LOCK_EX):
            finished = subprocess.run(arguments, capture_output=capture, timeout=TIMEOUT)
            if finished.returncode == 0:
                _finish_first_exec_scan()
    except FileNotFoundError:
        raise CompileError(
            "no cargo on PATH — install the Rust toolchain (https://rustup.rs) to build the build binary"
        ) from None
    except subprocess.TimeoutExpired:
        raise CompileError(
            f"cargo gave no answer within {TIMEOUT} seconds on {' '.join(arguments)}"
        ) from None
    if finished.returncode != 0:
        if not capture:
            raise CompileError(f"the build binary did not build (cargo exited {finished.returncode})")
        errors = finished.stderr.decode(errors="replace").strip().split("\n")
        tail = "\n".join(errors[-BUILD_TAIL_LINES:])
        raise CompileError(f"the build binary did not build (cargo exited {finished.returncode}):\n{tail}")


def ensure_built() -> None:
    """Run `cargo_build` once per process and do nothing on later calls."""
    global _BUILT
    if _BUILT:
        return
    cargo_build()
    _BUILT = True


def spawn(arguments: Sequence[str], *, stdin: int | None) -> subprocess.Popen:
    """Spawn the binary with `arguments`, holding the relink lock shared for the spawn only, so a caller waits on the process without the lock. Raises `RunError` for a missing binary."""
    try:
        with _RelinkLock(fcntl.LOCK_SH):
            return subprocess.Popen(
                [str(BINARY), *arguments], stdin=stdin, stdout=subprocess.PIPE, stderr=subprocess.PIPE
            )
    except FileNotFoundError:
        raise _no_binary() from None


def invoke(arguments: Sequence[str], *, timeout: float = TIMEOUT) -> subprocess.CompletedProcess[bytes]:
    """Run the binary to completion with no standard input and return its exit status, stdout and stderr, whatever the status. Raises `RunError` for a missing binary or a call that has not answered within `timeout`, after killing it."""
    process = spawn(arguments, stdin=subprocess.DEVNULL)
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


def main() -> None:
    """`make build-build`: build the binary with cargo's own output on the terminal, and report a failed build in one line instead of a traceback."""
    try:
        cargo_build(capture=False)
    except (CompileError, RunError) as error:
        raise SystemExit(str(error)) from None


if __name__ == "__main__":
    main()
