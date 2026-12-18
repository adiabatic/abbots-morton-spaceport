"""Build and spawn `ams-sweep` (`engine/sweep-rs`), the Rust binary of the font-versus-settlement sweeps, of the review corpus build, of the accepted snapshot and the accept's sweep, and of the `data-expect` pin checker. Its `main.rs` lists the subcommands and what each reads and writes. This module is the build-and-spawn half every caller of the binary shares; the callers hold their subcommands' requests and answers: `engine/tools/sweep_exec.py` the sweeps' and `shape`'s, `engine/review/review_corpus.py` the review corpus build's, `engine/review/snapshot_exec.py` the snapshot's take, load and install and the accept's sweep, and `engine/tools/pins_exec.py` the pin checker's `check-pins`, `check-texts` and `parse-glyph-names`.

The binary is built and spawned under the discipline `kernel_exec.LOCK_PATH`'s comment describes for the kernel, with a lock of its own: `cargo_build` holds the lock exclusively through `cargo build` and the new binary's first run, and `spawn` holds it shared for the spawn only, or, for a caller that must not wait on a build (the review server's readiness check), gives up after `lock_timeout` seconds with `SweepBusyError`. A caller that starts the binary with a `subprocess.Popen` of its own, as the artifact cycle starts the land (`artifact_cycle._do_land`), holds the lock shared for that spawn through `spawn_held`. A build stamps the binary with the digest of what it was built from (`sources_digest`, `stamp_path`), so a caller that must build nothing (a dry run, the review server) asks `require_current` whether the binary on disk is the one its sources build, and refuses with `SweepStaleError`, naming `make sweep-build`, when it is not. `cargo_build` fetches the HarfBuzz source first (`harfbuzz_source.ensure_source`), which reaches the network only when the tree that `uv.lock` pins is not already unpacked. `run` runs the binary to completion and returns its stdout; `run_reaped` also feeds it standard input from a thread, passes its progress lines on, and returns its peaks.

The module imports no pipeline or review code, only the standard library and the leaves `harfbuzz_source` and `peak_rss`, so the review corpus build and the root conftest can import it without importing the sweeps' pipeline code. It is in the corpus's `review_code` component (`fingerprint.review_code_paths`) and in gate:make-test's closure (`artifact_cycle.MAKE_TEST_ENGINE_FILES`) with the crate it builds.

Run as `uv run python -m engine.tools.sweep_binary` (`make sweep-build`) to build the binary with cargo's output on the terminal.
"""

from __future__ import annotations

import contextlib
import fcntl
import hashlib
import subprocess
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from pathlib import Path
from typing import IO

from engine.tools import harfbuzz_source
from engine.tools.peak_rss import ReapedPeaks, reap_peaks_bytes

REPO_ROOT = Path(__file__).resolve().parents[2]
MANIFEST = REPO_ROOT / "engine" / "sweep-rs" / "Cargo.toml"
BINARY = MANIFEST.parent / "target" / "release" / "ams-sweep"
LOCK_PATH = MANIFEST.parent / "target" / ".ams-sweep-relink.lock"
# How long a build, the first run after it, or a `run` call is waited for before it is killed: a limit that stops a hung process, not one that bounds a slow one.
TIMEOUT = 1800
BUILD_TAIL_LINES = 20
# What the binary is built from, as paths under the repository root, which `sources_digest` hashes beside the HarfBuzz pin `uv.lock` names: the crate's manifest, lock, build script and sources, the kernel crate's manifest and sources, which it links by path, and the glyph-name map its pin grammar embeds (`engine/sweep-rs/src/expect.rs`).
SOURCE_FILES = (
    "engine/sweep-rs/Cargo.toml",
    "engine/sweep-rs/Cargo.lock",
    "engine/sweep-rs/build.rs",
    "engine/kernel-rs/Cargo.toml",
    "postscript_glyph_names.yaml",
)
SOURCE_TREES = ("engine/sweep-rs/src", "engine/kernel-rs/src")
# How long a caller that must not wait on a build waits for the relink lock before it gives up (`spawn`'s `lock_timeout`).
BUSY_WAIT_SECONDS = 2.0
# What `sweep-font --progress` writes before its count of texts shaped so far.
PROGRESS_PREFIX = "[p] shaped "

_BUILT = False


class SweepBuildError(RuntimeError):
    """The sweep binary did not build."""


class SweepRunError(RuntimeError):
    """The sweep binary is missing, gave no answer, or exited with an error."""


class SweepStaleError(SweepRunError):
    """The sweep binary is missing, or no build here stamped it with its sources as they stand (`require_current`)."""


class SweepBusyError(SweepRunError):
    """A build held the sweep binary's relink lock longer than the caller waits (`spawn`'s `lock_timeout`)."""


class _RelinkLock:
    def __init__(self, mode: int, timeout: float | None = None) -> None:
        self._mode = mode
        self._timeout = timeout
        self._handle = None

    def __enter__(self):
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
                    raise SweepBusyError(
                        f"the sweep binary is being built (a build holds {LOCK_PATH}); ask again once it ends"
                    ) from None
                time.sleep(0.05)

    def __exit__(self, *_exc) -> None:
        assert self._handle is not None
        fcntl.flock(self._handle, fcntl.LOCK_UN)
        self._handle.close()


def sources_digest(root: Path | None = None) -> str:
    """The digest of what the binary is built from under `root`, the repository root by default: each path of `SOURCE_FILES` and each file under `SOURCE_TREES` with its content's sha256, a missing one as `-`, and the HarfBuzz pin `uv.lock` names (`harfbuzz_source.locked_pin`), whose version and hash the build script reads."""
    root = REPO_ROOT if root is None else root
    paths = [root / name for name in SOURCE_FILES] + sorted(
        path for tree in SOURCE_TREES for path in (root / tree).rglob("*") if path.is_file()
    )
    digest = hashlib.sha256()
    for path in paths:
        try:
            with path.open("rb") as handle:
                content = hashlib.file_digest(handle, "sha256").hexdigest()
        except OSError:
            content = "-"
        digest.update(f"{path.relative_to(root).as_posix()}\t{content}\n".encode())
    try:
        pin = harfbuzz_source.locked_pin(root / "uv.lock")
        digest.update(f"harfbuzz\t{pin.version}\t{pin.sha256}\n".encode())
    except harfbuzz_source.HarfBuzzSourceError:
        digest.update(b"harfbuzz\tunpinned\n")
    return digest.hexdigest()


def stamp_path() -> Path:
    """The file beside the binary that `cargo_build` writes `sources_digest` into once a build succeeds."""
    return BINARY.with_name(f".{BINARY.name}.sources")


def require_current() -> None:
    """Return when the binary on disk is the one its sources build, as the stamp a build left beside it says (`stamp_path`), and raise `SweepStaleError`, naming `make sweep-build`, when it is missing, unstamped, stamped with what does not read as text, or stamped from other sources. Runs no cargo, for a caller that must build nothing."""
    if not BINARY.is_file():
        raise SweepStaleError(f"no sweep binary at {BINARY}; run `make sweep-build`")
    try:
        stamped = stamp_path().read_text(encoding="utf-8").strip()
    except OSError, UnicodeDecodeError:
        stamped = None
    if stamped != sources_digest():
        raise SweepStaleError(
            f"the sweep binary at {BINARY} is not the one its sources build; run `make sweep-build`"
        )


def _no_binary() -> SweepRunError:
    return SweepRunError(
        f"no sweep binary at {BINARY} — run `make sweep-build` first, or let the caller's cargo_build() build it"
    )


def _finish_first_exec_scan() -> None:
    """Run the new binary with no arguments, to which it answers with its usage and exit 2, and wait for it to exit, so the file's first-exec scan has ended before the caller releases the lock (`kernel_exec._finish_first_exec_scan`)."""
    try:
        finished = subprocess.run([str(BINARY)], capture_output=True, timeout=TIMEOUT)
    except FileNotFoundError:
        raise _no_binary() from None
    except subprocess.TimeoutExpired:
        raise SweepRunError(
            f"the sweep binary gave no answer within {TIMEOUT} seconds on its first run"
        ) from None
    if finished.returncode != 2:
        errors = finished.stderr.decode(errors="replace").strip()
        raise SweepRunError(f"the sweep binary exited {finished.returncode} on its first run: {errors}")


def cargo_build(*, capture: bool = True) -> None:
    """Fetch the pinned HarfBuzz source if it is not unpacked, then build the binary in release mode, holding the relink lock exclusively through the build and the new binary's first run, and stamp the binary with the digest of its sources as they stood before the build started (`stamp_path`), so an edit made while cargo ran leaves the stamp behind. With `capture` false, cargo writes to this process's stdout and stderr as it runs."""
    arguments = ["cargo", "build", "--release", "--manifest-path", str(MANIFEST)]
    sources = sources_digest()
    try:
        with _RelinkLock(fcntl.LOCK_EX):
            try:
                harfbuzz_source.ensure_source(REPO_ROOT)
            except harfbuzz_source.HarfBuzzSourceError as error:
                raise SweepBuildError(
                    f"the sweep binary's HarfBuzz source is not available: {error}"
                ) from None
            finished = subprocess.run(arguments, capture_output=capture, timeout=TIMEOUT)
            if finished.returncode == 0:
                _finish_first_exec_scan()
                stamp_path().write_text(sources + "\n", encoding="utf-8")
    except FileNotFoundError:
        raise SweepBuildError(
            "no cargo on PATH — install the Rust toolchain (https://rustup.rs) to build the sweep binary"
        ) from None
    except subprocess.TimeoutExpired:
        raise SweepBuildError(
            f"cargo gave no answer within {TIMEOUT} seconds on {' '.join(arguments)}"
        ) from None
    if finished.returncode != 0:
        if not capture:
            raise SweepBuildError(f"the sweep binary did not build (cargo exited {finished.returncode})")
        errors = finished.stderr.decode(errors="replace").strip().split("\n")
        tail = "\n".join(errors[-BUILD_TAIL_LINES:])
        raise SweepBuildError(f"the sweep binary did not build (cargo exited {finished.returncode}):\n{tail}")


def ensure_built() -> None:
    """Run `cargo_build` once per process and do nothing on later calls."""
    global _BUILT
    if _BUILT:
        return
    cargo_build()
    _BUILT = True


def adopt_parent_build() -> None:
    """Make `ensure_built` do nothing in this process: for a process whose parent ran `ensure_built` before starting it, an xdist worker of the font suite (the root conftest's `pytest_configure`), so the workers do not each run cargo under the relink lock, and for a caller that has found the binary current (`require_current`) and must build nothing, the accept's dry run (`accept.run`). A rebuild by another process after that still waits on `spawn`'s shared lock, as it does after a process's own `ensure_built`."""
    global _BUILT
    _BUILT = True


@contextlib.contextmanager
def spawn_held(lock_timeout: float | None = None) -> Iterator[None]:
    """Hold the relink lock shared for a spawn of the binary, as `spawn` holds it for its own: the caller starts the process inside, and the lock goes once it is started, so a build waits only for the fork and the exec and the process never holds it. `lock_timeout`, when given, is the longest the caller waits while a build holds it, after which `SweepBusyError` is raised."""
    with _RelinkLock(fcntl.LOCK_SH, lock_timeout):
        yield


def spawn(
    arguments: Sequence[str],
    *,
    stdin: int | None,
    stderr: int = subprocess.PIPE,
    pass_fds: Sequence[int] = (),
    lock_timeout: float | None = None,
) -> subprocess.Popen:
    """Spawn the binary with `arguments`, holding the relink lock shared for the spawn only, so a caller waits on the process without the lock. `pass_fds` are descriptors the binary inherits under the same numbers, such as the corpus build's lifeline (`review_corpus._ask`). `lock_timeout`, when given, is the longest the caller waits for the lock while a build holds it, after which `SweepBusyError` is raised. Raises `SweepRunError` for a missing binary."""
    try:
        with spawn_held(lock_timeout):
            return subprocess.Popen(
                [str(BINARY), *arguments],
                stdin=stdin,
                stdout=subprocess.PIPE,
                stderr=stderr,
                pass_fds=tuple(pass_fds),
            )
    except FileNotFoundError:
        raise _no_binary() from None


def run(arguments: Sequence[str], stdin: bytes | None = None, *, timeout: float = TIMEOUT) -> bytes:
    """Run the binary to completion and return its stdout. Raises `SweepRunError` for a missing binary, a call that has not answered within `timeout` (after killing it), or a nonzero exit, with the binary's stderr in the message."""
    process = spawn(arguments, stdin=subprocess.PIPE if stdin is not None else None)
    try:
        stdout, stderr = process.communicate(stdin, timeout=timeout)
    except subprocess.TimeoutExpired:
        process.kill()
        process.communicate()
        raise SweepRunError(
            f"the sweep binary gave no answer within {timeout:.0f} seconds on {' '.join(arguments)}"
        ) from None
    if process.returncode != 0:
        errors = stderr.decode(errors="replace").strip()
        raise SweepRunError(f"the sweep binary exited {process.returncode} on {arguments[0]}: {errors}")
    return stdout


def _feed(pipe: IO[bytes], payload: bytes) -> None:
    """Write `payload` to a process's standard input and close it. A process that exits before reading it all, with an error or killed, closes the pipe, which is not this writer's error to report: the process's exit is."""
    try:
        pipe.write(payload)
    except BrokenPipeError:
        pass
    finally:
        try:
            pipe.close()
        except BrokenPipeError:
            pass


def run_reaped(
    arguments: Sequence[str],
    progress: Callable[[int], None] | None = None,
    spawned: Callable[[subprocess.Popen], None] | None = None,
    stdin: bytes | None = None,
) -> tuple[bytes, ReapedPeaks]:
    """Run one process of the binary, a `sweep-font` unit, to completion and return its stdout and its peaks, passing each progress line's count (`PROGRESS_PREFIX`) to `progress` as it arrives. `spawned` gets the process first. `stdin`, when given, is written to the process's standard input from a thread of its own (`_feed`), so neither side waits on the other's pipe. It waits with no time limit, since a deep `sweep-font` unit runs for hours, and reads the peaks between the process's exit and its reap (`peak_rss.reap_peaks_bytes`), once both pipes are drained. An exception while it waits kills and reaps the process before it propagates, and every pipe is closed however it ends: standard input by its writer, or here when the writer never started. Raises `SweepRunError` for a nonzero exit, with the binary's stderr in the message, and for any stderr on a clean exit other than progress lines."""
    process = spawn(arguments, stdin=None if stdin is None else subprocess.PIPE)
    assert process.stdout is not None and process.stderr is not None
    stdout, stderr = process.stdout, process.stderr
    taken: list[bytes] = []
    reader = threading.Thread(target=lambda: taken.append(stdout.read()), daemon=True)
    writer = None
    if stdin is not None:
        assert process.stdin is not None
        writer = threading.Thread(target=_feed, args=(process.stdin, stdin), daemon=True)
    errors: list[str] = []
    with stdout, stderr:
        try:
            if spawned is not None:
                spawned(process)
            reader.start()
            if writer is not None:
                writer.start()
            for raw in stderr:
                line = raw.decode(errors="replace").rstrip("\n")
                count = line.removeprefix(PROGRESS_PREFIX)
                if progress is not None and count != line and count.isdigit():
                    progress(int(count))
                else:
                    errors.append(line)
            reader.join()
            if writer is not None:
                writer.join()
        except BaseException:
            process.kill()
            process.wait()
            if writer is not None and writer.ident is None and process.stdin is not None:
                process.stdin.close()
            raise
        peaks = reap_peaks_bytes(process)
        returncode = process.wait()
    if returncode != 0:
        raise SweepRunError(f"the sweep binary exited {returncode} on {arguments[0]}: {chr(10).join(errors)}")
    if errors:
        raise SweepRunError(f"the sweep binary wrote to stderr on a clean exit: {chr(10).join(errors)}")
    return (taken[0] if taken else b""), peaks


def main() -> None:
    cargo_build(capture=False)


if __name__ == "__main__":
    main()
