"""Holds each part of the Blood programs that the fault kit's manifest names (`blood_parts` in `engine/perf/faults.yaml`) to what the compiler says its entries reach, the files the build keys hash to the files the compiler reads, and some code apart from what it must not run: read-back from the compile it checks, the ligature outgoing check from the font's code, and the build program from the other packages' ways to start a process.

The files of a Blood package share one namespace and import nothing from each other, so no text names what a file depends on. `blood lint --dead` with entries of its own lists every definition those entries do not reach, and the rest of what `blood map` lists is what they do reach; a file belongs to a part when it defines any of it. Trait impls are left out on both sides, because the compiler counts every impl as reached. The roster is held in both directions: a file the part reaches and the roster lacks would let a change to the gate's code pass without its faults run again, and one it holds and the part does not reach would run them for nothing.

The compiler reads and writes the workspace's store, so each call holds the store's lock. The checks run while the Blood programs do; the crates' rosters are held in `engine/test_build_code_closure.py`.
"""

from __future__ import annotations

import functools
import json
import os
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml

from engine.tools import blood_build, fault_kit, programs

REPO_ROOT = Path(__file__).resolve().parent.parent
PARTS: dict[str, dict[str, list[str]]] = yaml.safe_load(fault_kit.MANIFEST.read_text(encoding="utf-8"))[
    fault_kit.PARTS_KEY
]

pytestmark = pytest.mark.skipif(not programs.blood(), reason="the crates run, so no Blood compiler is needed")


def _answer(*arguments: str) -> Any:
    """What the compiler answers in JSON, whatever its exit status, which a lint's findings make nonzero."""
    command = blood_build.find_compiler(REPO_ROOT)
    with blood_build.store_lock(REPO_ROOT):
        blood_build._ensure_packages(command, REPO_ROOT)
        finished = subprocess.run(
            [command, "--json", *arguments],
            cwd=REPO_ROOT / blood_build.WORKSPACE,
            env=blood_build.build_environment(os.environ, blood_build.pinned_version(REPO_ROOT)),
            capture_output=True,
            text=True,
            check=False,
        )
    try:
        return json.loads(finished.stdout)
    except json.JSONDecodeError:
        pytest.fail(
            f"{command} {arguments[0]} answered no JSON: {(finished.stderr or finished.stdout)[-2000:]}"
        )


@pytest.fixture(scope="module")
def listed() -> list[dict[str, str]]:
    """What the compiler lists of the packages: the name, kind and file of every definition, tests and trait impls among them."""
    return _answer("map", *(f"{package}/*.blood" for package in blood_build.PACKAGES), "--names", "--all")


@pytest.fixture(scope="module")
def definitions(listed) -> dict[str, str]:
    """The file of every definition of the packages but their tests and trait impls, by name."""
    return {
        found["name"]: found["file"]
        for found in listed
        if found["kind"] not in ("test", "impl") and not found["file"].endswith(blood_build.TEST_SUFFIX)
    }


@pytest.fixture(scope="module")
def reached(definitions) -> Callable[..., set[str]]:
    """The definitions that the ones it is called with reach."""

    @functools.cache
    def reach(*entries: str) -> set[str]:
        assert set(entries) <= set(definitions)
        dead = _answer("lint", "--dead", *(f"--entry={entry}" for entry in entries))["dead"]
        unreached = {found["name"] for kind in ("dead", "test_only") for found in dead[kind]}
        assert unreached and unreached.isdisjoint(entries)
        return set(definitions) - unreached

    return reach


def test_the_keys_hash_every_file_the_compiler_reads(listed):
    """The compiler decides which files of a package it reads, and the keys walk the folders by a rule of their own (`blood_build._package_sources`). They agree on every file but the tests, so no source is compiled that the keys leave out."""
    hashed = {
        path.relative_to(REPO_ROOT / blood_build.WORKSPACE).as_posix()
        for path in blood_build._sources_of(REPO_ROOT, blood_build.PACKAGES)
        if path.suffix == ".blood" and path.name not in blood_build.MANIFEST_NAMES
    }
    read = {found["file"] for found in listed}
    assert {name for name in read if not name.endswith(blood_build.TEST_SUFFIX)} == hashed


@pytest.mark.parametrize("part", PARTS)
def test_a_part_lists_exactly_the_files_its_entries_reach(definitions, reached, part):
    files = {f"engine/{definitions[name]}" for name in reached(*PARTS[part]["entries"])}
    assert sorted(files) == PARTS[part]["files"]


# The files of the build package whose definitions any part may use: its errors, the JSON writer and the requests' readers.
SHARED_FILES = {"build-blood/main.blood", "build-blood/pyjson.blood", "build-blood/request_fields.blood"}
# The files of the other packages that read-back and the compile may both use: the readers of a font's bytes, of YAML and of JSON, the JSON writer, and how a message quotes a text.
SHARED_READERS = {
    "kernel-blood": {"json", "main", "text", "unseen", "words"},
    "spec-blood": {"parse", "pytext", "scan", "value", "yaml"},
    "sweep-blood": {"cff", "cff_matrix", "cff_tables", "pyform", "pystr", "reading", "sfnt"},
}


def test_read_back_runs_none_of_the_compiles_code(definitions, reached):
    """Read-back holds the font to an intent it computes by rules it restates, so a fault in the code that made the font cannot hide in the check of it. Of what the glyph chain and its compile run in the build package, read-back uses the package's common files (`SHARED_FILES`) and the table of the Mac Roman character set alone, and of what they run in the other packages the readers in `SHARED_READERS`. A fault in one of those files could hide."""
    both = reached(*PARTS["read-back"]["entries"]) & reached(*PARTS["glyph-chain"]["entries"])
    allowed = SHARED_FILES | {
        f"{package}/{name}.blood" for package, names in SHARED_READERS.items() for name in names
    }
    assert {name for name in both if definitions[name] not in allowed} == {"ams_build.MAC_ROMAN"}


def test_the_outgoing_check_reaches_none_of_the_fonts_code(definitions, reached):
    """A build runs the ligature outgoing check before it makes the font. The check starts and watches its kernel by the table build's code, and of the code that makes the font or reads it back it uses the package's common files (`SHARED_FILES`) and the names of the tables' formats (`tables.blood`) alone. It reaches neither the tables' gates nor the commands that run after the tables."""
    outgoing = reached("ams_build.outgoing_command")
    assert {"ams_build.execute_kernel", "ams_build.check_outgoing"} <= outgoing
    font = reached(*PARTS["glyph-chain"]["entries"]) | reached(*PARTS["read-back"]["entries"])
    shared = {definitions[name] for name in outgoing & font if definitions[name].startswith("build-blood/")}
    assert shared <= SHARED_FILES | {"build-blood/tables.blood"}
    later = {
        *PARTS["table-gates"]["entries"],
        "ams_build.after_tables_command",
        "ams_build.kern_inventory_command",
    }
    assert later <= set(definitions) and outgoing.isdisjoint(later)


def test_the_build_program_starts_no_process_by_another_packages_code(definitions, reached):
    """The kernel's package asks the system's tools for the memory a process holds, and the sweep's package starts its units. `engine/test_blood_sources.py` holds the build package's own code to one start, `start_child`, and these to the files they stand in."""
    starts = {"ams_kernel.heap_bytes", "ams_kernel.resident_kb", "ams_sweep.start_on"}
    program = reached("ams_build.main")
    assert starts <= set(definitions) and "ams_build.start_child" in program
    assert program.isdisjoint(starts)


def test_every_part_is_named_by_a_gate():
    gates = yaml.safe_load(fault_kit.MANIFEST.read_text(encoding="utf-8"))["gates"]
    assert {part for gate in gates.values() for part in gate.get("blood", [])} == set(PARTS)
