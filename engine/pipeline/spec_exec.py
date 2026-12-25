"""Build and run `ams-spec`, the spec loader every build and tool loads the rune store through (`spec_load.load_spec`): the Blood package `engine/spec-blood`, or the Rust crate `engine/spec-rs` (`engine/tools/programs.py` says which). The opening comment of `engine/spec-blood/main.blood` gives the subcommands, their arguments and their exit statuses. The binary is built and spawned under the discipline `kernel_exec.LOCK_PATH`'s comment describes for the kernel, with a lock of its own: `cargo_build` holds the lock exclusively through the compile and the new binary's first run, building through `blood_build.build` or `crate_build.build`, neither of which takes a source's modification time for its content, and `run` holds it shared for the spawn only. `ensure_built` builds once a process, so a process that loads the spec many times, a test worker or the review server, pays for one check that the binary is current; several processes that start at once each build in turn under the lock, and none spawns the binary while another replaces it.

The module lives under `engine/pipeline`, in the tables' stamp (`fingerprint.pipeline_code_paths`), because every build loads its spec through it. `spec_load` turns the loader's inputs into the binary's command line and reads its answers.
"""

from __future__ import annotations

import fcntl
import subprocess
import threading
from collections.abc import Sequence
from pathlib import Path
from typing import NamedTuple

from engine.tools import blood_build, crate_build, programs

REPO_ROOT = Path(__file__).resolve().parents[2]
MANIFEST = REPO_ROOT / "engine" / "spec-rs" / "Cargo.toml"
# Whether this module builds and runs the Blood program, settled as it loads with the two paths below, so they, the sources and the build never disagree.
BLOOD = programs.blood()
PACKAGE = "ams-spec"
BINARY = blood_build.binary(PACKAGE, MANIFEST.parent / "target" / "release" / PACKAGE)
LOCK_PATH = blood_build.relink_lock(PACKAGE, MANIFEST.parent / "target" / f".{PACKAGE}-relink.lock")
# How long a build, the first run after it, or a load is waited for before it is killed: a limit that stops a hung process, not one that bounds a slow one.
TIMEOUT = 1800
BUILD_TAIL_LINES = 20
# The crate, which links none of the repository's others, and what the binary is built from, as paths under the repository root (`crate_build.build`).
SOURCE_FILES = ("engine/spec-rs/Cargo.toml", "engine/spec-rs/Cargo.lock")
SOURCE_TREES = ("engine/spec-rs/src",)

_BUILT = False
_BUILT_LOCK = threading.Lock()


class SpecBuildError(RuntimeError):
    """The compiler is absent or the spec binary did not build."""


class SpecRunError(RuntimeError):
    """The spec binary is missing, gave no answer, or answered with something other than its documents."""


class Answer(NamedTuple):
    """What one run of the binary returned: its exit status, stdout and stderr, decoded as UTF-8."""

    returncode: int
    stdout: str
    stderr: str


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


def _no_binary() -> SpecRunError:
    return SpecRunError(
        f"no spec binary at {BINARY} — run `make spec-build` first, or let the caller's cargo_build() build it"
    )


def _finish_first_exec_scan() -> None:
    """Run the new binary with no arguments, to which it answers with its usage and exit 2, and wait for it to exit, so the file's first-exec scan has ended before the caller releases the lock (`kernel_exec._finish_first_exec_scan`)."""
    try:
        finished = subprocess.run([str(BINARY)], capture_output=True, timeout=TIMEOUT)
    except FileNotFoundError:
        raise _no_binary() from None
    except subprocess.TimeoutExpired:
        raise SpecRunError(
            f"the spec binary gave no answer within {TIMEOUT} seconds on its first run"
        ) from None
    if finished.returncode != 2:
        errors = finished.stderr.decode(errors="replace").strip()
        raise SpecRunError(f"the spec binary exited {finished.returncode} on its first run: {errors}")


def _source_paths() -> list[Path]:
    if BLOOD:
        return blood_build.source_paths(REPO_ROOT, PACKAGE)
    return crate_build.source_paths(REPO_ROOT, SOURCE_FILES, SOURCE_TREES)


def sources_digest() -> str:
    """The digest of what the binary is built from: the crate's manifest, lock and sources."""
    if BLOOD:
        return blood_build.sources_digest(REPO_ROOT, PACKAGE)
    return crate_build.digest(REPO_ROOT, _source_paths())


def cargo_build(*, capture: bool = True) -> None:
    """Build the binary in release mode, from the package (`blood_build.build`) or from the crate (`crate_build.build`), holding the relink lock exclusively through the build and the new binary's first run. With `capture` false, the compiler writes to this process's stdout and stderr as it runs."""
    try:
        with _RelinkLock(fcntl.LOCK_EX):
            finished = blood_build.builder(BLOOD)(
                manifest=MANIFEST,
                binary=BINARY,
                record=crate_build.record_path(BINARY),
                package=PACKAGE,
                linked={},
                sources=sources_digest,
                paths=_source_paths,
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
        raise SpecBuildError(f"the spec binary did not build: {error}") from None
    except FileNotFoundError:
        raise SpecBuildError(
            "no cargo on PATH — install the Rust toolchain (https://rustup.rs) to build the spec binary"
        ) from None
    except subprocess.TimeoutExpired as error:
        raise SpecBuildError(
            f"{programs.compiler(BLOOD)} gave no answer within {TIMEOUT} seconds on {' '.join(error.cmd)}"
        ) from None
    if finished.returncode != 0:
        if not capture:
            raise SpecBuildError(
                f"the spec binary did not build ({programs.compiler(BLOOD)} exited {finished.returncode})"
            )
        errors = finished.stderr.decode(errors="replace").strip().split("\n")
        tail = "\n".join(errors[-BUILD_TAIL_LINES:])
        raise SpecBuildError(
            f"the spec binary did not build ({programs.compiler(BLOOD)} exited {finished.returncode}):\n{tail}"
        )


def ensure_built() -> None:
    """Run `cargo_build` once per process and do nothing on later calls. A thread that calls it while another builds waits for that build, so the review server's threads build once between them."""
    global _BUILT
    if _BUILT:
        return
    with _BUILT_LOCK:
        if not _BUILT:
            cargo_build()
            _BUILT = True


def run(arguments: Sequence[str], *, stdin: bytes | None = None) -> Answer:
    """Run the binary with `arguments`, holding the relink lock shared for the spawn only, and wait for it. With `stdin`, the child's standard input carries those bytes and is then closed."""
    try:
        with _RelinkLock(fcntl.LOCK_SH):
            process = subprocess.Popen(
                [str(BINARY), *arguments],
                stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
    except FileNotFoundError:
        raise _no_binary() from None
    try:
        stdout, stderr = process.communicate(stdin, timeout=TIMEOUT)
    except subprocess.TimeoutExpired:
        process.kill()
        process.communicate()
        raise SpecRunError(f"the spec binary gave no answer within {TIMEOUT} seconds") from None
    return Answer(process.returncode, stdout.decode("utf-8"), stderr.decode("utf-8"))


def main() -> int:
    """`make spec-build`: build the binary with the compiler's output on the terminal."""
    try:
        cargo_build(capture=False)
    except (SpecBuildError, SpecRunError) as error:
        print(error)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
