"""Build and spawn `ams-sweep`, the binary of the font-versus-settlement sweeps, of the review corpus build, of the accepted snapshot and the accept's sweep, and of the `data-expect` pin checker: the Blood package `engine/sweep-blood`, or the Rust crate `engine/sweep-rs` (`engine/tools/programs.py` says which). `USAGE` in `engine/sweep-blood/main.blood` gives the subcommands of both with their arguments. This module is the build-and-spawn half every caller of the binary shares; the callers hold their subcommands' requests and answers: `engine/tools/sweep_run_exec.py` the sweep driver's, `engine/tools/sweep_exec.py` `shape`'s, `engine/review/review_corpus.py` the review corpus build's, `engine/review/snapshot_exec.py` the snapshot's take, load and install and the accept's sweep, and `engine/tools/pins_exec.py` the pin checker's `check-pins`, `check-texts` and `parse-glyph-names`.

The binary is built and spawned under the discipline `kernel_exec.LOCK_PATH`'s comment describes for the kernel, with a lock of its own: `cargo_build` holds the lock exclusively through the compile and the new binary's first run, and `spawn` holds it shared for the spawn only, or, for a caller that must not wait on a build (the review server's readiness check), gives up after `lock_timeout` seconds with `SweepBusyError`. A caller that starts the binary with a `subprocess.Popen` of its own, as the artifact cycle starts the land (`artifact_cycle._do_land`), holds the lock shared for that spawn through `spawn_held`. `cargo_build` builds through `blood_build.build` or `crate_build.build`, neither of which takes a source's modification time for its content, and leaves a record beside the binary of the binary and of what it was built from (`sources_digest`, `stamp_path`), so a caller that must build nothing (a dry run, the review server) asks `require_current` whether the binary on disk is the one its sources build, and refuses with `SweepStaleError`, naming `make sweep-build`, when it is not. A compile puts the HarfBuzz source in place first (`blood_harfbuzz.ensure_package_source`, or `harfbuzz_source.ensure_crate_source` for the crate), which reaches the network only when the tree that `uv.lock` pins is not already unpacked. `run` runs the binary to completion and returns its stdout.

The module imports no pipeline or review code, only the standard library and leaves of `engine/tools`, so the review corpus build and the root conftest can import it without importing the sweeps' pipeline code. It is in the corpus's `review_code` component (`fingerprint.review_code_paths`) and in gate:make-test's closure (`artifact_cycle.MAKE_TEST_ENGINE_FILES`) with the sources it builds from.

Run as `uv run python -m engine.tools.sweep_binary` (`make sweep-build`) to build the binary with the compiler's output on the terminal.
"""

from __future__ import annotations

import contextlib
import fcntl
import subprocess
import time
from collections.abc import Iterator, Sequence
from pathlib import Path

from engine.tools import blood_build, crate_build, harfbuzz_source, programs

REPO_ROOT = Path(__file__).resolve().parents[2]
MANIFEST = REPO_ROOT / "engine" / "sweep-rs" / "Cargo.toml"
# Whether this module builds and runs the Blood program, settled as it loads with the two paths below, so they, the sources and the build never disagree.
BLOOD = programs.blood()
PACKAGE = "ams-sweep"
BINARY = blood_build.binary(PACKAGE, MANIFEST.parent / "target" / "release" / PACKAGE)
LOCK_PATH = blood_build.relink_lock(PACKAGE, MANIFEST.parent / "target" / f".{PACKAGE}-relink.lock")
# How long a build, the first run after it, or a `run` call is waited for before it is killed: a limit that stops a hung process, not one that bounds a slow one.
TIMEOUT = 1800
BUILD_TAIL_LINES = 20
# The crate, and the repository's crates it links, each with its directory under the repository root (`crate_build.build`).
LINKED = {"ams-kernel": "engine/kernel-rs"}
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

_BUILT = False


class SweepBuildError(RuntimeError):
    """The sweep binary did not build."""


class SweepRunError(RuntimeError):
    """The sweep binary is missing, gave no answer, or exited with an error."""


class SweepStaleError(SweepRunError):
    """The sweep binary is missing, or no build here recorded it as built from its sources as they stand (`require_current`)."""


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
    if BLOOD:
        return blood_build.sources_digest(root, PACKAGE)
    try:
        pin = harfbuzz_source.locked_pin(root / "uv.lock")
        harfbuzz = f"harfbuzz\t{pin.version}\t{pin.sha256}"
    except harfbuzz_source.HarfBuzzSourceError:
        harfbuzz = "harfbuzz\tunpinned"
    return crate_build.digest(
        root, crate_build.source_paths(root, SOURCE_FILES, SOURCE_TREES), extra=(harfbuzz,)
    )


def _watched_paths() -> list[Path]:
    """The files a build watches for an edit while it compiles: the sources and `uv.lock`, which pins the HarfBuzz source."""
    if BLOOD:
        return [*blood_build.source_paths(REPO_ROOT, PACKAGE), REPO_ROOT / "uv.lock"]
    return crate_build.source_paths(REPO_ROOT, (*SOURCE_FILES, "uv.lock"), SOURCE_TREES)


def stamp_path() -> Path:
    """The file beside the binary that `cargo_build` writes its record into once a build succeeds (`crate_build.record_text`)."""
    return crate_build.record_path(BINARY)


def require_current() -> None:
    """Return when the binary on disk is the one its sources build, as the record a build left beside it says (`stamp_path`), and raise `SweepStaleError`, naming `make sweep-build`, when it is missing or has no record, or when the record does not read as text or names other sources or another binary. Runs no compiler, for a caller that must build nothing."""
    if not BINARY.is_file():
        raise SweepStaleError(f"no sweep binary at {BINARY}; run `make sweep-build`")
    if not crate_build.current(BINARY, stamp_path(), sources_digest()):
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
    """Fetch the pinned HarfBuzz source if it is not unpacked, then build the binary in release mode, from the package (`blood_build.build`) or from the crate (`crate_build.build`), holding the relink lock exclusively through the build and the new binary's first run, and leave the record that says which binary it is and what it was built from (`stamp_path`). With `capture` false, the compiler writes to this process's stdout and stderr as it runs."""
    try:
        with _RelinkLock(fcntl.LOCK_EX):
            try:
                if not BLOOD:
                    harfbuzz_source.ensure_crate_source(REPO_ROOT)
            except harfbuzz_source.HarfBuzzSourceError as error:
                raise SweepBuildError(
                    f"the sweep binary's HarfBuzz source is not available: {error}"
                ) from None
            finished = blood_build.builder(BLOOD)(
                manifest=MANIFEST,
                binary=BINARY,
                record=stamp_path(),
                package=PACKAGE,
                linked={name: REPO_ROOT / directory for name, directory in LINKED.items()},
                sources=sources_digest,
                paths=_watched_paths,
                first_run=_finish_first_exec_scan,
                capture=capture,
                timeout=TIMEOUT,
            )
    except (
        blood_build.BloodError,
        crate_build.SourcesMovedError,
        crate_build.NoBinaryError,
        PermissionError,
    ) as error:
        raise SweepBuildError(f"the sweep binary did not build: {error}") from None
    except FileNotFoundError:
        raise SweepBuildError(
            "no cargo on PATH — install the Rust toolchain (https://rustup.rs) to build the sweep binary"
        ) from None
    except subprocess.TimeoutExpired as error:
        raise SweepBuildError(
            f"{programs.compiler(BLOOD)} gave no answer within {TIMEOUT} seconds on {' '.join(error.cmd)}"
        ) from None
    if finished.returncode != 0:
        if not capture:
            raise SweepBuildError(
                f"the sweep binary did not build ({programs.compiler(BLOOD)} exited {finished.returncode})"
            )
        errors = finished.stderr.decode(errors="replace").strip().split("\n")
        tail = "\n".join(errors[-BUILD_TAIL_LINES:])
        raise SweepBuildError(
            f"the sweep binary did not build ({programs.compiler(BLOOD)} exited {finished.returncode}):\n{tail}"
        )


def ensure_built() -> None:
    """Run `cargo_build` once per process and do nothing on later calls."""
    global _BUILT
    if _BUILT:
        return
    cargo_build()
    _BUILT = True


def adopt_parent_build() -> None:
    """Make `ensure_built` do nothing in this process: for a process whose parent ran `ensure_built` before starting it, an xdist worker of the font suite (the root conftest's `pytest_configure`), so the workers do not each look at the sources under the relink lock, and for a caller that has found the binary current (`require_current`) and must build nothing, the accept's dry run (`accept.run`). A rebuild by another process after that still waits on `spawn`'s shared lock, as it does after a process's own `ensure_built`."""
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


def main() -> None:
    try:
        cargo_build(capture=False)
    except (SweepBuildError, SweepRunError) as error:
        raise SystemExit(str(error)) from None


if __name__ == "__main__":
    main()
