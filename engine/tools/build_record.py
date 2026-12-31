"""The record a build of the program leaves beside its binary, which says whether a binary on disk is the one its sources build. `blood_build.build` writes it, and `ams_program` reads it for every caller that starts the program.

A modification time does not say that: `mv`, `cp -p`, `rsync -t`, `tar -x` or a restored backup can leave a source with other content and an old time. So the record (`record_path`, `record_text`) holds the digest of the sources the binary was built from and of the binary itself. `current` compares both with the files on disk, and `same_code` compares the sources without their whole-line comments. A build removes the record before it compiles and writes it only for a compile that the sources held still through (`signature`), so neither a build that failed nor one that was killed leaves a binary that passes for current.

The module imports only the standard library, so the root conftest can import the modules that use it.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable
from pathlib import Path

# How many times a build compiles before it gives up on sources that change under it.
ATTEMPTS = 3


class SourcesMovedError(RuntimeError):
    """The program's sources changed during every compile a build made."""


class NoBinaryError(RuntimeError):
    """The compiler succeeded and left no binary."""


def file_digest(path: Path) -> str:
    """The sha256 of a file's content, or `-` for one that does not read."""
    try:
        with path.open("rb") as handle:
            return hashlib.file_digest(handle, "sha256").hexdigest()
    except OSError:
        return "-"


def digest(root: Path, paths: Iterable[Path], extra: Iterable[str] = ()) -> str:
    """The digest of each path's label under `root` and content, a missing file's as `-`, and of the `extra` lines."""
    lines = [f"{path.relative_to(root).as_posix()}\t{file_digest(path)}" for path in paths]
    return hashlib.sha256("".join(f"{line}\n" for line in (*lines, *extra)).encode()).hexdigest()


def signature(paths: Iterable[Path]) -> list[tuple[str, int, int] | None]:
    """Each path with its inode and status-change time, which every write moves and nothing can set back, so an edit made and undone while the compiler ran shows."""
    held: list[tuple[str, int, int] | None] = []
    for path in paths:
        try:
            status = path.stat()
        except OSError:
            held.append(None)
        else:
            held.append((str(path), status.st_ino, status.st_ctime_ns))
    return held


def record_path(binary: Path) -> Path:
    """The file beside the binary that a build writes its record into."""
    return binary.with_name(f".{binary.name}.sources")


def record_text(binary: Path, sources: str, **facts: str) -> str:
    """The record of `binary` as built from the sources whose digest is `sources`, with a line for each of `facts` (`blood_build.record_facts`): `reader`, the digest of the module that reads the sources for the rest; `code`, the digest of the sources without comments; `driver` and `kernel`, the same over the code that makes the tables and over the kernel's; and `compiler`, the digest of the C compiler that linked it. The program reads its own record for the stamps of a build (`ProgramRecord` in `engine/build-blood/build_stamps.blood`)."""
    lines = [f"sources {sources}", f"binary {file_digest(binary)}"]
    lines += [f"{name} {value}" for name, value in facts.items()]
    return "".join(f"{line}\n" for line in lines)


def compiler(binary: Path, record: Path) -> str | None:
    """The digest of the C compiler that built the binary, as `record` says, or None where it is not this binary's record or names no compiler."""
    try:
        lines = record.read_text(encoding="utf-8").splitlines()
    except OSError, UnicodeDecodeError:
        return None
    if f"binary {file_digest(binary)}" not in lines:
        return None
    named = [line.removeprefix("compiler ") for line in lines if line.startswith("compiler ")]
    return named[0] if len(named) == 1 else None


def names(binary: Path, record: Path, name: str, value: str) -> bool:
    """Whether the binary is there and `record` names it, and names `value` as its `name`. A record that does not read as text is no record."""
    try:
        lines = record.read_text(encoding="utf-8").splitlines()
    except OSError, UnicodeDecodeError:
        return False
    return binary.is_file() and {f"{name} {value}", f"binary {file_digest(binary)}"} <= set(lines)


def current(binary: Path, record: Path, sources: str) -> bool:
    """Whether the binary is there and is the one a build made from the sources whose digest is `sources`, as `record` says."""
    return names(binary, record, "sources", sources)


def same_code(binary: Path, record: Path, code: str) -> bool:
    """Whether the binary is there and is one a build made from sources whose digest without comments is `code`, as `record` says: what a caller that builds nothing asks of it."""
    return names(binary, record, "code", code)
