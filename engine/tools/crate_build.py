"""Build a crate's release binary so that the file cargo leaves is the one its sources build, and say whether a binary on disk is. Every crate of the repository builds through it: `kernel_exec`, `spec_exec`, `build_exec` and `sweep_binary`.

Cargo decides what to compile by modification time: a source whose content changed and whose time is older than the last build, as `mv`, `cp -p`, `rsync -t`, `tar -x` or a restored backup leaves it, is not compiled, and the binary of the other content stays. So a build leaves a record beside the binary (`record_path`): the digest of the sources it was built from and of the binary itself. `current` compares both with the files on disk, and `build` lets cargo decide only when both match; otherwise it has cargo forget the crate (`cargo clean -p`), the crates.io dependencies staying compiled, and compiles it again. It has cargo forget each of the repository's crates it links as well, unless the record vouches for that crate's compiled libraries: it names the sources they were built from and the libraries' own content, and both match the files on disk (`_vouched`). So an edit to the build crate compiles neither the kernel nor the spec loader again, which would write tens of megabytes each time. A caller that builds nothing asks less (`same_code`): a binary whose sources have moved only in what the build keys leave out of a Rust or a Blood source, its whole-line comments, still answers for them, since a pass that skips the build over such an edit does not compile it either. A binary put in place by anything else, a `cargo build` by hand among them, does not match the record.

The module imports only the standard library, so the root conftest can import the modules that use it.
"""

from __future__ import annotations

import hashlib
import subprocess
from collections.abc import Callable, Iterable, Mapping, Sequence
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


def _code_digest(path: Path) -> str:
    """`_file_digest`, with a Rust source read without its whole-line comments, as the build keys read it (`fingerprint.code_file_digest`)."""
    if path.suffix != ".rs":
        return _file_digest(path)
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError, UnicodeDecodeError:
        return _file_digest(path)
    code = "\n".join(line for line in lines if not line.lstrip().startswith("//"))
    return hashlib.sha256(code.encode()).hexdigest()


def digest(root: Path, paths: Iterable[Path], extra: Iterable[str] = (), *, code: bool = False) -> str:
    """The digest of each path's label under `root` and content, a missing file's as `-`, and of the `extra` lines. With `code`, the whole-line comments of a Rust source are left out (`_code_digest`)."""
    of = _code_digest if code else _file_digest
    lines = [f"{path.relative_to(root).as_posix()}\t{of(path)}" for path in paths]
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


def record_text(
    binary: Path, sources: str, code: str | None = None, linked: Mapping[str, str] | None = None
) -> str:
    """The record of `binary` as built from the sources whose digest is `sources` and, when it is given, whose digest without comments is `code`. `linked` gives, for each linked crate whose compiled libraries the record vouches for, the digest of its sources and that of the libraries."""
    lines = [f"sources {sources}", f"binary {_file_digest(binary)}"]
    if code is not None:
        lines.append(f"code {code}")
    lines += [f"linked {name} {state}" for name, state in (linked or {}).items()]
    return "".join(f"{line}\n" for line in lines)


def _recorded(binary: Path, record: Path, name: str, value: str) -> bool:
    """Whether the binary is there and `record` names it, and names `value` as its `name`. A record that does not read as text is no record."""
    try:
        lines = record.read_text(encoding="utf-8").splitlines()
    except OSError, UnicodeDecodeError:
        return False
    return binary.is_file() and {f"{name} {value}", f"binary {_file_digest(binary)}"} <= set(lines)


def current(binary: Path, record: Path, sources: str) -> bool:
    """Whether the binary is there and is the one a build made from the sources whose digest is `sources`, as `record` says."""
    return _recorded(binary, record, "sources", sources)


def same_code(binary: Path, record: Path, code: str) -> bool:
    """Whether the binary is there and is one a build made from sources whose digest without comments is `code`, as `record` says: what a caller that builds nothing asks of it."""
    return _recorded(binary, record, "code", code)


def _libraries_digest(target: Path, package: str) -> str | None:
    """The digest of every library of a crate anywhere in cargo's release directory, whose layout differs between cargo versions, each by path and content, or None when there is none."""
    release = target / "release"
    libraries = sorted(
        path
        for suffix in ("rlib", "rmeta")
        for path in release.rglob(f"lib{package.replace('-', '_')}-*.{suffix}")
    )
    return digest(release, libraries) if libraries else None


def _vouched(record: Path, target: Path, linked_sources: Mapping[str, str]) -> set[str]:
    """The linked crates whose libraries on disk are, by `record`, the ones a build here compiled from the sources whose digest `linked_sources` gives. A library compiled by hand from an edit since put back differs from the recorded one, and so does the set when a hand build adds a library under other flags."""
    try:
        lines = set(record.read_text(encoding="utf-8").splitlines())
    except OSError, UnicodeDecodeError:
        return set()
    return {
        name
        for name, sources in linked_sources.items()
        if f"linked {name} {sources} {_libraries_digest(target, name)}" in lines
    }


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
    package: str,
    linked: Mapping[str, Path],
    sources: Callable[[], str],
    paths: Callable[[], Iterable[Path]],
    first_run: Callable[[], None],
    capture: bool,
    timeout: float,
    code: Callable[[], str] | None = None,
) -> subprocess.CompletedProcess:
    """Build `manifest`'s crate in release mode and return cargo's result, the failed one when a cargo command fails. The caller holds the crate's relink lock exclusively. `package` is the crate's name, `linked` the repository's crates it links, each with its directory, `sources` the digest of what they are built from, `code` the same without comments, for a crate a caller asks `same_code` of, and `paths` the files those digests read; `first_run` runs the new binary to its exit before the record is written.

    `--target-dir` names the directory the callers run the binary from, so `CARGO_TARGET_DIR` does not send it elsewhere. The record is removed before cargo runs and written only for a compile the sources held still through, so neither a build that failed nor one that was killed leaves a binary that passes for current. A compile is made again when the sources moved during it, and when cargo replaced a binary that was current: cargo judged something by its time there, which may be a library compiled from other sources. The record vouches for a linked crate's libraries only when this build had cargo forget the crate, or when the record before it did (`_vouched`), so a library of unknown sources is never taken over from a hand build. Raises `SourcesMovedError` after `ATTEMPTS` compiles, and `NoBinaryError` when cargo put the binary somewhere else, as it does under `CARGO_BUILD_TARGET`.
    """

    def run(arguments: list[str]) -> subprocess.CompletedProcess:
        return subprocess.run(arguments, capture_output=capture, timeout=timeout)

    target = manifest.parent / "target"
    common = ["--release", "--manifest-path", str(manifest), "--target-dir", str(target)]
    for _attempt in range(ATTEMPTS):
        held = _signature(paths())
        built_from = sources()
        built_code = None if code is None else code()
        before = _file_digest(binary) if current(binary, record, built_from) else None
        linked_sources = {
            name: digest(directory, [path for path in paths() if path.is_relative_to(directory)])
            for name, directory in linked.items()
        }
        vouched = _vouched(record, target, linked_sources)
        record.unlink(missing_ok=True)
        if before is None:
            forgotten = [name for name in linked if name not in vouched]
            finished = _forget(common, target, binary, [package, *forgotten], run)
            if finished.returncode != 0:
                return finished
            vouched.update(forgotten)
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
        states = {
            name: f"{linked_sources[name]} {libraries}"
            for name in linked
            if name in vouched and (libraries := _libraries_digest(target, name)) is not None
        }
        record.write_text(record_text(binary, built_from, built_code, states), encoding="utf-8")
        return finished
    raise SourcesMovedError(f"the sources of {manifest} changed during each of {ATTEMPTS} builds")
