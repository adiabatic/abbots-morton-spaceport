"""The accepted build that the review corpus's table-diff mode compares an edit against: a directory named for its content under `var/keep/review-snapshot/`, holding one build's tables, rule certificates, windows rows, Regular font and kern table, which the `current` file beside it names. The sweep binary takes, checks and installs one (`ams-sweep snapshot-take`, `snapshot-load` and `snapshot-install`, run through `engine/review/snapshot_exec.py`), and the head of `engine/sweep-blood/snapshot.blood` specifies the snapshot format and each step; `take`, `load` and `install` here write the request, run the binary and return what it answered. `load` refuses a snapshot in a format `READABLE_FORMATS` does not list, or with a file that is not the one its `snapshot.json` records.

A snapshot directory holds, for each configuration it covers (`taken_configs`: the settled configurations, `SETTLED_CONFIGS`, and the table for every combination of the stylistic sets, `EVERY_SET`, which a take refuses a build without; a snapshot whose record does not list that table, as none in the earlier of `READABLE_FORMATS` does, reads, and the review says that the combinations are not checked against it):

- `settlement-<config>.tsv.gz` and `joins-<config>.tsv.gz`, the build's two tables, gzipped;
- `certificates-<config>.ndjson.gz`, one line per settlement rule in rule order, `{"rule": i, "text": [code points], "under": null}`: the text of the certificate the kernel wrote beside the rule in the configuration's windows head, spelled out over the spec the build was loaded from, as the witness stage spells it (`witness._token_text`). A guard rule's certificate settles under another configuration, which `under` names;
- under `windows/` (`WINDOWS_DIR`), the configuration's windows output as the build left it: its head, its head file and every part the head lists, under their own names, so `table.materialized_windows` reads the directory as it reads a build's. The accept's window diff streams them against a new build's. Each file is a hard link to the build's when the two directories share a file system, which costs no space until a later build folds its segments into a new base, and a copy otherwise; a build replaces a part by renaming a new file into place and never writes one in place, so a link keeps the bytes it was taken with.

and once: `Senior-Regular.otf`, the Regular font the tables shipped in, `kern.tsv.gz`, the build's kern table, and `snapshot.json`. That record holds the format, the digest, when the snapshot was taken (`taken_at`), the version of the Python whose checkout took it (`python`, `platform.python_version()`), the tables' stamp (the `inputs` stamp every configuration's windows head records), the configurations, the directory it was taken from, the sha256 and length of each file's content, a gzipped file's unpacked bytes and any other file's own, and each configuration's windows (`windows`): the `table_digest` stamp its head records, the kernel's digest of the table's rows, rules and join rows (`table.table_digest`). No packed byte is recorded, since two packers pack the same bytes differently: the binary packs with a deflate encoder of its own (`engine/sweep-blood/deflate.blood`), and the snapshots under the home that Python's zlib packed read as the binary's own. The windows rows are gigabytes unpacked, so `load` checks them by their head instead of hashing them.

The digest is the sha256 of the format, the tables' stamp, the configurations, each file's content sha256 and each configuration's windows `table_digest`, written as canonical JSON. It leaves out when the snapshot was taken, where from and under which Python, so the same build taken again, in this checkout, in a tree exported from a commit, or on a machine whose Python links another zlib, gives the same digest, and its first `DIGEST_NAME_LENGTH` hex digits name the directory. The build itself is not the same under every Python: the tables' stamp hashes the pipeline's code as the running Python's AST dump (`fingerprint._projected_python`), whose text differs between minor versions, so a build under another minor version gives another stamp, and so another digest, from the same files. `.python-version` pins the minor version every checkout and exported tree runs, and the recorded `python` lets a remake that misses say which Python took the snapshot. `take` keeps the snapshot it writes and, when `current` named a snapshot that is there, that one, and deletes every other snapshot directory under the home; `install` does the same for a snapshot taken elsewhere, which the remake (`engine/review/accept.py`) takes in an exported tree, and `make_current` for one the home already holds, all three in the binary, the one place a snapshot directory is deleted.

The `current` file names the current snapshot by its directory's name. Python reads it here (`read_current`) as the binary reads it before a take or an install (`current_snapshot` in `snapshot.blood`), and the two are held to one table of cases (`engine/sweep-blood/fixtures/current-cases.json`): a missing file means no snapshot is current; a snapshot directory's name, twelve lowercase hex digits with spaces, tabs and line ends around it allowed, names the current snapshot when that directory holds a record and is dangling when it does not, the snapshot it named being gone; and anything else, a file that does not read, is not UTF-8 or holds no such name, is refused with one message naming the file and what mends it, pointing it at a snapshot directory or deleting it, and nothing is deleted on its word. A take or an install deletes older snapshot directories only over a `current` that names a snapshot that is there (`Current.prunes`); with `current` missing or dangling it deletes none, since nothing says what a lost name kept, so deleting a `current` as its refusal says loses no snapshot, and the next take or install over a `current` that names a snapshot prunes as usual, so the home does not grow without bound.

The tracked pointer, `engine/review-snapshot.json` (`POINTER_PATH`), names the accepted snapshot: `{format, snapshot_format, digest, taken_at, python}` (`pointer_record`), the last of which a pointer written before the snapshot recorded it lacks. It records no commit. The accept (`engine/review/accept.py`) writes it before the author commits, and the pointer's change goes into the commit with the edit it accepts, so the commit a snapshot stands for is the last commit that changed the pointer (`pointer_commit`), and a build of that commit remakes the snapshot.

A take, an install and a sweep run the binary with a lifeline (`snapshot_exec.run`), so a caller that dies, by any signal, leaves the home as it was or with the snapshot wholly installed. The binary's refusal raises `SnapshotError` with its message; a binary that does not build, or fails other than by refusing, raises `sweep_binary.SweepBuildError` or `sweep_binary.SweepRunError`, which a command line prints as one line.

Usage:
    uv run python -m engine.review.snapshot take [--tables engine/out/build] [--home var/keep/review-snapshot]
    uv run python -m engine.review.snapshot show [--home var/keep/review-snapshot]
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import re
import subprocess
import sys
import tempfile
from collections.abc import Iterator, Sequence
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass
from pathlib import Path

from engine.pipeline import build_lock, table
from engine.review import snapshot_exec
from engine.tools import cycle_paths, programs, sweep_binary

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
BUILD_DIR = REPO_ROOT / "engine" / "out" / "build"
DEFAULT_HOME = REPO_ROOT / "var" / "keep" / "review-snapshot"
POINTER_RELATIVE = "engine/review-snapshot.json"
POINTER_PATH = REPO_ROOT / POINTER_RELATIVE

SNAPSHOT_FORMAT = "ams-review-snapshot/7"
# The formats this checkout reads, the one a take writes last. A snapshot in the first holds the settled configurations alone, so the review says of it that the combinations of the stylistic sets are not checked.
READABLE_FORMATS = ("ams-review-snapshot/6", SNAPSHOT_FORMAT)
POINTER_FORMAT = "ams-review-snapshot-pointer/1"
RECORD_NAME = "snapshot.json"
# A one-line file beside the snapshot directories naming the current one; a plain file, written by rename, so a reader never sees half a name and the home copies or archives as ordinary files.
CURRENT_NAME = "current"
FONT_NAME = "Senior-Regular.otf"
KERN_NAME = "kern.tsv.gz"
WINDOWS_DIR = "windows"
DIGEST_NAME_LENGTH = 12
# Why no snapshot is taken with the programs of the language that is not the tree's default (`programs.refusal`), by the accept or by `take` on the command line.
REMADE_WITH_THE_DEFAULT = f"a snapshot's digest covers the tables' stamp, which every machine remakes with the {programs.DEFAULT.capitalize()} programs"
_SNAPSHOT_DIR = re.compile(rf"[0-9a-f]{{{DIGEST_NAME_LENGTH}}}")
# Restates `conform.SETTLEMENT_CONFIGS`, the configurations the build settles and writes tables for, because importing conform would pull the conformance sweep into the corpus build's import closure; `engine/test_review_snapshot.py` ties the two. Every snapshot `take` writes covers them, and the corpus covers them (`build.check_manifest`).
SETTLED_CONFIGS = ("default", "ss03", "ss04", "ss05", "ss03+ss05", "ss07")
# Restates `every_set.TABLE`, the table that settles a text under every combination of the stylistic sets and is no configuration, for the same reason; the same test ties the two.
EVERY_SET = "every-set"
# Restates `every_set.ASKED`, whether a build of the whole settlement set makes that table, likewise.
EVERY_SET_ASKED = True


class SnapshotError(ValueError):
    """A snapshot that cannot be taken from a build directory, or read back from its own, with the binary's message saying why."""


@dataclass(frozen=True)
class Snapshot:
    """One snapshot directory that `load` has checked, or that `take` or `install` wrote and checked: every file the record names is there with the content it records, and the record's digest is its own."""

    directory: Path
    record: dict

    @property
    def digest(self) -> str:
        return str(self.record["digest"])

    @property
    def taken_at(self) -> str | None:
        return self.record.get("taken_at")

    @property
    def python(self) -> str | None:
        return self.record.get("python")

    @property
    def tables_stamp(self) -> str | None:
        return self.record.get("tables_stamp")

    @property
    def configs(self) -> tuple[str, ...]:
        return tuple(self.record.get("configs") or ())

    @property
    def windows(self) -> Path:
        """The directory holding every configuration's windows output, which `table.materialized_windows` reads as it reads a build's."""
        return self.directory / WINDOWS_DIR


def _record(value: object, command: str) -> dict:
    if not isinstance(value, dict) or value.get("format") not in READABLE_FORMATS:
        raise snapshot_exec.SnapshotAnswerError(
            f"{command} answered a record that is not an {' or '.join(READABLE_FORMATS)} record"
        )
    return value


def _installed(stdout: bytes, command: str, format_: str) -> Snapshot:
    """The snapshot a take or an install answered: its directory and its record."""
    answer = snapshot_exec.answer(stdout, command, frozenset({"format", "directory", "record"}), format_)
    if not isinstance(answer["directory"], str):
        raise snapshot_exec.SnapshotAnswerError(f"{command} answered no directory")
    return Snapshot(Path(answer["directory"]), _record(answer["record"], command))


def load(directory: Path, *, build: bool = True) -> Snapshot:
    """Check the snapshot in `directory` in the binary (`ams-sweep snapshot-load`): the record is in one of `READABLE_FORMATS`, every file it names is there and its content has the sha256 and length recorded, every configuration it lists has its three files and windows rows whose head records the `table_digest` and tables' stamp the record does, the font and the kern table are there, and the digest is the record's own. Raises `SnapshotError` naming what is wrong. With `build` unset the binary is not built, and must be current already (`snapshot_exec.run`), for a caller that must build nothing."""
    directory = Path(directory)
    try:
        ran = snapshot_exec.run(["snapshot-load", str(directory)], None, lifeline=False, build=build)
    except snapshot_exec.Refused as refusal:
        raise SnapshotError(str(refusal)) from None
    answer = snapshot_exec.answer(
        ran.stdout, "snapshot-load", frozenset({"format", "record"}), snapshot_exec.LOAD_ANSWER_FORMAT
    )
    return Snapshot(directory, _record(answer["record"], "snapshot-load"))


@dataclass(frozen=True)
class Current:
    """What the `current` file under a home names (`read_current`): `name`, the snapshot directory's name it holds, None when there is no file; and `directory`, that directory when it holds a record, None when there is no file or the name is dangling."""

    name: str | None
    directory: Path | None

    @property
    def prunes(self) -> bool:
        """Whether a take or an install over this `current` deletes the snapshot directories it does not keep: only when `current` names a snapshot that is there, which it keeps beside the new one."""
        return self.directory is not None

    @property
    def dangling(self) -> bool:
        """Whether `current` names a snapshot directory that is gone."""
        return self.name is not None and self.directory is None


# The characters `read_current` trims from either end of the file's text, and only these, as the binary's `current_snapshot` trims them.
_CURRENT_TRIMMED = " \t\r\n"


def read_current(home: Path = DEFAULT_HOME) -> Current:
    """What the `current` file under `home` names, as the module docstring says. Raises `SnapshotError`, with the message the binary gives for the same file, for a file that does not read, is not UTF-8, or holds no snapshot directory's name."""
    home = Path(home)
    path = home / CURRENT_NAME
    remedy = f"point it at a snapshot directory under {home} or delete it"
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return Current(None, None)
    except OSError:
        raise SnapshotError(f"{path} does not read; {remedy}") from None
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise SnapshotError(f"{path} is not UTF-8; {remedy}") from None
    name = text.strip(_CURRENT_TRIMMED)
    if not _SNAPSHOT_DIR.fullmatch(name):
        raise SnapshotError(
            f"{path} names no snapshot directory, which is twelve lowercase hex digits; {remedy}"
        )
    directory = home / name
    return Current(name, directory if (directory / RECORD_NAME).is_file() else None)


def current(home: Path = DEFAULT_HOME) -> Path | None:
    """The snapshot directory the `current` file under `home` names, or None when there is no such file or the name is dangling (`read_current`). Raises `SnapshotError` for a `current` that names nothing."""
    return read_current(home).directory


def taken_configs(tables_dir: Path) -> tuple[str, ...]:
    """The configurations a snapshot of the build in `tables_dir` covers: `SETTLED_CONFIGS`, and `EVERY_SET` last where the build has that table."""
    every = table.windows_head_path(Path(tables_dir), EVERY_SET).is_file()
    return (*SETTLED_CONFIGS, EVERY_SET) if every else SETTLED_CONFIGS


def lacks_every_set(tables_dir: Path) -> str | None:
    """Why no snapshot is taken of the build in `tables_dir`: builds make the table for every combination of the stylistic sets (`EVERY_SET_ASKED`) and this one lacks it, so a snapshot of it would leave every later review unable to compare a change that only a combination shows. None where the build has it."""
    if not EVERY_SET_ASKED or EVERY_SET in taken_configs(tables_dir):
        return None
    return (
        f"{tables_dir} has no {EVERY_SET} table, which every build makes, so a snapshot of it would leave what only "
        "two or more stylistic sets on together change unchecked; run `uv run python -m engine.pipeline.run_build`"
    )


def take(
    tables_dir: Path = BUILD_DIR,
    home: Path = DEFAULT_HOME,
    *,
    spec=None,
    repo_root: Path = REPO_ROOT,
    configs: Sequence[str] | None = None,
) -> Snapshot:
    """Take a snapshot of the build in `tables_dir` into `home` in the binary (`ams-sweep snapshot-take`, with a lifeline) and make it the current one. A build that lacks a table it should have made is refused when `configs` is None (`lacks_every_set`). Every configuration in `configs`, `taken_configs` when None, must have its settlement and join tables and a windows head that reads, every head must carry the same tables' stamp, each head's rules must be the settlement table's rules, input for input, and every part of its windows rows must be the one its head records; `Senior-Regular.otf` and `kern.tsv` must be there, and `current` under `home`, when there is one, must name a snapshot directory there. A refusal raises `SnapshotError` and leaves `home` as it was. `spec` spells the certificates out and defaults to the spec of the store under `repo_root` (`snapshot_exec.write_spec`), which must be the one the build was loaded from; one that does not load is a refusal.

    The files are written into a staging directory under `home` and renamed into place under the digest's first `DIGEST_NAME_LENGTH` hex digits, so a reader never sees a half-written snapshot; a directory already holding that digest is left as it is. `current` is then pointed at it, and, when `current` named a snapshot that is there, every other snapshot directory but that one is deleted (`Current.prunes`). Two takes into one home at once are kept apart by their staging directories, but two of one build can still refuse one of them, its rename meeting the other's directory: the accept's pass and store locks, not the take, rule that out.
    """
    tables_dir, home = Path(tables_dir), Path(home)
    if configs is None and (lacking := lacks_every_set(tables_dir)) is not None:
        raise SnapshotError(lacking)
    with tempfile.TemporaryDirectory(prefix="snapshot-take-spec-") as scratch:
        try:
            spec_path = snapshot_exec.write_spec(spec, repo_root, Path(scratch) / "spec.json")
            request = {
                "format": snapshot_exec.TAKE_REQUEST_FORMAT,
                "tables": str(tables_dir),
                "home": str(home),
                "spec": str(spec_path),
                "configs": list(taken_configs(tables_dir) if configs is None else configs),
                "source": _relative(tables_dir, repo_root),
                "python": platform.python_version(),
            }
            ran = snapshot_exec.run(
                ["snapshot-take", "-"], json.dumps(request).encode(), lifeline=True, say=_warn
            )
        except snapshot_exec.Refused as refusal:
            raise SnapshotError(str(refusal)) from None
    return _installed(ran.stdout, "snapshot-take", snapshot_exec.TAKE_ANSWER_FORMAT)


def _warn(line: str) -> None:
    """Print a line the binary says during a take or an install, an older snapshot directory the prune could not delete, to stderr."""
    print(line, file=sys.stderr, flush=True)


def install(directory: Path, home: Path = DEFAULT_HOME) -> Snapshot:
    """Move the snapshot in `directory`, which must read (`load`), into `home` under the first `DIGEST_NAME_LENGTH` hex digits of its digest by one rename, and make it current, in the binary (`ams-sweep snapshot-install`, with a lifeline): `current` is pointed at it, and every other snapshot directory but the one `current` named before is deleted, none when no snapshot is current or the one it names is gone (`Current.prunes`). A directory under `home` that already holds that digest is kept and `directory` is deleted; one under that name that does not read is replaced, and one that reads as another snapshot is refused; and `directory` itself, when it is the directory under `home` that holds it, is only made current. `directory` must be on the file system that holds `home`. Everything the binary checks runs before it moves anything, so a refusal raises `SnapshotError` and leaves `home` as it was, a `current` that names nothing among the refusals, but for a `current` that cannot be written once the snapshot is moved in, which leaves the snapshot in `home` and the one current before still current. An older directory the prune cannot delete is no refusal: the binary says so, and the line goes to stderr here (`_warn`)."""
    try:
        ran = snapshot_exec.run(
            ["snapshot-install", str(directory), str(home)], None, lifeline=True, say=_warn
        )
    except snapshot_exec.Refused as refusal:
        raise SnapshotError(str(refusal)) from None
    return _installed(ran.stdout, "snapshot-install", snapshot_exec.INSTALL_ANSWER_FORMAT)


def find(home: Path, digest: str) -> Snapshot | None:
    """The snapshot under `home` with the digest `digest`, kept there as the current or the previous one: the directory its digest names, when it loads (`load`) and its digest is `digest`, and None otherwise."""
    directory = Path(home) / digest[:DIGEST_NAME_LENGTH]
    if not (directory / RECORD_NAME).is_file():
        return None
    try:
        found = load(directory)
    except SnapshotError:
        return None
    return found if found.digest == digest else None


def make_current(found: Snapshot, home: Path = DEFAULT_HOME) -> None:
    """Point `current` under `home` at `found`, a snapshot directory there, keeping the one `current` named before and deleting older ones when it names one that is there (`Current.prunes`), as `take` does, in the binary (`install` of the directory in place). Raises `SnapshotError` as `install` does."""
    install(found.directory, home)


def pointer_record(snapshot: Snapshot) -> dict:
    """The tracked pointer's record for `snapshot`: the pointer's format, the snapshot's format, its digest, when it was taken and under which Python."""
    return {
        "format": POINTER_FORMAT,
        "snapshot_format": snapshot.record.get("format"),
        "digest": snapshot.digest,
        "taken_at": snapshot.taken_at,
        "python": snapshot.python,
    }


def write_pointer(snapshot: Snapshot, path: Path = POINTER_PATH) -> dict:
    """Write the pointer naming `snapshot` to `path` through a staging file renamed into place, and return its record."""
    record = pointer_record(snapshot)
    path = Path(path)
    staging = path.with_name(f".{path.name}.partial")
    staging.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    os.replace(staging, path)
    return record


def parse_pointer(text: str, name: str) -> dict:
    """Read a pointer's text, naming it `name` in a refusal: a record in `POINTER_FORMAT` whose `digest` is a sha256 hex digest. Raises `SnapshotError` for anything else."""
    try:
        record = json.loads(text)
    except ValueError as error:
        raise SnapshotError(f"{name} does not read: {error}") from None
    if not isinstance(record, dict) or record.get("format") != POINTER_FORMAT:
        raise SnapshotError(f"{name} is not an {POINTER_FORMAT} record")
    digest = record.get("digest")
    if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise SnapshotError(f"{name} names no snapshot digest")
    return record


def read_pointer(path: Path = POINTER_PATH) -> dict | None:
    """The pointer at `path` (`parse_pointer`), or None when there is no such file. Raises `SnapshotError` for one that does not read."""
    try:
        text = Path(path).read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except OSError as error:
        raise SnapshotError(f"{path} does not read: {error}") from None
    return parse_pointer(text, str(path))


def _git(repo_root: Path, *arguments: str) -> str | None:
    try:
        return subprocess.run(
            ["git", *arguments], cwd=repo_root, capture_output=True, text=True, check=True
        ).stdout
    except OSError, subprocess.CalledProcessError:
        return None


def last_pointer_commit(repo_root: Path = REPO_ROOT) -> str | None:
    """The full sha of the last commit that changed the pointer in `repo_root`, the commit the accepted snapshot stands for, or None outside a git tree or when no commit has changed it."""
    found = _git(repo_root, "log", "-1", "--format=%H", "--", POINTER_RELATIVE)
    if found is None:
        return None
    return found.strip() or None


def pointer_at(revision: str, repo_root: Path = REPO_ROOT) -> dict:
    """The pointer that `revision`, a commit or a tree, holds (`parse_pointer`). Raises `SnapshotError` when git cannot show it or it does not read."""
    shown = _git(repo_root, "show", f"{revision}:{POINTER_RELATIVE}")
    if shown is None:
        raise SnapshotError(f"{revision} holds no {POINTER_RELATIVE}")
    return parse_pointer(shown, f"{revision}:{POINTER_RELATIVE}")


def pointer_commit(digest: str, repo_root: Path = REPO_ROOT) -> str | None:
    """The commit the snapshot with `digest` stands for: the last commit that changed the pointer, when the pointer it holds names `digest`. None outside a git tree, when no commit has changed the pointer, and when the last one names another snapshot, as while the accept that wrote the pointer on disk is not committed."""
    commit = last_pointer_commit(repo_root)
    if commit is None:
        return None
    try:
        return commit if pointer_at(commit, repo_root).get("digest") == digest else None
    except SnapshotError:
        return None


def git_facts(repo_root: Path = REPO_ROOT) -> dict:
    """What git says of the tracked pointer under `repo_root`: the last commit that changed it (`last_pointer_commit`) and the digest the pointer at that commit names (`pointer_at`), each None when there is none or it does not read. The readiness check sends it to the sweep binary (`status.status_request`), and a retake's span line names its commit (`accept.accept_request`)."""
    commit = last_pointer_commit(Path(repo_root))
    digest = None
    if commit is not None:
        try:
            digest = pointer_at(commit, Path(repo_root)).get("digest")
        except SnapshotError:
            digest = None
    return {"commit": commit, "digest": digest if isinstance(digest, str) else None}


def reading(tables_dir: Path) -> AbstractContextManager[None]:
    """Hold the lock on the build directory as one of its readers (`build_lock.reading`) while the files of the build in `tables_dir` are read, so all of them are one run's. A build in any other directory has no lock: no run that takes one writes there."""
    if Path(tables_dir).resolve() != cycle_paths.BUILD_OUT.resolve():
        return nullcontext()
    return build_lock.reading(tables_dir)


def tables_stamp(tables_dir: Path, configs: Sequence[str] | None = None) -> str | None:
    """The tables' stamp of the build in `tables_dir`: the `inputs` stamp the windows head of each of `configs`, its `taken_configs` when None, records, or None when a head or the head file it records does not read (`table.read_head_line`), as after a table build that stopped once its kernel had started, when two disagree, or when it is the stamp of sources no fingerprint names (`table.UNNAMED_INPUTS`). The table-diff manifest copies it as its `tables` component, and the accept compares it with the corpus's."""
    stamps: set[object] = set()
    for config in taken_configs(tables_dir) if configs is None else configs:
        try:
            head, _line = table.read_head_line(Path(tables_dir), config)
        except OSError, ValueError:
            return None
        stamps.add(head.stamps.get(table.INPUTS_STAMP))
    found = stamps.pop() if len(stamps) == 1 else None
    return found if isinstance(found, str) and found != table.UNNAMED_INPUTS else None


def _relative(path: Path, repo_root: Path) -> str:
    try:
        return str(Path(path).resolve().relative_to(Path(repo_root).resolve()))
    except ValueError:
        return str(path)


def describe(snapshot: Snapshot) -> Iterator[str]:
    yield f"{snapshot.directory}"
    yield f"  digest     {snapshot.digest}"
    yield f"  taken_at   {snapshot.taken_at}"
    yield f"  python     {snapshot.python}"
    yield f"  configs    {', '.join(snapshot.configs)}"
    yield f"  tables     {snapshot.tables_stamp}"


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="engine.review.snapshot", description=(__doc__ or "").split("\n\n")[0]
    )
    commands = parser.add_subparsers(dest="command", required=True)
    taking = commands.add_parser("take", help="snapshot a build directory and make it the current snapshot")
    taking.add_argument("--tables", type=Path, default=BUILD_DIR, help="the build directory")
    taking.add_argument(
        "--home", type=Path, default=DEFAULT_HOME, help="where snapshots and the `current` file live"
    )
    showing = commands.add_parser("show", help="describe the current snapshot")
    showing.add_argument("--home", type=Path, default=DEFAULT_HOME)
    args = parser.parse_args(argv)
    try:
        if args.command == "take":
            from engine.review import settled_build

            other = programs.refusal("the take", REMADE_WITH_THE_DEFAULT)
            if other is not None:
                raise SnapshotError(other)
            with reading(args.tables):
                refusal = settled_build.refusal(args.tables)
                if refusal is not None:
                    raise SnapshotError(f"a snapshot would take the files of no one green build: {refusal}")
                snapshot = take(args.tables, args.home)
            print("\n".join(describe(snapshot)))
            return
        directory = current(args.home)
        if directory is None:
            raise SystemExit(
                f"{args.home} has no current snapshot; take one with `uv run python -m engine.review.snapshot take`"
            )
        print("\n".join(describe(load(directory))))
    except SnapshotError as error:
        raise SystemExit(str(error)) from None
    except (sweep_binary.SweepBuildError, sweep_binary.SweepRunError) as error:
        raise SystemExit(f"the sweep binary failed: {error}") from None


if __name__ == "__main__":
    main(sys.argv[1:])
