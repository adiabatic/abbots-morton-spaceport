"""Build and run `ams-sweep` (`engine/sweep-rs`), the Rust binary of the font-versus-settlement sweeps, which shapes with HarfBuzz at the version uharfbuzz bundles. Its `main.rs` lists the subcommands and what each reads and writes; this module is the Python side of each.

The binary is built and spawned under the discipline `kernel_exec.LOCK_PATH`'s comment describes for the kernel, with a lock of its own: `cargo_build` holds the lock exclusively through `cargo build` and the new binary's first run, and `run` holds it shared for the spawn only. `cargo_build` fetches the HarfBuzz source first (`harfbuzz_source.ensure_source`), which reaches the network only when the tree that `uv.lock` pins is not already unpacked.

The module lives under `engine/tools` because the sweep is gate-side code: a module under `engine/pipeline` is in the tables' stamp (`fingerprint.pipeline_code_paths`), and nothing here feeds a table.
"""

from __future__ import annotations

import fcntl
import subprocess
from collections.abc import Collection, Sequence
from pathlib import Path
from typing import NamedTuple

from engine.tools import harfbuzz_source

REPO_ROOT = Path(__file__).resolve().parents[2]
MANIFEST = REPO_ROOT / "engine" / "sweep-rs" / "Cargo.toml"
BINARY = MANIFEST.parent / "target" / "release" / "ams-sweep"
LOCK_PATH = MANIFEST.parent / "target" / ".ams-sweep-relink.lock"
# How long a build, the first run after it, or a `shape` call is waited for before it is killed: a limit that stops a hung process, not one that bounds a slow one.
TIMEOUT = 1800
BUILD_TAIL_LINES = 20

_BUILT = False


class SweepBuildError(RuntimeError):
    """The sweep binary did not build."""


class SweepRunError(RuntimeError):
    """The sweep binary is missing, gave no answer, or exited with an error."""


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
    """Fetch the pinned HarfBuzz source if it is not unpacked, then build the binary in release mode, holding the relink lock exclusively through the build and the new binary's first run. With `capture` false, cargo writes to this process's stdout and stderr as it runs."""
    arguments = ["cargo", "build", "--release", "--manifest-path", str(MANIFEST)]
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


def spawn(arguments: Sequence[str], *, stdin: int | None, stderr: int = subprocess.PIPE) -> subprocess.Popen:
    """Spawn the binary with `arguments`, holding the relink lock shared for the spawn only, so a caller waits on the process without the lock. Raises `SweepRunError` for a missing binary."""
    try:
        with _RelinkLock(fcntl.LOCK_SH):
            return subprocess.Popen(
                [str(BINARY), *arguments], stdin=stdin, stdout=subprocess.PIPE, stderr=stderr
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


def harfbuzz_version() -> str:
    """The version of the HarfBuzz the binary links."""
    ensure_built()
    return run(["harfbuzz-version"]).decode().strip()


class ShapedSlot(NamedTuple):
    """One shaped slot as `ams-sweep shape` writes it: `Shaper.shape`'s fields less the glyph name, which is the font's glyph order at `gid`."""

    gid: int
    cluster: int
    x_advance: int
    x_offset: int
    y_offset: int


def shape(
    font_path: Path, texts: Sequence[str], features: Collection[str] = (), kern: bool = True
) -> list[list[ShapedSlot]]:
    """Shape each of `texts` over the font with the binary's HarfBuzz, with `features` on and, with `kern` False, `kern` off, as `Shaper.shape` does with uharfbuzz, and return each text's slots."""
    ensure_built()
    arguments = ["shape", str(font_path), "-"]
    if features:
        arguments.append(f"--features={','.join(sorted(features))}")
    if not kern:
        arguments.append("--no-kern")
    payload = "".join(" ".join(f"{ord(ch):X}" for ch in text) + "\n" for text in texts)
    lines = run(arguments, payload.encode()).decode().split("\n")[:-1]
    if len(lines) != len(texts):
        raise SweepRunError(f"shape returned {len(lines)} lines for {len(texts)} texts")
    return [
        [ShapedSlot(*(int(field) for field in slot.split(":"))) for slot in line.split("\t") if slot]
        for line in lines
    ]


def main() -> None:
    cargo_build(capture=False)


if __name__ == "__main__":
    main()
