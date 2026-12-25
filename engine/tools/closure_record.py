"""The helpers `engine/conftest.py` uses to record the contracts lane's per-test input closures: classifying a read, judging a spawned child, reading a selection file, and writing the sidecar. `engine.tools.contracts_closure` holds the static import walk, the selection, and the merge, and re-exports every name here.

This module imports nothing from the repo, so that `engine/conftest.py`, which imports it, keeps a small static import closure; `engine.tools.cycle_paths` says why that closure matters, and `TestTheConftestsStayLeaves` in engine/test_contracts_closure.py checks the conftests' imports.
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path

SIDECAR_FORMAT = "ams-contracts-closures/3"
SELECTION_FORMAT = "ams-contracts-selection/1"
IGNORED_PREFIXES = (
    ".git/",
    ".venv/",
    ".uv-cache/",
    ".pytest_cache/",
    "node_modules/",
    "engine/kernel-rs/target/",
    "engine/sweep-rs/target/",
    "engine/build-rs/target/",
    "engine/spec-rs/target/",
    "engine/blood-target/",
    "engine/harfbuzz/",
    "engine/sweep-blood/harfbuzz/",
)
HERMETIC_GIT_SUBCOMMANDS = frozenset(("rev-parse", "cat-file", "archive"))
KERNEL_PREFIX = "engine/kernel-rs/"
KERNEL_BINARY = "ams-kernel"
KERNEL_MANIFEST = KERNEL_PREFIX + "Cargo.toml"


@dataclass(frozen=True)
class Crate:
    """A Rust crate of the tree whose binary a test may spawn, or whose `cargo build` its `ensure_built` runs on the way: the binary's name, the crate's directory, and what else the crate's build or binary reads from the tree (`reads`: the directories of the crates it links by path, each ending in `/`, the files its build script reads or its sources embed, and the files its binary reads that its parent names without reading them itself). Its binary reads the files its argv names, which its parent wrote to a scratch directory, read itself or lists in `reads`, its standard input, and its own build, which is made from the crate's inputs (`inputs`); cargo reads those and the registry crates the lockfile pins by hash."""

    binary: str
    prefix: str
    reads: tuple[str, ...] = ()

    @property
    def manifest(self) -> str:
        return self.prefix + "Cargo.toml"

    def inputs(self, label: str) -> bool:
        """Whether a repo-relative label is one of the crate's inputs: a file under its directory or under a directory `reads` names, or a file `reads` names."""
        return any(
            label.startswith(read) if read.endswith("/") else label == read
            for read in (self.prefix, *self.reads)
        )


# Every crate whose child leaves a test's inputs traced (`crate_child`), one entry a crate: the kernel; the sweep binary, which links the kernel, whose build script compiles the HarfBuzz `uv.lock` pins, whose pin checker embeds the glyph-name map (`engine/sweep-rs/src/expect.rs`), and whose corpus build (`review-corpus`) copies the review app's files from the directory its request names, `engine/review/static/` in the checkout, without its caller reading them; the build binary, which links the kernel and the spec loader's crate, and whose font compile (`compile`) reads the glyph files and the glyph-name map its request names, the ones `fingerprint.font_data_paths` lists, and for Mono Departure Mono (`reference/DepartureMono-Regular.otf`), which its tests read too, and whose kern inventory (`kern-inventory`, and the last phase of `after-tables`) reads the Manual pages its request names, `kern_inventory.MANUAL_PAGES` in the checkout, and the glyph-name map; and the spec loader, which links nothing and reads the rune store its argv names, where `spec_load.load_arguments` names the checkout's own (the rune files under glyph_data/runes/, the registry, the kern glyph file, the schemas under engine/schema/ and the ligature-omission ledger) without its caller reading them; the texts its `read-yaml` reads come on its standard input, read by its parent.
CRATES = (
    Crate(KERNEL_BINARY, KERNEL_PREFIX),
    Crate(
        "ams-sweep",
        "engine/sweep-rs/",
        (KERNEL_PREFIX, "uv.lock", "postscript_glyph_names.yaml", "engine/review/static/"),
    ),
    Crate(
        "ams-build",
        "engine/build-rs/",
        (
            KERNEL_PREFIX,
            "engine/spec-rs/",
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
    Crate(
        "ams-spec",
        "engine/spec-rs/",
        (
            "glyph_data/runes/",
            "glyph_data/script.yaml",
            "glyph_data/punctuation.yaml",
            "engine/schema/",
            "engine/ligature-omissions.yaml",
        ),
    ),
)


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


def _argv_strings(argv: object) -> list[str] | None:
    if not isinstance(argv, (list, tuple)) or not argv:
        return None
    try:
        return [os.fsdecode(arg) for arg in argv]  # pyright: ignore[reportArgumentType]
    except TypeError, ValueError:
        return None


def crate_child(argv: object) -> Crate | None:
    """The crate of `CRATES` a spawned command is the binary of, or the `cargo build` or `cargo clean` of, whose manifests are all that crate's, or None. A test that spawns any of them has traced inputs once the crate's inputs (`Crate.inputs`) are added to its closure, which `closure_of` does for every crate its entry names."""
    strings = _argv_strings(argv)
    if strings is None:
        return None
    head = os.path.basename(strings[0])
    for crate in CRATES:
        if head == crate.binary:
            return crate
    if head != "cargo" or len(strings) < 2 or strings[1] not in ("build", "clean"):
        return None
    manifests = [
        arg.replace(os.sep, "/") for flag, arg in zip(strings, strings[1:]) if flag == "--manifest-path"
    ]
    for crate in CRATES:
        if manifests and all(manifest.endswith("/" + crate.manifest) for manifest in manifests):
            return crate
    return None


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


def read_sidecar(path: Path) -> dict | None:
    try:
        payload = json.loads(path.read_text())
    except OSError, ValueError:
        return None
    if not isinstance(payload, dict) or payload.get("format") != SIDECAR_FORMAT:
        return None
    if not isinstance(payload.get("collected"), list) or not isinstance(payload.get("tests"), dict):
        return None
    if not isinstance(payload.get("module_reads", {}), dict):
        return None
    return payload


def write_sidecar(
    path: Path,
    collected: list[str],
    tests: dict[str, dict],
    module_reads: Mapping[str, Iterable[str]] | None = None,
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "format": SIDECAR_FORMAT,
        "collected": sorted(set(collected)),
        "tests": tests,
        "module_reads": {module: sorted(reads) for module, reads in (module_reads or {}).items()},
    }
    path.write_text(json.dumps(payload, sort_keys=True) + "\n")
