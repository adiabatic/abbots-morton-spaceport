"""Build `ams`, the one program the tools run, from the Blood packages under engine/, and say what it is built from.

`engine/tools/ams_program.py`, which every module that starts the program goes through, takes its binary, its relink lock, its sources and its build from here. The binary, its lock and the record beside it stand in `TARGET`, which git ignores, apart from the packages, whose directories hold sources.

`build` leaves the record beside the binary that `build_record` specifies, and while that matches compiles nothing and starts no compiler. A compile needs the Blood version that `engine/package.lock` pins (`pinned_version`), installed for the `blood` on the PATH or in `~/.blood/bin`; it never downloads a compiler. It does download the packages that lock pins where this machine lacks them (`_ensure_packages`), and the lock's hash decides what it takes. The program links HarfBuzz, whose source and library a build puts in place first (`blood_harfbuzz.ensure_package_source`).

The program's commands come in groups, one a package (`GROUPS`), and a key over what one group does leaves out the code the others run. `key_lines` gives the lines that keys over the program's code carry, and `reach_lines` the same over the part of it that some definitions reach, by the compiler's answer (`reached_sources`).

The module imports only the standard library and leaves of `engine/tools`, so the root conftest can import the modules that use it.
"""

from __future__ import annotations

import contextlib
import fcntl
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Callable, Iterable, Iterator, Mapping
from pathlib import Path

from engine.tools import blood_harfbuzz, build_record, harfbuzz_source

REPO_ROOT = Path(__file__).resolve().parents[2]
WORKSPACE = Path("engine")
TARGET = WORKSPACE / "blood-target"
# The name of the program, and of its binary under `TARGET`.
PROGRAM = "ams"
# Held through every compile (`store_lock`), since the packages' builds share the workspace's store and the HarfBuzz tree and library.
STORE_LOCK_NAME = ".build.lock"
LOCK_FILE = WORKSPACE / "package.lock"
WORKSPACE_FILES = (WORKSPACE / "workspace.blood", LOCK_FILE)
# The label of the line that names the compiler version in a key, a stamp or a green record (`key_lines`), and of the field that names it in a record of measurements.
VERSION_LABEL = "blood"
# How many workers a compile runs, unless the environment states a number: a compile often runs beside other work.
BUILD_WORKERS = 2
# How long, in seconds, the download of the pinned packages may take.
FETCH_TIMEOUT = 600
# The variable that says which of the installed versions a `blood` runs as.
TOOLCHAIN_ENV = "BLOOD_TOOLCHAIN"
WORKER_VARIABLES = ("BLOOD_JOBS", "BLOOD_THREADS")
# Where Blood's installer puts the command under the home directory, for a process whose PATH lacks it.
INSTALLED = Path(".blood") / "bin" / "blood"
INSTALL_PAGE = "https://github.com/anomalyco/blood"
# What names a file that Blood compiles for `blood test` alone.
TEST_SUFFIX = "_tests.blood"
# The files that hold a manifest, which the keys read whole, comments included.
MANIFEST_NAMES = frozenset({"package.blood", "workspace.blood"})
# What the reader of a Blood source stops at (`_without_comments`): a comment, the opening of a string, a character literal, or a quote that begins none, and inside a string's hole a brace as well.
_TOKENS = r"""//[^\n]*|(?<![\w.#])r(?P<hashes>#*)"|\"{3}|"|'(?:\\.|[^'\\\n])[^'\n]*'|'"""
_IN_CODE = re.compile(_TOKENS)
_IN_HOLE = re.compile(rf"{_TOKENS}|[{{}}]")
_BYTES_PREFIX = re.compile(r"(?<![\w.#])[bc]")
_IN_BYTES = re.compile(r'\\.|"', re.DOTALL)
_IN_STRING = re.compile(r'\\.|\$\$|\$\{|"', re.DOTALL)
_IN_BLOCK_STRING = re.compile(r'\\.|\$\$|\$\{|"{3}', re.DOTALL)


class BloodError(RuntimeError):
    """A Blood program cannot be built here: the compiler is missing or of another version, or the packages the lock pins or the HarfBuzz library are not at hand. The message is one line."""


# The definition `ams` starts at.
ENTRY = "ams.main"
# The package that holds it, and picks the group of commands a command line names.
MAIN_PACKAGE = "ams-blood"
# The packages under engine/ whose code each group of the program's commands runs, by the word that names the group on a command line, `build` for the commands that no word goes before. The one binary is compiled from all of them (`PACKAGES`), and a key over one group's code leaves the others' out (`key_lines`).
GROUPS = {
    "spec": (MAIN_PACKAGE, "kernel-blood", "spec-blood"),
    "kernel": (MAIN_PACKAGE, "kernel-blood"),
    "sweep": (MAIN_PACKAGE, "kernel-blood", "sweep-blood"),
    "build": (MAIN_PACKAGE, "build-blood", "kernel-blood", "spec-blood", "sweep-blood"),
}
PACKAGES = GROUPS["build"]


def binary() -> Path:
    """Where the program stands."""
    return REPO_ROOT / TARGET / PROGRAM


def relink_lock() -> Path:
    """The program's relink lock."""
    return REPO_ROOT / TARGET / f".{PROGRAM}-relink.lock"


def _package_sources(home: Path) -> list[Path]:
    """Every Blood source and manifest under the package directory `home` that a build compiles, sorted. The directories left out are the compiler's stores and the HarfBuzz source, which the pin names (`_harfbuzz_line`). The compiler reads a Blood source that stands beside the HarfBuzz one, so it counts."""
    vendored = home.parents[1] / blood_harfbuzz.PACKAGE_HOME / "src"
    found: list[Path] = []
    for directory, below, files in os.walk(home):
        below[:] = [name for name in below if not name.startswith(".") and Path(directory) / name != vendored]
        found += [
            Path(directory) / name
            for name in files
            if name.endswith(".blood") and not name.endswith(TEST_SUFFIX)
        ]
    return sorted(found)


def _sources_of(root: Path, packages: Iterable[str]) -> list[Path]:
    return [root / name for name in WORKSPACE_FILES] + [
        path for package in packages for path in _package_sources(root / WORKSPACE / package)
    ]


def _harfbuzz_line(root: Path) -> str:
    """The line that names the HarfBuzz library the program links, by the pin in `uv.lock` and the command that compiles it (`blood_harfbuzz.recipe_digest`)."""
    label = blood_harfbuzz.PACKAGE_HOME.as_posix()
    try:
        pin = harfbuzz_source.locked_pin(root / "uv.lock")
    except harfbuzz_source.HarfBuzzSourceError:
        return f"{label}\tunpinned"
    return f"{label}\t{pin.version} {pin.sha256} {blood_harfbuzz.recipe_digest()}"


def source_paths(root: Path, group: str = "build") -> list[Path]:
    """The files under `root` that the program is built from, or the part of them that a group of its commands runs: the workspace's manifest and lock, which pins the compiler, and the packages' manifests and sources, tests aside."""
    return _sources_of(root, GROUPS[group])


def _string_end(text: str, at: int, tokens: re.Pattern[str]) -> int | None:
    """Where the string whose content begins at `at` ends, past its closing quotes, or None when it does not. `tokens` finds what its form gives a meaning: an escape, a dollar written `$$`, a hole, the closing quotes."""
    while found := tokens.search(text, at):
        if found[0] == "${":
            end = _hole_end(text, found.end())
            if end is None:
                return None
            at = end
        elif found[0].startswith('"'):
            return found.end()
        else:
            at = found.end()
    return None


def _hole_end(text: str, at: int) -> int | None:
    """Where the `${...}` whose expression begins at `at` ends, past its brace, or None when it does not, or holds a comment, which Blood refuses there."""
    depth = 0
    while found := _IN_HOLE.search(text, at):
        if found[0] == "{":
            depth += 1
            at = found.end()
        elif found[0] == "}":
            if depth == 0:
                return found.end()
            depth -= 1
            at = found.end()
        elif found[0].startswith("//") or (end := _literal_end(text, found)) is None:
            return None
        else:
            at = end
    return None


def _literal_end(text: str, opened: re.Match[str]) -> int | None:
    """Where the string or character literal that `opened` begins ends, or None for one this does not read: one without an end, or a string behind a name, whose interpolator says what its text means."""
    if opened[0].startswith("'"):
        return opened.end() if len(opened[0]) > 1 else None
    if opened["hashes"] is not None:
        closing = f'"{opened["hashes"]}'
        end = text.find(closing, opened.end())
        return None if end < 0 else end + len(closing)
    before = opened.start() - 1
    if before >= 0 and (text[before].isalnum() or text[before] in "_.#"):
        if len(opened[0]) > 1 or not _BYTES_PREFIX.match(text, before):
            return None
        return _string_end(text, opened.end(), _IN_BYTES)
    return _string_end(text, opened.end(), _IN_STRING if len(opened[0]) == 1 else _IN_BLOCK_STRING)


def _without_comments(text: str) -> str | None:
    """A Blood source without its whole-line `//` and `///` comments, or None for one this does not read with confidence. A trailing comment stays with its line. Every form of a Blood string runs over line ends, so the source is read from its start, literal by literal, and a line inside a string stays whatever it begins with. A carriage return ends a line in Blood too, and the compiler skips a first line that starts with `#!`, so a source with either is not read. This assumes that no derive the packages name takes the text of a `///` comment, as `cli.Command` does for a program's help. Turning a `//` into a `///` where a doc comment may not stand stops a source compiling without moving the keys."""
    if "\r" in text or text.startswith("#!"):
        return None
    kept: list[str] = []
    start = at = 0
    while found := _IN_CODE.search(text, at):
        if not found[0].startswith("//"):
            end = _literal_end(text, found)
            if end is None:
                return None
            at = end
            continue
        at = min(found.end() + 1, len(text))
        line = text.rfind("\n", 0, found.start()) + 1
        if not text[line : found.start()].strip(" \t"):
            kept.append(text[start:line])
            start = at
    return "".join((*kept, text[start:]))


_CODE_DIGESTS: dict[str, str] = {}


def _code_digest(path: Path) -> str:
    """The digest of the file at `path` as the keys read it: a Blood source without its whole-line comments (`_without_comments`), and any other file, a manifest among them, by its bytes, as is a source that is not read with confidence. Kept for the process by the digest of the bytes, as `fingerprint.code_file_digest` keeps its own."""
    if path.suffix != ".blood" or path.name in MANIFEST_NAMES:
        return build_record.file_digest(path)
    try:
        raw = path.read_bytes()
    except OSError:
        return "-"
    whole = hashlib.sha256(raw).hexdigest()
    digest = _CODE_DIGESTS.get(whole)
    if digest is None:
        try:
            code = _without_comments(raw.decode())
        except UnicodeDecodeError:
            code = None
        digest = whole if code is None else hashlib.sha256(code.encode()).hexdigest()
        _CODE_DIGESTS[whole] = digest
    return digest


def _code_lines(root: Path, paths: Iterable[Path]) -> list[str]:
    """The `label\\tdigest` line of each of `paths`, each digest from `_code_digest`."""
    return [f"{path.relative_to(root).as_posix()}\t{_code_digest(path)}" for path in paths]


def _arguments(output: str) -> list[str]:
    """What the compiler is given to build the program at `output`."""
    return ["build", ENTRY, "-o", output]


def sources_digest(root: Path) -> str:
    """The digest of what the program is built from: `source_paths`, the HarfBuzz line (`_harfbuzz_line`), and the compiler's arguments."""
    arguments = f"arguments\t{' '.join(_arguments(PROGRAM))}"
    return build_record.digest(root, source_paths(root), extra=(_harfbuzz_line(root), arguments))


def code_digest(root: Path) -> str:
    """The digest of the lines a key over the whole program carries (`key_lines`): `sources_digest` without the sources' whole-line comments and the compiler's arguments. It is what `build_record.same_code` compares, and the program's code in the stamps of a build."""
    return _lines_digest(key_lines(root))


def _lines_digest(lines: Iterable[str]) -> str:
    return build_record.digest(REPO_ROOT, (), extra=lines)


# The definitions of `ams` whose reach decides what a table build leaves in its directory (`driver_digest`): `build_telling`, which builds the table or re-stamps the one on disk (the `table-build` part in engine/perf/faults.yaml); `build_tables_command`, which reads a table build's request and the spec dump, runs one, and writes the table-reuse record (`--settle`); and `parse_run_request`, which reads `ams run`'s request, its `tables` section among it.
TABLE_DRIVER_ENTRIES = (
    "ams_build.build_telling",
    "ams_build.build_tables_command",
    "ams_build.parse_run_request",
)
# The definitions of `ams` whose own file the digest covers without what they reach, which is the whole build: the program's entry, which provides the services the table build runs under; `run`, which hands the command line on and reports a failure; `dispatch`, which picks the command; and the path of `ams run` from its request to `build_telling`, which `ams build` joins at `run_stages`. The code before that of `ams build`, which reads the checkout, makes the request, runs the gates and makes the font again on its own, is left out: what it decides of a table is the spec dump, a line of the key by itself, and the rest of the request, the stamp, the widths, the limits and the paths, changes none.
TABLE_DRIVER_HOMES = (
    "ams.main",
    "ams_build.run",
    "ams_build.dispatch",
    "ams_build.run_command",
    "ams_build.run_whole_build",
    "ams_build.run_stages",
    "ams_build.run_branches",
)


def driver_digest(root: Path) -> str:
    """The digest of the code that makes the tables (`reach_lines`): the sources that `TABLE_DRIVER_ENTRIES` reach and that define `TABLE_DRIVER_HOMES`, every source of the kernel's packages, the manifests of every package, the workspace's files, the compiler version and the HarfBuzz line. Where the compiler cannot say what the entries reach, it covers all of the program's code. Code the entries do not reach is left out, and none of it writes a table's files: the font's compile, its read-back and the review code run once the tables are made, over them or the font made from them, and the spec loader decides what goes into a table only through the spec dump, which the table-reuse key hashes by itself (`BuildStamps.reuse_lines` in `engine/build-blood/build_stamps.blood`). A home's own file counts and not what it reaches, so an edit to a file the entries do not reach moves nothing here even where a home's code leads to it. engine/test_blood_code_closure.py holds what the homes name directly outside the files hashed to a list of code that writes no table file; what that code reaches in turn is not held."""
    return _lines_digest(reach_lines(root, TABLE_DRIVER_ENTRIES, TABLE_DRIVER_HOMES, whole=("kernel",)))


def record_facts(root: Path) -> dict[str, str]:
    """What the program's record says of its code beside its sources (`build_record.record_text`), and by which reading of them: the digest of this module, whose rules decide the others."""
    return {
        "reader": _reader_digest(),
        "code": code_digest(root),
        "driver": driver_digest(root),
        "kernel": _lines_digest(key_lines(root, "kernel")),
    }


def key_lines(root: Path, *groups: str) -> list[str]:
    """The `label\\tdigest` lines that a key, stamp or green record over the program's code, or over what some groups of its commands run, carries: the compiler version the workspace's lock pins (`compiler_version`), the workspace's own files, each source of the packages whose code the commands of `groups` run, without its whole-line comments (`_code_lines`), and the HarfBuzz line (`_harfbuzz_line`). Without `groups` they cover every package, which most keys take: that costs a run after an edit to code the key does not cover, and leaves no list to go stale. A key over part of the code carries `reach_lines` instead, as the table driver's digest (`driver_digest`) and the sweeps' keys (`skip_keys.deep_sweep_skip_lines`) do."""
    root = Path(root)
    packages = sorted({package for group in groups for package in GROUPS[group]}) or PACKAGES
    return [
        f"{VERSION_LABEL}\t{compiler_version(root)}",
        *_code_lines(root, _sources_of(root, packages)),
        _harfbuzz_line(root),
    ]


def reach_lines(
    root: Path, entries: Iterable[str], homes: Iterable[str] = (), whole: Iterable[str] = ()
) -> list[str]:
    """The lines of `key_lines` over part of the program's code: the compiler version, the workspace's own files, every package's manifest, every source of the packages of the groups `whole`, the sources `reached_sources` gives for the definitions `entries` and `homes`, and the HarfBuzz line (`_harfbuzz_line`). Where the compiler cannot say what `entries` reach, they are `key_lines(root)`, over every package, so a key built from them moves rather than miss a source."""
    root = Path(root)
    entries = tuple(entries)
    reached = reached_sources(root, entries, homes)
    if reached is None:
        if root.resolve() == REPO_ROOT.resolve() and entries not in _FELL_BACK:
            _FELL_BACK.add(entries)
            print(
                f"the compiler could not say what {', '.join(entries)} reach, so the key over them covers all of the program's code",
                file=sys.stderr,
                flush=True,
            )
        return key_lines(root)
    manifests = [root / WORKSPACE / package / "package.blood" for package in PACKAGES]
    every = [path for group in whole for path in _sources_of(root, GROUPS[group])]
    paths = sorted({*manifests, *every, *reached} - {root / path for path in WORKSPACE_FILES})
    return [
        f"{VERSION_LABEL}\t{compiler_version(root)}",
        *_code_lines(root, [root / path for path in WORKSPACE_FILES]),
        *_code_lines(root, paths),
        _harfbuzz_line(root),
    ]


# Where `reached_sources` keeps the compiler's answers, by what they were asked over, so that a build over sources it has asked about starts no compiler.
REACH_FILE = TARGET / "reach.json"
# The format of `REACH_FILE`. A kept answer is taken by its key, which hashes this module's source, so that an edit to how `_ask_reach` reads the compiler sets every kept answer aside, and by the check that it names only files the keys hash. A change to the file's layout comes with a new format here.
REACH_FORMAT = "ams-blood-reach/1"
# How many answers the file keeps, the newest first.
REACH_KEPT = 8
# How long, in seconds, each question to the compiler may take.
REACH_TIMEOUT = 300
# This process's answers, by key, which a tree with the same sources shares.
_REACHES: dict[str, tuple[str, ...]] = {}
# The trees and keys for which the compiler could not say in this process, so that it asks once over the same sources there.
_UNANSWERED: set[tuple[Path, str]] = set()
# The entries `reach_lines` has said, in this process, it took every package's code for.
_FELL_BACK: set[tuple[str, ...]] = set()


def reached_sources(root: Path, entries: Iterable[str], homes: Iterable[str] = ()) -> list[Path] | None:
    """The non-test sources under `root` that the definitions `entries` reach, as `blood map` and `blood lint --dead` with those entries answer (`engine/test_blood_code_closure.py` reads them the same way), sorted: every source that defines a definition they reach, every source that holds a trait impl whose type or trait they reach (by its name, as the impl's namespace defines it, or else as any package does), since the compiler counts every impl as reached, and the source that defines each of `homes`, without what that reaches. None when the compiler cannot say: `root` is another tree than this checkout and no answer is kept for its sources, there is no compiler of the pinned version, a package holds a source below its top level, an answer does not read, names no entry or names a file the keys do not hash, or a source moved while it answered. A process asks the compiler once over the same sources of one tree, whatever it answers.

    An answer is kept in `REACH_FILE` under the digest of `key_lines` over every package, the definitions asked about and this module's source, and the compiler is asked again once a source, a manifest, the workspace's files, the compiler version, the HarfBuzz line or this module moves, or the file does not hold the answer. A kept answer that names a file the keys do not hash is not taken.
    """
    root = Path(root)
    entries, homes = tuple(entries), tuple(homes)
    key = _reach_key(root, entries, homes)
    files = _REACHES.get(key)
    if files is None:
        if (root.resolve(), key) in _UNANSWERED:
            return None
        files = _kept_reach(root, key)
        if files is None:
            files = _ask_reach(root, entries, homes)
            if files is None or _reach_key(root, entries, homes) != key:
                _UNANSWERED.add((root.resolve(), key))
                return None
            _keep_reach(root, key, files)
        _REACHES[key] = files
    return [root / WORKSPACE / name for name in files]


def _reach_key(root: Path, entries: tuple[str, ...], homes: tuple[str, ...]) -> str:
    lines = [
        *key_lines(root),
        f"entries\t{' '.join(entries)}",
        f"homes\t{' '.join(homes)}",
        f"reader\t{_reader_digest()}",
    ]
    return hashlib.sha256("\n".join(lines).encode()).hexdigest()


def _reader_digest() -> str:
    """The SHA-256 of this module's source, streamed as `fingerprint.file_sha256` does, which this module cannot import."""
    with open(__file__, "rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def _read_reaches(root: Path) -> dict[str, list[str]]:
    """The answers `REACH_FILE` keeps, none where it does not read as a record of them."""
    try:
        record = json.loads((root / REACH_FILE).read_text(encoding="utf-8"))
    except OSError, ValueError:
        return {}
    if not isinstance(record, dict) or record.get("format") != REACH_FORMAT:
        return {}
    answers = record.get("answers")
    if not isinstance(answers, dict):
        return {}
    return {
        key: files
        for key, files in answers.items()
        if isinstance(files, list) and files and all(isinstance(name, str) for name in files)
    }


def _hashed_names(root: Path) -> set[str]:
    """The sources the keys hash, as paths under the workspace."""
    return {path.relative_to(root / WORKSPACE).as_posix() for path in _sources_of(root, PACKAGES)}


def _kept_reach(root: Path, key: str) -> tuple[str, ...] | None:
    """The answer `REACH_FILE` keeps under `key`, None where it keeps none or one that names a file the keys do not hash."""
    files = _read_reaches(root).get(key)
    return None if files is None or not set(files) <= _hashed_names(root) else tuple(files)


def _keep_reach(root: Path, key: str, files: tuple[str, ...]) -> None:
    """Put the answer under `key` first in `REACH_FILE`, beside the newest of the others, replacing the file whole. A file that cannot be written leaves the answer to be asked again."""
    kept = {key: list(files)}
    for other, named in _read_reaches(root).items():
        if len(kept) < REACH_KEPT:
            kept.setdefault(other, named)
    path = root / REACH_FILE
    staged = path.with_name(f".{path.name}.{os.getpid()}.new")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        staged.write_text(json.dumps({"format": REACH_FORMAT, "answers": kept}) + "\n", encoding="utf-8")
        staged.replace(path)
    except OSError:
        staged.unlink(missing_ok=True)


def _compiler_answer(command: str, root: Path, *arguments: str) -> object:
    """What the compiler answers in JSON, whatever its exit status, which a lint's findings make nonzero. Raises `ValueError` for an answer that is not JSON."""
    finished = subprocess.run(
        [command, "--json", *arguments],
        cwd=root / WORKSPACE,
        env=build_environment(os.environ, pinned_version(root)),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        errors="replace",
        timeout=REACH_TIMEOUT,
        check=False,
    )
    return json.loads(finished.stdout)


def _named_items(value: object, *fields: str) -> list[tuple[str, ...]] | None:
    """The text of `fields` in each item of the list `value`, or None where it is not a list of maps holding them as texts."""
    if not isinstance(value, list):
        return None
    out: list[tuple[str, ...]] = []
    for item in value:
        texts = tuple(item.get(field) for field in fields) if isinstance(item, dict) else ()
        if len(texts) != len(fields) or not all(isinstance(text, str) for text in texts):
            return None
        out.append(tuple(str(text) for text in texts))
    return out


def _ask_reach(root: Path, entries: tuple[str, ...], homes: tuple[str, ...]) -> tuple[str, ...] | None:
    """The answer `reached_sources` keeps, as paths under the workspace, from the compiler, which reads and writes the store, so the store's lock is held. None where it cannot say, over any tree but this checkout, whose store and packages its builds use (`build`), and where a package holds a source below its top level, which the compiler is asked about only at the top level of each package."""
    if root.resolve() != REPO_ROOT.resolve():
        return None
    if any(name.count("/") > 1 for name in _hashed_names(root)):
        return None
    try:
        command = find_compiler(root)
        with store_lock(root):
            _ensure_packages(command, root)
            listed = _compiler_answer(
                command, root, "map", *(f"{package}/*.blood" for package in PACKAGES), "--names", "--all"
            )
            linted = _compiler_answer(
                command, root, "lint", "--dead", *(f"--entry={entry}" for entry in entries)
            )
    except BloodError, OSError, ValueError, subprocess.TimeoutExpired:
        return None
    found = _named_items(listed, "name", "kind", "file")
    dead = linted.get("dead") if isinstance(linted, dict) else None
    lists = [dead.get(kind) for kind in ("dead", "test_only")] if isinstance(dead, dict) else []
    unread = [_named_items(items, "name") for items in lists]
    if found is None or len(unread) != 2 or None in unread:
        return None
    unreached = {item[0] for items in unread if items is not None for item in items}
    sources = [(name, kind, file) for name, kind, file in found if not file.endswith(TEST_SUFFIX)]
    definitions = {name: file for name, kind, file in sources if kind not in ("test", "impl")}
    if not entries or not set(entries) | set(homes) <= set(definitions) or not unreached:
        return None
    if not unreached.isdisjoint(entries):
        return None
    reached = set(definitions) - unreached
    bare = {name.rsplit(".", 1)[-1] for name in reached}

    def is_reached(space: str, named: str) -> bool:
        """Whether the definition an impl's name names is reached: the one of the impl's namespace where there is one, else any of that name."""
        return f"{space}.{named}" in reached if f"{space}.{named}" in definitions else named in bare

    files = {definitions[name] for name in (*reached, *homes)}
    for name, kind, file in sources:
        if kind == "impl":
            space, _, impl = name.rpartition(".")
            trait, of, held = impl.partition("_for_")
            if not of or is_reached(space, trait) or is_reached(space, held):
                files.add(file)
    return tuple(sorted(files)) if files <= _hashed_names(root) else None


def labels(files: Iterable[str], group: str) -> frozenset[str]:
    """Which labels of a green record's `files` name what the commands of `group` run: the compiler-version label, the workspace's own files, and every file of the packages the group's code is in (`GROUPS`) but their `*_tests.blood` files, which a build leaves out, their fixtures among them, since a test that names one hands the program a file it may not read itself. A record's `files` name the sources by path and never the comment-stripped lines of `key_lines`, so an edit to a comment counts. A test that runs these commands depends on the group's own packages alone, though the binary is compiled from all of them: an edit to another package makes another binary and changes nothing these commands do."""
    homes = tuple(f"{(WORKSPACE / package).as_posix()}/" for package in GROUPS[group])
    named = {VERSION_LABEL, *(path.as_posix() for path in WORKSPACE_FILES)}
    return frozenset(
        label
        for label in files
        if label in named or (label.startswith(homes) and not label.endswith(TEST_SUFFIX))
    )


def compiler_version(root: Path) -> str:
    """The compiler version `root`'s lock pins, as the keys name it: `unpinned` where the lock pins none."""
    try:
        return pinned_version(root)
    except BloodError:
        return "unpinned"


def pinned_version(root: Path) -> str:
    """The Blood version `engine/package.lock` pins: the release its packages from Blood's own repository are locked to, which is the release of the compiler that wrote the lock."""
    path = root / LOCK_FILE
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise BloodError(f"{path} does not read: {error}") from None
    return locked_version(text, str(path))


def locked_version(text: str, name: str) -> str:
    """The Blood version the lock whose text is `text` pins (`pinned_version`); `name` is what an error calls the lock."""
    versions = {
        ref
        for url, ref in re.findall(r'url: "([^"]*)"[^}]*?ref: "refs/tags/v([^"]+)"', text)
        if url.endswith("/blood.git")
    }
    if len(versions) != 1:
        raise BloodError(f"{name} pins no one Blood release")
    return versions.pop()


def build_environment(environ: Mapping[str, str], pinned: str | None = None) -> dict[str, str]:
    """The environment a compile runs in: `environ` with the workers capped at `BUILD_WORKERS` unless it states a number, without another project's store, with the download of a compiler switched off, and with `pinned`, when it is given, as the version that runs unless `environ` names one, so another project's default toolchain does not stop the build."""
    environment = {key: value for key, value in environ.items() if key != "BLOOD_DB"}
    for name in WORKER_VARIABLES:
        environment.setdefault(name, str(BUILD_WORKERS))
    environment["BLOOD_TOOLCHAIN_AUTO"] = "0"
    if pinned is not None:
        environment.setdefault(TOOLCHAIN_ENV, pinned)
    return environment


def find_compiler(root: Path, environ: Mapping[str, str] | None = None) -> str:
    """The `blood` command to build with, checked to be of the version `root`'s lock pins. Raises `BloodError` when there is none, or it is another. A `blood` that has the pinned version installed beside its default one runs the pinned one (`build_environment`)."""
    environ = os.environ if environ is None else environ
    pinned = pinned_version(root)
    command = shutil.which("blood", path=environ.get("PATH", ""))
    if command is None and (home := environ.get("HOME")):
        command = shutil.which(str(Path(home) / INSTALLED))
    if command is None:
        raise BloodError(f"no blood on PATH or at ~/{INSTALLED}: install Blood {pinned} ({INSTALL_PAGE})")
    try:
        ran = subprocess.run(
            [command, "--version"],
            cwd=root / WORKSPACE,
            env=build_environment(environ, pinned),
            capture_output=True,
            text=True,
            errors="replace",
            timeout=60,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise BloodError(f"{command} does not say its version: {error}") from None
    found = re.match(r"blood (\d\S*)", ran.stdout)
    if found is not None and found[1] == pinned:
        return command
    remedy = f"run `{command} toolchain install {pinned}`"
    if (stated := environ.get(TOOLCHAIN_ENV, pinned)) != pinned:
        remedy = f"unset {TOOLCHAIN_ENV}, which names {stated}"
    if found is None:
        said = " ".join(f"{ran.stdout} {ran.stderr}".split()) or f"nothing, and exits {ran.returncode}"
        raise BloodError(
            f"{command} does not run as Blood {pinned}, which {LOCK_FILE} pins (it says: {said}): {remedy}"
        )
    raise BloodError(f"{command} is Blood {found[1]}, and {LOCK_FILE} pins {pinned}: {remedy}")


def _ensure_packages(command: str, root: Path) -> None:
    """Have `command` download the packages `root`'s lock pins when this machine does not hold them, with one line on stderr that says so, and raise `BloodError` when it cannot. `blood pkg fetch --offline` answers whether it holds them, by the lock's hash, in a few milliseconds and without the network. The caller holds the store lock."""

    def fetch(*flags: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [command, "pkg", "fetch", *flags],
            cwd=root / WORKSPACE,
            env=build_environment(os.environ, pinned_version(root)),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            errors="replace",
            timeout=FETCH_TIMEOUT,
        )

    try:
        if fetch("--offline").returncode == 0:
            return
        print(f"downloading the Blood packages that {LOCK_FILE} pins", file=sys.stderr, flush=True)
        fetched = fetch()
        failure = None if fetched.returncode == 0 else " ".join(fetched.stdout.split()) or "it says nothing"
    except (OSError, subprocess.TimeoutExpired) as error:
        failure = str(error)
    if failure is not None:
        raise BloodError(
            f"this machine lacks the packages that {LOCK_FILE} pins, and `{command} pkg fetch` did not get them ({failure}): try again with a network connection"
        )


@contextlib.contextmanager
def store_lock(root: Path) -> Iterator[None]:
    """Hold the lock of `root`'s workspace store: one compile at a time, and none while the HarfBuzz tree and library are put in place."""
    path = root / TARGET / STORE_LOCK_NAME
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield


def _write_record(binary: Path, record: Path, sources: str, facts: Mapping[str, str], linker: str) -> None:
    """Put the record of `binary` in place whole, since a program that runs meanwhile reads it."""
    staged = record.with_name(f"{record.name}.{os.getpid()}.new")
    staged.write_text(build_record.record_text(binary, sources, **facts, compiler=linker), encoding="utf-8")
    staged.replace(record)


def build(
    *,
    binary: Path,
    record: Path,
    sources: Callable[[], str],
    paths: Callable[[], Iterable[Path]],
    first_run: Callable[[], None],
    capture: bool,
    timeout: float,
    facts: Callable[[], Mapping[str, str]] = dict,
) -> subprocess.CompletedProcess:
    """Build the program at `binary` and return the compiler's result, the failed one when it fails, with all it wrote on `stderr`. The caller holds the relink lock exclusively. `record` is the binary's record (`build_record.record_path`), `sources` the digest of what the program is built from, `facts` what else the record says of them (`record_facts`), and `paths` the files a build watches for an edit while it compiles; `first_run` runs the new binary to its exit before the record vouches for it. With `capture` false the compiler writes to this process's stdout and stderr; with it, its output is held, and a line on stderr says that a compile begins.

    A binary its record vouches for is left alone, and no compiler starts. Where an edit to this module has changed how the sources are read since, the record is written again with `facts` as they are, because the program stamps a build by its record, and a stamp that no reader of the sources works out would leave every build stale. Otherwise the compiler writes the new one beside its place, under a name with this process's id, and it is renamed there, so a failed or stopped build leaves none half-written, and a compiler that outlives a killed build writes nothing a later one takes; what such a compiler left is deleted. The record, removed before the compile, is written after the binary's first run, and names the C compiler the build linked with. A compile the sources moved under is made again. Raises `BloodError` where the program cannot be built here, `build_record.SourcesMovedError` after `build_record.ATTEMPTS` compiles and `build_record.NoBinaryError` when the compiler left no binary.
    """
    for _attempt in range(build_record.ATTEMPTS):
        held = build_record.signature(paths())
        built_from = sources()
        linker = build_record.compiler(binary, record)
        if linker is not None and build_record.current(binary, record, built_from):
            if not build_record.names(binary, record, "reader", _reader_digest()):
                _write_record(binary, record, built_from, facts(), linker)
            return subprocess.CompletedProcess([], 0, b"", b"")
        command = find_compiler(REPO_ROOT)
        if capture:
            print(f"compiling {PROGRAM} in release mode", file=sys.stderr, flush=True)
        binary.parent.mkdir(parents=True, exist_ok=True)
        record.unlink(missing_ok=True)
        for left in binary.parent.glob(f".{binary.name}.*new"):
            left.unlink(missing_ok=True)
        staged = binary.with_name(f".{binary.name}.{os.getpid()}.new")
        arguments = [command, *_arguments(str(staged))]
        with store_lock(REPO_ROOT):
            _ensure_packages(command, REPO_ROOT)
            try:
                blood_harfbuzz.ensure_package_source(REPO_ROOT)
                linker = blood_harfbuzz.compiler_digest(REPO_ROOT)
            except (harfbuzz_source.HarfBuzzSourceError, OSError) as error:
                raise BloodError(f"its HarfBuzz library is not available: {error}") from None
            finished = subprocess.run(
                arguments,
                cwd=REPO_ROOT / WORKSPACE,
                env=build_environment(os.environ, pinned_version(REPO_ROOT)),
                stdout=subprocess.PIPE if capture else None,
                stderr=subprocess.STDOUT if capture else None,
                timeout=timeout,
            )
        if finished.returncode != 0:
            return subprocess.CompletedProcess(arguments, finished.returncode, b"", finished.stdout or b"")
        if not staged.is_file():
            raise build_record.NoBinaryError(f"blood left no binary at {staged}")
        named = facts()
        if build_record.signature(paths()) != held:
            continue
        staged.replace(binary)
        first_run()
        _write_record(binary, record, built_from, named, linker)
        return subprocess.CompletedProcess(arguments, 0, b"", b"")
    raise build_record.SourcesMovedError(
        f"the program's sources changed during each of {build_record.ATTEMPTS} builds"
    )
