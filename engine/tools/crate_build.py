"""Build a crate's release binary so that the file cargo leaves is the one its sources build, and say whether a binary on disk is. `sweep_binary` builds through it.

Cargo decides what to compile by modification time: a source whose content changed and whose time is older than the last build, as `mv`, `cp -p`, `rsync -t`, `tar -x` or a restored backup leaves it, is not compiled, and the binary of the other content stays. So a build leaves a record beside the binary (`record_path`): the digest of the sources it was built from and of the binary itself. `current` compares both with the files on disk, and `build` lets cargo decide only when both match; otherwise it has cargo forget the crate and the repository's crates it links (`cargo clean -p`), the crates.io dependencies staying compiled, and compiles them again. A binary put in place by anything else, a `cargo build` by hand among them, does not match the record.

The module imports only the standard library, so the root conftest can import the modules that use it.
"""

from __future__ import annotations

import hashlib
import subprocess
from collections.abc import Callable, Iterable, Sequence
from pathlib import Path

# How many times `build` compiles before it gives up on sources that change under it.
ATTEMPTS = 3
# What marks a directory as a cache, which `cargo clean` asks of the one `--target-dir` names. Cargo writes it into a `target` it creates, and not into one that is already there, as the sweep crate's is once the HarfBuzz source is unpacked in it.
CACHE_TAG = "CACHEDIR.TAG"
CACHE_TAG_TEXT = "Signature: 8a477f597d28d172789f06886806bc55\n"


class SourcesMovedError(RuntimeError):
    """The crate's sources changed during every compile `build` made."""


class NoBinaryError(RuntimeError):
    """Cargo succeeded and left no binary where the crate's callers run it."""


def _file_digest(path: Path) -> str:
    """The sha256 of a file's content, or `-` for one that does not read."""
    try:
        with path.open("rb") as handle:
            return hashlib.file_digest(handle, "sha256").hexdigest()
    except OSError:
        return "-"


def source_paths(root: Path, files: Iterable[str], trees: Iterable[str]) -> list[Path]:
    """The paths under `root` that `files` name, then every file under the directories `trees` name, sorted."""
    return [root / name for name in files] + sorted(
        path for tree in trees for path in (root / tree).rglob("*") if path.is_file()
    )


def digest(root: Path, paths: Iterable[Path], extra: Iterable[str] = ()) -> str:
    """The digest of each path's label under `root` and content, a missing file's as `-`, and of the `extra` lines."""
    lines = [f"{path.relative_to(root).as_posix()}\t{_file_digest(path)}" for path in paths]
    return hashlib.sha256("".join(f"{line}\n" for line in (*lines, *extra)).encode()).hexdigest()


def _signature(paths: Iterable[Path]) -> list[tuple[str, int, int] | None]:
    """Each path with its inode and status-change time, which every write moves and nothing can set back, so an edit made and undone while cargo ran shows."""
    signature: list[tuple[str, int, int] | None] = []
    for path in paths:
        try:
            status = path.stat()
        except OSError:
            signature.append(None)
        else:
            signature.append((str(path), status.st_ino, status.st_ctime_ns))
    return signature


def record_path(binary: Path) -> Path:
    """The file beside the binary that a build writes its record into."""
    return binary.with_name(f".{binary.name}.sources")


def record_text(binary: Path, sources: str) -> str:
    """The record of `binary` as built from the sources whose digest is `sources`."""
    return f"sources {sources}\nbinary {_file_digest(binary)}\n"


def current(binary: Path, record: Path, sources: str) -> bool:
    """Whether the binary is there and is the one a build made from the sources whose digest is `sources`, as `record` says. A record that does not read as text is no record."""
    try:
        recorded = record.read_text(encoding="utf-8")
    except OSError, UnicodeDecodeError:
        return False
    return binary.is_file() and recorded == record_text(binary, sources)


def _forget(
    common: list[str], target: Path, binary: Path, packages: Sequence[str], run
) -> subprocess.CompletedProcess:
    """Have cargo forget `packages` and remove the binary, so the next build compiles them. Crates whose `target` directories are links to one directory (`accept.link_crate_targets`) keep their binaries there side by side, and `cargo clean -p` removes a linked crate's binary with its library, so those are set aside meanwhile."""
    tag = target / CACHE_TAG
    if not tag.exists():
        target.mkdir(parents=True, exist_ok=True)
        tag.write_text(CACHE_TAG_TEXT, encoding="utf-8")
    kept = [
        (path, path.with_name(f".{path.name}.kept"))
        for path in (binary.with_name(package) for package in packages)
        if path != binary and path.is_file()
    ]
    for path, aside in kept:
        path.replace(aside)
    try:
        finished = run(["cargo", "clean", *common, *(word for name in packages for word in ("-p", name))])
    finally:
        for path, aside in kept:
            aside.replace(path)
    binary.unlink(missing_ok=True)
    return finished


def build(
    *,
    manifest: Path,
    binary: Path,
    record: Path,
    packages: Sequence[str],
    sources: Callable[[], str],
    paths: Callable[[], Iterable[Path]],
    first_run: Callable[[], None],
    capture: bool,
    timeout: float,
) -> subprocess.CompletedProcess:
    """Build `manifest`'s crate in release mode and return cargo's result, the failed one when a cargo command fails. The caller holds the crate's relink lock exclusively. `packages` are the crate and the repository's crates it links, `sources` the digest of what they are built from, and `paths` the files that digest reads; `first_run` runs the new binary to its exit before the record is written.

    `--target-dir` names the directory the callers run the binary from, so `CARGO_TARGET_DIR` does not send it elsewhere. The record is removed before cargo runs and written only for a compile the sources held still through, so neither a build that failed nor one that was killed leaves a binary that passes for current. A compile is made again when the sources moved during it, and when cargo replaced a binary that was current: cargo judged something by its time there, which may be a library compiled from other sources. Raises `SourcesMovedError` after `ATTEMPTS` compiles, and `NoBinaryError` when cargo put the binary somewhere else, as it does under `CARGO_BUILD_TARGET`.
    """

    def run(arguments: list[str]) -> subprocess.CompletedProcess:
        return subprocess.run(arguments, capture_output=capture, timeout=timeout)

    target = manifest.parent / "target"
    common = ["--release", "--manifest-path", str(manifest), "--target-dir", str(target)]
    for _attempt in range(ATTEMPTS):
        held = _signature(paths())
        built_from = sources()
        before = _file_digest(binary) if current(binary, record, built_from) else None
        record.unlink(missing_ok=True)
        if before is None:
            finished = _forget(common, target, binary, packages, run)
            if finished.returncode != 0:
                return finished
        finished = run(["cargo", "build", *common])
        if finished.returncode != 0:
            return finished
        if not binary.is_file():
            raise NoBinaryError(f"cargo left no binary at {binary}; is CARGO_BUILD_TARGET set?")
        if before is not None and _file_digest(binary) != before:
            continue
        if _signature(paths()) != held:
            continue
        first_run()
        record.write_text(record_text(binary, built_from), encoding="utf-8")
        return finished
    raise SourcesMovedError(f"the sources of {manifest} changed during each of {ATTEMPTS} builds")
