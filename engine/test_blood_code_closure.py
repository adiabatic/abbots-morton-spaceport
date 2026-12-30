"""Holds each part of the Blood programs that the fault kit's manifest names (`blood_parts` in `engine/perf/faults.yaml`) to what the compiler says its entries reach, the files the build keys hash to the files the compiler reads, the table-reuse key's `driver` line to what the table build reaches, and some code apart from what it must not run: read-back from the compile it checks, the ligature outgoing check from the font's code, and the build program from the other packages' ways to start a process.

The files of a Blood package share one namespace and import nothing from each other, so no text names what a file depends on. `blood lint --dead` with entries of its own lists every definition those entries do not reach, and the rest of what `blood map` lists is what they do reach; a file belongs to a part when it defines any of it. Trait impls are left out on both sides, because the compiler counts every impl as reached. The roster is held in both directions: a file the part reaches and the roster lacks would let a change to the gate's code pass without its faults run again, and one it holds and the part does not reach would run them for nothing.

The compiler reads and writes the workspace's store, so each call holds the store's lock.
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

from engine.pipeline import kernel_exec, run_build
from engine.tools import blood_build, fault_kit

REPO_ROOT = Path(__file__).resolve().parent.parent
PARTS: dict[str, dict[str, list[str]]] = yaml.safe_load(fault_kit.MANIFEST.read_text(encoding="utf-8"))[
    fault_kit.PARTS_KEY
]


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
    """Read-back holds the font to an intent it computes by rules it restates, so a fault in the code that made the font cannot hide in the check of it. Of what the glyph chain and its compile run in the build package, read-back uses the package's common files (`SHARED_FILES`) alone, and of what they run in the other packages the readers in `SHARED_READERS`. A fault in one of those files could hide."""
    both = reached(*PARTS["read-back"]["entries"]) & reached(*PARTS["glyph-chain"]["entries"])
    allowed = SHARED_FILES | {
        f"{package}/{name}.blood" for package, names in SHARED_READERS.items() for name in names
    }
    assert {name for name in both if definitions[name] not in allowed} == set()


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
    starts = {"ams_kernel.resident_kb", "ams_sweep.start_on"}
    program = reached("ams_build.main")
    assert starts <= set(definitions) and "ams_build.start_child" in program
    assert program.isdisjoint(starts)


def test_the_table_driver_line_covers_what_the_table_build_reaches_and_not_the_font(
    listed, definitions, reached
):
    """The table-reuse key's `driver` line hashes what `blood_build.reached_sources` answers for the table driver (`run_build.table_build_code_digest`). That answer is this module's reading of the compiler: every file that defines a definition the entries reach, the `table-build` part's among them, the files of the homes, and files of trait impls alone. The code that makes the font, names it, builds Mono and Junior, reads it back or takes the review snapshot is outside it."""
    entries, homes = run_build.TABLE_DRIVER_ENTRIES, run_build.TABLE_DRIVER_HOMES
    answer = blood_build.reached_sources(REPO_ROOT, entries, homes)
    assert answer is not None
    files = {path.relative_to(REPO_ROOT / blood_build.WORKSPACE).as_posix() for path in answer}
    defined = {definitions[name] for name in reached(*entries)} | {definitions[name] for name in homes}
    impls = {found["file"] for found in listed if found["kind"] == "impl"}
    assert defined <= files and files - defined <= impls
    assert {name.removeprefix("engine/") for name in PARTS["table-build"]["files"]} <= files
    font = {
        "build-blood/after_tables.blood",
        "build-blood/cff_write.blood",
        "build-blood/compile.blood",
        "build-blood/departure.blood",
        "build-blood/emit_gsub.blood",
        "build-blood/font_names.blood",
        "build-blood/font_tables.blood",
        "build-blood/junior.blood",
        "build-blood/readback_face.blood",
        "sweep-blood/review_corpus.blood",
        "sweep-blood/snapshot.blood",
    }
    assert font <= set(definitions.values()) and files.isdisjoint(font)


# What the homes of the table driver (`run_build.TABLE_DRIVER_HOMES`) name directly outside the files its line hashes: the commands `dispatch` hands a command line to besides `run`, and the write of the run's summary (`replace_output`, `FileOutcome`), which comes once the tables are made. None of them writes a table file.
HOME_NAMES_OUTSIDE = {
    "ams_build.FileOutcome",
    "ams_build.after_tables_command",
    "ams_build.check_sets_command",
    "ams_build.explain_command",
    "ams_build.probe_command",
    "ams_build.readback_command",
    "ams_build.replace_output",
    "ams_build.run_compile",
    "ams_build.sweep_facts_command",
}


def test_the_table_drivers_homes_name_nothing_outside_its_line_but_code_that_writes_no_table(definitions):
    """The `driver` line hashes a home's own file and not what the home reaches (`run_build.table_build_code_digest`), so a definition a home names in a file outside the line could change what the table build writes with no line moving. What the homes name directly there, by `blood show --callers`, is `HOME_NAMES_OUTSIDE` and nothing else, so a home that names another such definition fails here until it is judged. Two things are not held: what those definitions reach in turn, and what the definitions of the hashed files that neither are homes nor are reached by the entries name."""
    homes = set(run_build.TABLE_DRIVER_HOMES)
    answer = blood_build.reached_sources(
        REPO_ROOT, run_build.TABLE_DRIVER_ENTRIES, run_build.TABLE_DRIVER_HOMES
    )
    assert answer is not None
    workspace = REPO_ROOT / blood_build.WORKSPACE
    kernel = blood_build._sources_of(REPO_ROOT, blood_build.PROGRAMS[kernel_exec.PACKAGE].packages)
    hashed = {path.relative_to(workspace).as_posix() for path in (*answer, *kernel)}
    outside = sorted(name for name, file in definitions.items() if file not in hashed)
    items = _answer("show", "--callers", *outside)["items"]
    assert {item["target"] for item in items} == set(outside)
    named = {item["target"] for item in items if homes & {caller["name"] for caller in item["callers"]}}
    assert named == HOME_NAMES_OUTSIDE


def test_every_part_is_named_by_a_gate():
    gates = yaml.safe_load(fault_kit.MANIFEST.read_text(encoding="utf-8"))["gates"]
    assert {part for gate in gates.values() for part in gate.get("blood", [])} == set(PARTS)
