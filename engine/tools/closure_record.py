"""The helpers `engine/conftest.py` uses to record the contracts lane's per-test input closures: classifying a read, judging a spawned child, reading a selection file, and writing the sidecar. `engine.tools.contracts_closure` holds the static import walk, the selection, and the merge, and re-exports every name here.

This module imports nothing from the repo, so that `engine/conftest.py`, which imports it, keeps a small static import closure; `engine.tools.cycle_paths` says why that closure matters, and `TestTheConftestsStayLeaves` in engine/test_contracts_closure.py checks the conftests' imports.
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path

SIDECAR_FORMAT = "ams-contracts-closures/5"
# The marker of a green record's `closures` whose `index` maps each test id to an index into its `entries` table (`pack_tests`). The record's own `format` comes from its file name (`green_record._record_outcome`) and no reader checks it, so this marker says what `closures` holds.
CLOSURES_FORMAT = "ams-contracts-record-closures/1"
SELECTION_FORMAT = "ams-contracts-selection/1"
IGNORED_PREFIXES = (
    ".git/",
    ".venv/",
    ".uv-cache/",
    ".pytest_cache/",
    "node_modules/",
    "engine/blood-target/",
    "engine/harfbuzz/",
    "engine/sweep-blood/harfbuzz/",
)
HERMETIC_GIT_SUBCOMMANDS = frozenset(("rev-parse", "cat-file", "archive"))


# The name of the binary every group's commands run in, and of the script that has it compiled (`ams_program.BOOTSTRAP`).
PROGRAM_NAME = "ams"
SCRIPT_NAME = "bootstrap.sh"
# The packages of the program, by their folders under engine/, and what all of them are compiled with.
PACKAGES = ("ams-blood", "build-blood", "kernel-blood", "spec-blood", "sweep-blood")
WORKSPACE_FILES = ("engine/workspace.blood", "engine/package.lock", "engine/bootstrap.sh")
# What names a file that Blood compiles for `blood test` alone.
TEST_SUFFIX = "_tests.blood"


@dataclass(frozen=True)
class Program:
    """A group of the commands of `ams` that a test may spawn: its name, the packages whose code the commands run, and what they read from the tree that their parent names without reading it itself (`reads`: files, and directories that end in `/`), under a name of its own where some commands of a group read more than the rest. Beyond those they read the files their argv names, which their parent wrote to a scratch directory or read itself, and their standard input. A file of another package that their parent names is in `reads`, or their parent reads it."""

    group: str
    packages: tuple[str, ...]
    reads: tuple[str, ...] = ()

    def inputs(self, label: str) -> bool:
        """Whether what a repo-relative label names can change what the commands do: one of `WORKSPACE_FILES`, a file of the packages other than their tests, their fixtures among them, since a test that names one hands the program a file it may not read itself, or a file `reads` names or that is under a directory it names. The one binary is compiled from every package, and an edit to another package than the group's makes another binary and changes nothing these commands do."""
        homes = tuple(f"engine/{package}/" for package in self.packages)
        if label in WORKSPACE_FILES or (label.startswith(homes) and not label.endswith(TEST_SUFFIX)):
            return True
        return any(label.startswith(read) if read.endswith("/") else label == read for read in self.reads)


# The builder's commands that read a checkout by its root: a build, the sweeps of its font, the deep replay of its table, the shipped fonts, how texts settle, what of the checkout is current, and the kern values of its rune files and of candidates for them.
CHECKOUT_COMMANDS = frozenset(
    ("build", "conform", "explain", "fonts", "kern-check", "probe", "replay", "status")
)
# What a load of the checkout's runes and the digests of its data read, the contact allow-list aside, which is no input of the suite.
SPEC_READS = (
    "glyph_data/",
    "postscript_glyph_names.yaml",
    "engine/schema/",
    "engine/ligature-omissions.yaml",
)
# The packages whose code the sweeps' commands run, and those of the sweeps' commands that load the rune store of the checkout their request names (`engine/sweep-blood/rune_store.blood`).
SWEEP_PACKAGES = ("ams-blood", "kernel-blood", "spec-blood", "sweep-blood")
STORE_COMMANDS = frozenset(("accept-apply", "accept-sweep", "review-corpus", "snapshot-take"))


# Every group of commands whose child leaves a test's inputs traced (`program_child`): the kernel's; those of the sweeps and of the review, whose corpus build (`review-corpus`) copies the review app's files from the directory its request names, `engine/review/static/` in the checkout, and whose pin checks (`check-pins`, `check-texts`) read the glyph-name map their argv names, `postscript_glyph_names.yaml` in the checkout, without its caller reading them; those of the sweeps' that load the rune store of the checkout their request names, this one's where it names this one (`STORE_COMMANDS`), which read the files under glyph_data/ and engine/schema/ as well; the font builder's, whose font compile (`compile`) reads the glyph files and the glyph-name map its request names, the ones `fingerprint.font_data_paths` lists, and for Mono Departure Mono (`reference/DepartureMono-Regular.otf`), which its tests read too, and whose kern inventory (`kern-inventory`, and the last phase of `after-tables`) reads the Manual pages its request names, `kern_inventory.MANUAL_PAGES` in the checkout, and the glyph-name map; the builder's that read a whole checkout, which their argv names by its root or which is the one the program stands in (`CHECKOUT_COMMANDS`); and the spec loader's, which read the rune store their argv names, where `spec_load.load_arguments` names the checkout's own (the rune files under glyph_data/runes/, the registry, the kern glyph file, the schemas under engine/schema/ and the ligature-omission ledger) without their caller reading them, and whose digests (`digests`) are of the data files under the root their argv names: those but the ledger, the other glyph files, the glyph-name map, and the contact allow-list, which is no input of the suite (`cycle_paths.ENGINE_GATE_EXEMPT_PREFIXES`); the texts `read-yaml` reads come on its standard input, read by its parent. The sweeps' commands and the builder's also run a HarfBuzz library compiled from the source `uv.lock` pins.
PROGRAMS = (
    Program("kernel", ("ams-blood", "kernel-blood")),
    Program(
        "sweep",
        SWEEP_PACKAGES,
        ("uv.lock", "postscript_glyph_names.yaml", "engine/review/static/"),
    ),
    Program(
        "store",
        SWEEP_PACKAGES,
        ("uv.lock", "postscript_glyph_names.yaml", "engine/review/static/", "glyph_data/", "engine/schema/"),
    ),
    Program(
        "build",
        PACKAGES,
        (
            "uv.lock",
            "glyph_data/composites.yaml",
            "glyph_data/exotics.yaml",
            "glyph_data/latin_letters.yaml",
            "glyph_data/metadata.yaml",
            "glyph_data/numbers.yaml",
            "glyph_data/opentype-features.yaml",
            "glyph_data/punctuation.yaml",
            "glyph_data/shavian.yaml",
            "postscript_glyph_names.yaml",
            "reference/DepartureMono-Regular.otf",
            "site/the-manual.html",
            "site/index.html",
        ),
    ),
    Program(
        "checkout",
        PACKAGES,
        (
            "uv.lock",
            *SPEC_READS,
            "reference/DepartureMono-Regular.otf",
            "site/the-manual.html",
            "site/index.html",
        ),
    ),
    Program("spec", ("ams-blood", "kernel-blood", "spec-blood"), SPEC_READS),
)


# The audit event a call raises, with the name of a group of commands, when what it returns is an answer of that group's although the call may start no process, as `spec_load.read_yaml` does for a text an earlier call read; engine/conftest.py names the group on the item, as it does for a child the group's command runs in. `spec_load.PROGRAM_EVENT` is the same event.
PROGRAM_EVENT = "ams.program"


def hermetic_child(argv: object) -> bool:
    """Whether a spawned command reads nothing from the working tree. The `git` subcommands in `HERMETIC_GIT_SUBCOMMANDS` read only the object store and refs (`cat-file` and `archive` by sha, `rev-parse` by ref or `HEAD:<path>`), so no file edit can change their output and a test that spawns one keeps traced inputs. Any other child leaves the test's inputs untraced: `git status`, `git ls-files`, and `git diff` read the index and the working tree, and a non-git child can read anything."""
    if not isinstance(argv, (list, tuple)) or len(argv) < 2:
        return False
    try:
        head = os.path.basename(os.fsdecode(argv[0]))  # pyright: ignore[reportArgumentType]
        subcommand = os.fsdecode(argv[1])  # pyright: ignore[reportArgumentType]
    except TypeError, ValueError:
        return False
    return head == "git" and subcommand in HERMETIC_GIT_SUBCOMMANDS


def program_child(argv: object) -> Program | None:
    """The group of commands of `PROGRAMS` that a spawned command is one of, or None for a command that is not `ams`: the group whose name is the first word after the binary's, or the store loaders' for a sweep command of `STORE_COMMANDS`, or the builder's, by the entry of `PROGRAMS` that holds what the command reads. A test that spawns one has traced inputs once the group's inputs (`contracts_closure.program_inputs`) are added to its closure, which `closure_of` does for every group its entry names. The script that has the program compiled, run with no arguments, counts as a command of the builder's: what it leaves is a binary of every package, whether or not it compiles one. With arguments it runs any command, so the test's inputs are untraced."""
    if not isinstance(argv, (list, tuple)) or not argv:
        return None
    try:
        head = os.path.basename(os.fsdecode(argv[0]))  # pyright: ignore[reportArgumentType]
        word = os.fsdecode(argv[1]) if len(argv) > 1 else ""  # pyright: ignore[reportArgumentType]
        command = os.fsdecode(argv[2]) if len(argv) > 2 else ""  # pyright: ignore[reportArgumentType]
    except TypeError, ValueError:
        return None
    if head != PROGRAM_NAME and (head != SCRIPT_NAME or word):
        return None
    named = {program.group: program for program in PROGRAMS}
    if word == "sweep" and command in STORE_COMMANDS:
        return named["store"]
    return named["checkout"] if word in CHECKOUT_COMMANDS else named.get(word, named["build"])


def source_of(rel: str) -> str:
    """Return the repo-relative source a read stands for. A `.pyc` under `__pycache__` maps to the `.py` it was compiled from, because the import system opens a valid cache instead of the source."""
    parent, name = os.path.split(rel)
    if os.path.basename(parent) == "__pycache__" and name.endswith(".pyc"):
        return os.path.join(os.path.dirname(parent), name.split(".", 1)[0] + ".py").replace(os.sep, "/")
    return rel


def recordable(rel: str) -> bool:
    return not rel.startswith(IGNORED_PREFIXES) and "/__pycache__/" not in f"/{rel}"


def selection_path(record_path: Path) -> Path:
    return record_path.with_name("engine-contracts-selection.json")


def sidecar_path(record_path: Path) -> Path:
    return record_path.with_name("engine-contracts-closures.json")


def write_selection(path: Path, skip: Iterable[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"format": SELECTION_FORMAT, "skip": sorted(set(skip))}) + "\n")


def read_selection(path: Path) -> frozenset[str]:
    """Return the test ids a selection file skips. An absent or malformed file gives an empty set, so the run skips nothing."""
    try:
        payload = json.loads(path.read_text())
    except OSError, ValueError:
        return frozenset()
    if not isinstance(payload, dict) or payload.get("format") != SELECTION_FORMAT:
        return frozenset()
    return frozenset(item for item in payload.get("skip", ()) if isinstance(item, str))


def pack_tests(tests: Mapping[str, dict]) -> tuple[list[dict], dict[str, int]]:
    """Return the distinct entries among `tests`, in the order of the first test id that has each, and each test id's index into that table. Most tests share their entry with others, because the reads a test makes to check that the program's binary is current are the same for every test that spawns the program, so the table stores each one once."""
    entries: list[dict] = []
    positions: dict[str, int] = {}
    index: dict[str, int] = {}
    for nodeid in sorted(tests):
        entry = tests[nodeid]
        position = positions.setdefault(json.dumps(entry, sort_keys=True), len(entries))
        if position == len(entries):
            entries.append(entry)
        index[nodeid] = position
    return entries, index


def unpack_tests(entries: object, index: object) -> dict[str, dict] | None:
    """Return each test id's entry from a table and an index map `pack_tests` wrote, or None when either is not the right type. A test id whose index is not one of the table's, or points at an entry that is not a dict, is left out, so its test has no entry and runs."""
    if not isinstance(entries, list) or not isinstance(index, dict):
        return None
    return {
        nodeid: entries[position]
        for nodeid, position in index.items()
        if type(position) is int and 0 <= position < len(entries) and isinstance(entries[position], dict)
    }


def read_sidecar(path: Path) -> dict | None:
    """Return a sidecar `write_sidecar` wrote, with `tests` mapping each test id that ran to its entry, or None when the file is absent, malformed, or of another format."""
    try:
        payload = json.loads(path.read_text())
    except OSError, ValueError:
        return None
    if not isinstance(payload, dict) or payload.get("format") != SIDECAR_FORMAT:
        return None
    if not isinstance(payload.get("collected"), list):
        return None
    if not isinstance(payload.get("module_reads", {}), dict):
        return None
    tests = unpack_tests(payload.pop("entries", None), payload.get("tests"))
    if tests is None:
        return None
    payload["tests"] = tests
    return payload


def write_sidecar(
    path: Path,
    collected: list[str],
    tests: dict[str, dict],
    module_reads: Mapping[str, Iterable[str]] | None = None,
) -> None:
    """Write the closures of one run: the test ids it collected, the entry of each test that ran, stored as a table of distinct entries and an index per test id (`pack_tests`), and each module's import-time reads."""
    path.parent.mkdir(parents=True, exist_ok=True)
    entries, index = pack_tests(tests)
    payload = {
        "format": SIDECAR_FORMAT,
        "collected": sorted(set(collected)),
        "entries": entries,
        "tests": index,
        "module_reads": {module: sorted(reads) for module, reads in (module_reads or {}).items()},
    }
    path.write_text(json.dumps(payload, sort_keys=True) + "\n")
