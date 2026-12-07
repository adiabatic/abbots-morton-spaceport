"""Build and run `ams-spec` (`engine/spec-rs`), the Rust spec loader, whose `main.rs` lists the subcommands. The binary is built and spawned under the discipline `kernel_exec.LOCK_PATH`'s comment describes for the kernel, with a lock of its own: `cargo_build` holds the lock exclusively through `cargo build` and the new binary's first run, and `run` holds it shared for the spawn only.

`load_arguments` turns `spec_load.load_spec`'s inputs into the binary's command line, which names every input the loader reads, with `load_spec`'s defaults filled in here: the kern glyphs drawn in `spec_load.DEFAULT_KERN_GLYPHS_PATH`, the checkout's own rune store held to `spec_load.DEFAULT_LIGATURE_OMISSIONS_PATH` and any other store to no ledger, and file labels relative to `spec_load.REPO_ROOT`. `run` returns the exit status, stdout and stderr; `load` runs the `load` subcommand and returns its document parsed.

The module lives under `engine/tools`, outside the tables' stamp (`fingerprint.pipeline_code_paths` covers `engine/pipeline`), since no build step runs the binary. Its callers are the parity harness, `engine/tools/spec_parity.py` and `engine/test_spec_parity.py`.
"""

from __future__ import annotations

import fcntl
import json
import subprocess
from collections.abc import Sequence
from pathlib import Path
from typing import NamedTuple

from engine.pipeline import spec_load

REPO_ROOT = Path(__file__).resolve().parents[2]
MANIFEST = REPO_ROOT / "engine" / "spec-rs" / "Cargo.toml"
BINARY = MANIFEST.parent / "target" / "release" / "ams-spec"
LOCK_PATH = MANIFEST.parent / "target" / ".ams-spec-relink.lock"
# How long a build, the first run after it, or a load is waited for before it is killed: a limit that stops a hung process, not one that bounds a slow one.
TIMEOUT = 1800
BUILD_TAIL_LINES = 20

_BUILT = False


class SpecBuildError(RuntimeError):
    """The spec binary did not build."""


class SpecRunError(RuntimeError):
    """The spec binary is missing or gave no answer."""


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


def cargo_build(*, capture: bool = True) -> None:
    """Build the binary in release mode, holding the relink lock exclusively through the build and the new binary's first run. With `capture` false, cargo writes to this process's stdout and stderr as it runs."""
    arguments = ["cargo", "build", "--release", "--manifest-path", str(MANIFEST)]
    try:
        with _RelinkLock(fcntl.LOCK_EX):
            finished = subprocess.run(arguments, capture_output=capture, timeout=TIMEOUT)
            if finished.returncode == 0:
                _finish_first_exec_scan()
    except FileNotFoundError:
        raise SpecBuildError(
            "no cargo on PATH — install the Rust toolchain (https://rustup.rs) to build the spec binary"
        ) from None
    except subprocess.TimeoutExpired:
        raise SpecBuildError(
            f"cargo gave no answer within {TIMEOUT} seconds on {' '.join(arguments)}"
        ) from None
    if finished.returncode != 0:
        if not capture:
            raise SpecBuildError(f"the spec binary did not build (cargo exited {finished.returncode})")
        errors = finished.stderr.decode(errors="replace").strip().split("\n")
        tail = "\n".join(errors[-BUILD_TAIL_LINES:])
        raise SpecBuildError(f"the spec binary did not build (cargo exited {finished.returncode}):\n{tail}")


def ensure_built() -> None:
    """Run `cargo_build` once per process and do nothing on later calls."""
    global _BUILT
    if _BUILT:
        return
    cargo_build()
    _BUILT = True


def load_arguments(
    runes_dir: Path,
    registry_path: Path,
    schema_dir: Path,
    glyphs_path: Path | None = None,
    omissions_path: Path | None = None,
    runes: str | None = None,
) -> list[str]:
    """Return the arguments after the subcommand that load what `spec_load.load_spec(runes_dir, registry_path, schema_dir, glyphs_path, omissions_path)` loads, with its defaults, narrowed as `spec_load.narrowed(spec, ...)` narrows it to the names `runes` lists in the alphabet switch's form when it is given."""
    runes_dir = Path(runes_dir)
    if glyphs_path is None:
        glyphs_path = spec_load.DEFAULT_KERN_GLYPHS_PATH
    if omissions_path is None and runes_dir.resolve() == spec_load.DEFAULT_RUNES_DIR.resolve():
        omissions_path = spec_load.DEFAULT_LIGATURE_OMISSIONS_PATH
    arguments = [
        str(runes_dir),
        str(Path(registry_path)),
        str(Path(schema_dir)),
        f"--glyphs={Path(glyphs_path)}",
        f"--root={spec_load.REPO_ROOT}",
    ]
    arguments.append("--no-omissions" if omissions_path is None else f"--omissions={Path(omissions_path)}")
    if runes is not None:
        arguments.append(f"--runes={runes}")
    return arguments


def run(arguments: Sequence[str], *, stdin: bytes | None = None) -> Answer:
    """Run the binary with `arguments`, holding the relink lock shared for the spawn only, and wait for it."""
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


class Loaded(NamedTuple):
    """One run of `ams-spec load`: its exit status, its `ams-spec-load/1` document parsed, and the document's text, which holds the dump, the kern payload and the extras byte for byte."""

    returncode: int
    document: dict
    text: str


def load(arguments: Sequence[str]) -> Loaded:
    """Run `ams-spec load` with the arguments `load_arguments` returns."""
    answer = run(["load", *arguments])
    if answer.returncode not in (0, 1) or not answer.stdout:
        raise SpecRunError(f"ams-spec load exited {answer.returncode}: {answer.stderr.strip()}")
    return Loaded(answer.returncode, json.loads(answer.stdout), answer.stdout)


def main() -> int:
    """`make spec-build`: build the binary with cargo's output on the terminal."""
    try:
        cargo_build(capture=False)
    except (SpecBuildError, SpecRunError) as error:
        print(error)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
