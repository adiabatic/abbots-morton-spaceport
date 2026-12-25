"""Holds each part of the Blood programs that the fault kit's manifest names (`blood_parts` in `engine/perf/faults.yaml`) to what the compiler says its entries reach.

The files of a Blood package share one namespace and import nothing from each other, so no text names what a file depends on. `blood lint --dead` with entries of its own lists every definition those entries do not reach, and the rest of what `blood map` lists is what they do reach; a file belongs to a part when it defines any of it. Trait impls are left out on both sides, because the compiler counts every impl as reached. The roster is held in both directions: a file the part reaches and the roster lacks would let a change to the gate's code pass without its faults run again, and one it holds and the part does not reach would run them for nothing.

The compiler reads and writes the workspace's store, so each call holds the store's lock. The checks run while the Blood programs do; the crates' rosters are held in `engine/test_build_code_closure.py`.
"""

from __future__ import annotations

import json
import os
import subprocess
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
def definitions() -> dict[str, str]:
    """The file of every definition of the four packages but their tests and trait impls, by name."""
    globs = [f"{package}/*.blood" for package in blood_build.PACKAGES]
    return {
        found["name"]: found["file"]
        for found in _answer("map", *globs, "--names", "--all")
        if found["kind"] not in ("test", "impl") and not found["file"].endswith(blood_build.TEST_SUFFIX)
    }


@pytest.mark.parametrize("part", PARTS)
def test_a_part_lists_exactly_the_files_its_entries_reach(definitions, part):
    entries = PARTS[part]["entries"]
    assert set(entries) <= set(definitions)
    dead = _answer("lint", "--dead", *(f"--entry={entry}" for entry in entries))["dead"]
    unreached = {found["name"] for kind in ("dead", "test_only") for found in dead[kind]}
    assert unreached and unreached.isdisjoint(entries)
    reached = {f"engine/{path}" for name, path in definitions.items() if name not in unreached}
    assert sorted(reached) == PARTS[part]["files"]


def test_every_part_is_named_by_a_gate():
    gates = yaml.safe_load(fault_kit.MANIFEST.read_text(encoding="utf-8"))["gates"]
    assert {part for gate in gates.values() for part in gate.get("blood", [])} == set(PARTS)
