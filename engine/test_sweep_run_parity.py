"""The sweep driver in the sweep binary (`ams-sweep sweep-run`, `engine/tools/sweep_run_exec.py`) held to the Python drivers it stands beside (`engine/tools/sweep_run_parity.py`) over the mini font `engine/test_sweep_font.py` compiles, with every perturbation that module raises divergences with, so the units diverge: the minted names, the anchors, the kern assignment zeroed, without leading sides and absent, a font that doubles a letter before a space, a font that swaps one ss10 copy for another, and the cosmetic renames. gate:conform's sweep (`run_build_gates._sweep`), the deep sweep (`deep_sweep.run_sweep`, with trigger letters, a window ceiling and the progress report) and the targeted mode (`deep_sweep.run_targeted`, over heads written for the mini tables) each give the same summary, merged results and summary file in both, at one width and at four with the units finishing out of order (`sweep_run_parity.delaying_program`). The plans agree unit for unit, and a failing unit and a stop signal end the binary's run as they end the Python's, leaving no unit behind.

The process-handling tests through the binary's command line, each stop path among them, are the crate's own (`engine/sweep-rs/tests/sweep_run.rs`); this suite holds the boundary: what the exec raises for each ending, and the fixtures those tests read (`engine/sweep-rs/tests/fixtures/make_sweep_run.py`).

Every test that runs a driver takes `one_driver`: an exclusive lock under the run's shared temporary directory, which the engine suite's xdist workers all see, so one driver and its units run at a time across the whole run (the suite runs `--dist worksteal`, under which an `xdist_group` mark groups nothing; engine/conftest.py's `_build_once` serializes its fixtures the same way), and a bound that kills every process the test started, the drivers, Python's units and the binary's, once the test has run `BOUND_SECONDS` or they hold `BOUND_BYTES` resident between them, and fails the test when any is left at its end.
"""

from __future__ import annotations

import contextlib
import dataclasses
import importlib.util
import os
import shutil
import signal
import subprocess
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from engine.pipeline import conform, kernel_exec, row_delta, table
from engine.review import store_lock
from engine.test_sweep_font import (
    _misnamed,
    _shifted,
    _unled,
    _zeroed,
    mini,
)  # noqa: F401 (`mini` is a fixture)
from engine.tools import console, deep_sweep, sweep_binary, sweep_exec, sweep_run_exec
from engine.tools import sweep_run_parity as parity

REPO_ROOT = Path(__file__).resolve().parent.parent
MAKER = REPO_ROOT / "engine" / "sweep-rs" / "tests" / "fixtures" / "make_sweep_run.py"
MAX_LENGTH = 3
# The longest a driver test may run, and the most its processes may hold resident between them, before every process it started is killed.
BOUND_SECONDS = 180.0
BOUND_BYTES = 1_000_000_000
PERTURBATIONS = (
    "built",
    "misnamed",
    "shifted",
    "zeroed",
    "unled",
    "unkerned",
    "doubled",
    "swapped",
    "renamed",
)


def _binary_copy(directory: Path) -> Path:
    """A copy of the sweep binary in `directory`, for a stand-in that runs the binary after a delay or from a script, outside the relink lock: every `cargo build` replaces `target/release/ams-sweep` even when nothing recompiled (`kernel_exec`'s note on the relink lock), so a stand-in that ran it there could find it gone. The copy is made under the lock held shared (`sweep_binary.spawn_held`), and run once with no arguments, which it answers with its usage and exit 2, so the new file's first-exec scan has ended before a stand-in runs it, as `sweep_binary._finish_first_exec_scan` waits for the build's."""
    sweep_binary.ensure_built()
    copy = directory / "ams-sweep"
    with sweep_binary.spawn_held():
        shutil.copy2(sweep_binary.BINARY, copy)
    assert subprocess.run([str(copy)], capture_output=True, timeout=60).returncode == 2
    return copy


@pytest.fixture(scope="module")
def delayed(tmp_path_factory) -> Path:
    """The stand-in that delays each unit by a time fixed by its arguments, so units finish out of order, running a copy of the binary (`_binary_copy`)."""
    directory = tmp_path_factory.mktemp("delayed")
    return parity.delaying_program(directory, binary=_binary_copy(directory))


def _inputs(mini, name: str):
    """The glyph inventory, the kern assignment and the font of the perturbation `name`."""
    return {
        "built": (mini.glyphs, mini.sides, mini.font),
        "misnamed": (_misnamed(mini), mini.sides, mini.font),
        "shifted": (_shifted(mini.glyphs), mini.sides, mini.font),
        "zeroed": (mini.glyphs, _zeroed(mini), mini.font),
        "unled": (mini.glyphs, _unled(mini), mini.font),
        "unkerned": (mini.glyphs, None, mini.font),
        "doubled": (mini.glyphs, mini.sides, mini.doubled),
        "swapped": (mini.glyphs, mini.sides, mini.swapped),
        "renamed": (mini.glyphs, mini.sides, mini.font),
    }[name]


@contextlib.contextmanager
def _renamed(name: str, monkeypatch) -> Iterator[None]:
    """Every cosmetic copy's name spelled wrong in the facts' renames for the perturbation `renamed`, as `test_sweep_font` spells them."""
    if name == "renamed":
        right = sweep_exec.cosmetic_renames

        def wrong(spec, features, glyph_names):
            return {base: f"{copy}.wrong" for base, copy in right(spec, features, glyph_names).items()}

        monkeypatch.setattr(sweep_exec, "cosmetic_renames", wrong)
    yield


def _build(tmp_path: Path, font: Path) -> Path:
    """A build directory holding `font` as its Senior-Regular.otf."""
    out_dir = tmp_path / "build"
    out_dir.mkdir(exist_ok=True)
    shutil.copyfile(font, out_dir / "Senior-Regular.otf")
    return out_dir


@pytest.mark.parametrize("name", PERTURBATIONS)
@pytest.mark.usefixtures("one_driver")
def test_the_conform_sweep_equals_pythons_at_any_width_and_finishing_order(
    mini, delayed, tmp_path, monkeypatch, name
):
    """gate:conform's sweep, at one width and at four with the units finishing out of order, gives in the binary the summary dict, the merged results, the summary file and the configurations with a peak that the Python gives at one width, and the Python gives them at four too."""
    glyphs, sides, font = _inputs(mini, name)
    out_dir = _build(tmp_path, font)
    with _renamed(name, monkeypatch):
        reference = parity.python_conform(mini.spec, out_dir, MAX_LENGTH, 1, glyphs, sides, "python-1.json")
        assert reference.summary["divergences"] > 0
        shuffled = parity.python_conform(
            mini.spec, out_dir, MAX_LENGTH, 4, glyphs, sides, "python-4.json", program=delayed
        )
        assert parity.compare(reference, shuffled) == []
        for jobs, program in ((1, None), (4, delayed)):
            rust, answer = parity.rust_conform(
                mini.spec, out_dir, MAX_LENGTH, jobs, glyphs, sides, f"rust-{jobs}.json", program=program
            )
            assert parity.compare(reference, rust) == []
            assert answer.width == jobs and answer.units == 75
            assert set(answer.peaks) == set(conform.ACCEPTANCE_CONFIGS)
            assert answer.driver_peak["footprint"] > 0 and answer.driver_peak["resident"] > 0


@pytest.mark.parametrize("name", ("built", "shifted"))
@pytest.mark.usefixtures("one_driver")
def test_the_deep_sweep_equals_pythons_with_trigger_letters_a_ceiling_and_its_report(
    mini, delayed, tmp_path, name
):
    """The deep sweep, ss03 shaping only the texts that name the rune it renames and every walk releasing its memos every few windows, gives in the binary what `deep_sweep.run_sweep` gives, at one width and at four out of order. The binary's `[progress]` lines reach the caller as they arrive: one a finished unit, and the report's counter lines read by `console.parse_line`."""
    glyphs, sides, font = _inputs(mini, name)
    out_dir = _build(tmp_path, font)
    letters = {"ss03": conform.trigger_letters(mini.spec, conform.renamed_runes(mini.spec, "ss03"))}
    assert letters["ss03"]
    arguments = (mini.spec, glyphs, sides, letters, 7, out_dir)
    reference = parity.python_deep(*arguments, "python-1.json", MAX_LENGTH, 1, 60.0)
    for jobs, program in ((1, None), (4, delayed)):
        said: list[str] = []
        rust, answer = parity.rust_deep(
            *arguments, f"rust-{jobs}.json", MAX_LENGTH, jobs, 0.05, program=program, say=said.append
        )
        assert parity.compare(reference, rust) == []
        assert rust.summary["sequences_by_config"]["ss03"] < rust.summary["sequences_by_config"]["default"]
        events = [console.parse_line(line) for line in said]
        units = [event for event in events if isinstance(event, console.Progress) and event.unit == "units"]
        assert [(event.done, event.total) for event in units] == [
            (k, answer.units) for k in range(1, answer.units + 1)
        ]
        reports = [line for line in said if " texts, " in line and line.startswith(console.PROGRESS)]
        assert all(isinstance(console.parse_line(line), console.Progress) for line in reports)
        assert all(line.startswith("deep sweep[") for line in said if not line.startswith(console.PROGRESS))


def _write_heads(out_dir: Path, tables: dict[str, table.DecisionTable]) -> None:
    """Each configuration's windows head and head file, holding only the head line's keys, as `engine/test_deep_sweep.py` writes them."""
    import gzip
    import json

    for config, decision in tables.items():
        head = {
            "inputs": "stamp",
            "config": config,
            "rules": [table._rule_row(rule) for rule in decision.rules],
            "identity_guard_rules": 0,
            "cited_provenance": [],
            "deep_classes": [],
            "certificates": [list(tokens) for tokens in decision.certificates],
            "cells": [],
        }
        head_file = table.windows_head_file(out_dir, config)
        with gzip.open(head_file, "wt") as handle:
            handle.write(f"# {table.WINDOWS_FORMAT}\t{json.dumps(head)}\n")
        output = table.windows_output(config)
        stamps = {
            table.INPUTS_STAMP: "stamp",
            table.HEAD_FILE_STAMP: {
                "name": head_file.name,
                "size": head_file.stat().st_size,
                "sha256": row_delta.file_sha256(head_file),
            },
        }
        base = row_delta.Part(row_delta.base_name(output, 0), 0, "", 0, 0)
        row_delta.commit(out_dir, row_delta.Head(output, 0, 0, stamps, base, (), row_delta.MERGE_KEY))


@pytest.fixture(scope="module")
def mini_tables(mini) -> dict[str, table.DecisionTable]:
    """Every settlement configuration's decision table over the mini spec, built by the crate. One rule of `default`'s is given a guard certificate naming ss03, so the guards are counted and a certificate is shaped under the configuration it names."""
    tables = {
        config: kernel_exec.build_tables(mini.spec, conform.features_for_config(config))[0]
        for config in conform.SETTLEMENT_CONFIGS
    }
    decision = tables["default"]
    at = next(index for index, rule in enumerate(decision.rules) if deep_sweep.targeted_rule(rule))
    certificates = list(decision.certificates)
    certificates[at] = ("#guard", "ss03", *certificates[at])
    tables["default"] = dataclasses.replace(decision, certificates=tuple(certificates))
    return tables


@pytest.mark.parametrize("name", ("built", "shifted"))
@pytest.mark.usefixtures("one_driver")
def test_the_targeted_sweep_equals_pythons_over_the_tables_heads(mini, mini_tables, delayed, tmp_path, name):
    """The targeted mode, its texts read from heads written for the mini tables and cut into units of at least 60 texts, gives in the binary what `deep_sweep.run_targeted` gives, at one width and at four out of order, and plans the same units, each with the same texts, and the same counts."""
    glyphs, sides, font = _inputs(mini, name)
    out_dir = _build(tmp_path, font)
    _write_heads(out_dir, mini_tables)
    facts = parity.minimal_facts(mini.spec, tmp_path / "facts.json")
    differences, plan = parity.targeted_plan(mini.spec, facts, out_dir / "Senior-Regular.otf", out_dir, 60)
    assert differences == []
    assert plan["targeted"]["default"]["guards"] == 1 and all(
        counts["rules"] > 0 for counts in plan["targeted"].values()
    )
    arguments = (mini.spec, glyphs, sides, 7, out_dir)
    reference = parity.python_targeted(*arguments, "python-1.json", 60, 1, 60.0)
    assert len(plan["units"]) > 8
    for jobs, program in ((1, None), (4, delayed)):
        rust, answer = parity.rust_targeted(*arguments, f"rust-{jobs}.json", 60, jobs, 60.0, program=program)
        assert parity.compare(reference, rust) == []
        assert answer.targeted == plan["targeted"]


@pytest.mark.usefixtures("one_driver")
def test_the_plan_cuts_pythons_units_with_its_counts_and_arguments(mini, tmp_path):
    """The binary's plan holds `run_build_gates.sweep_units`' units, in order, with each unit's text count, triggers and the `sweep-font` arguments `sweep_exec.sweep_font_reaped` builds, and `config_texts`' counts: for gate:conform's sweep, and for the deep sweep with trigger letters in one configuration or two, one of them holding a letter outside the alphabet, and a window ceiling."""
    facts = parity.minimal_facts(mini.spec, tmp_path / "facts.json")
    font = tmp_path / "Senior-Regular.otf"
    ss03 = conform.trigger_letters(mini.spec, conform.renamed_runes(mini.spec, "ss03"))
    alphabet = conform.spec_alphabet(mini.spec)
    for max_length, letters, driver, memo in (
        (3, None, "conform", None),
        (4, {"ss03": ss03}, "deep", 7),
        (3, {"ss03": ss03, "ss07": frozenset({alphabet[0], alphabet[5], "A"})}, "deep", 9),
    ):
        assert (
            parity.plan_units(
                mini.spec, facts, font, max_length, letters, driver=driver, jobs=4, memo_windows=memo
            )
            == []
        )


def test_the_fixtures_of_the_crates_tests_are_what_their_maker_writes(mini):
    """`engine/sweep-rs/tests/fixtures/sweep-run/` holds the mini spec's dump and the facts for its checked-in font that `make_sweep_run.py` writes."""
    loader = importlib.util.spec_from_file_location(MAKER.stem, MAKER)
    assert loader is not None and loader.loader is not None
    maker = importlib.util.module_from_spec(loader)
    loader.loader.exec_module(maker)
    for name, data in maker.files(mini, maker.FONT).items():
        assert (maker.OUT / name).read_bytes() == data, f"{name} is not what {MAKER.name} writes"


def _descendants() -> dict[int, int]:
    """Every process descended from this one, by pid, with its resident bytes, less the `ps` that lists them."""
    with subprocess.Popen(["ps", "-A", "-o", "pid=,ppid=,rss="], stdout=subprocess.PIPE, text=True) as lister:
        listing, _ = lister.communicate()
    listing = "\n".join(line for line in listing.splitlines() if line.split()[:1] != [str(lister.pid)])
    children: dict[int, list[tuple[int, int]]] = {}
    for line in listing.splitlines():
        fields = line.split()
        if len(fields) == 3 and all(field.isdigit() for field in fields):
            pid, parent, kib = (int(field) for field in fields)
            children.setdefault(parent, []).append((pid, kib * 1024))
    found: dict[int, int] = {}
    queue = [os.getpid()]
    while queue:
        for pid, held in children.get(queue.pop(), []):
            if pid not in found:
                found[pid] = held
                queue.append(pid)
    return found


def _kill(pids) -> None:
    for pid in pids:
        with contextlib.suppress(ProcessLookupError):
            os.kill(pid, signal.SIGKILL)


@contextlib.contextmanager
def _bounded(seconds: float = BOUND_SECONDS, most_bytes: int = BOUND_BYTES) -> Iterator[None]:
    """Kill every process started during the block once it has run `seconds` or they hold more than `most_bytes` resident between them; on the way out, wait for them to end and fail when any is left, killing it."""
    before = set(_descendants())
    done = threading.Event()

    def watch() -> None:
        started = time.monotonic()
        while not done.wait(0.2):
            started_here = {pid: held for pid, held in _descendants().items() if pid not in before}
            if time.monotonic() - started > seconds or sum(started_here.values()) > most_bytes:
                _kill(started_here)

    watcher = threading.Thread(target=watch, daemon=True)
    watcher.start()
    try:
        yield
    finally:
        done.set()
        watcher.join()
        deadline = time.monotonic() + 10
        while set(_descendants()) - before and time.monotonic() < deadline:
            time.sleep(0.05)
        left = sorted(set(_descendants()) - before)
        _kill(left)
        assert left == [], f"processes left behind: {left}"


@pytest.fixture
def one_driver(tmp_path_factory, request) -> Iterator[None]:
    """Hold the run-wide driver lock and the bound (`_bounded`) for the length of a test, as the module docstring says. The sweep binary is built before the bound starts, so a `cargo build` a test would otherwise start inside it is not counted against the bound's bytes."""
    basetemp = tmp_path_factory.getbasetemp()
    root = basetemp.parent if hasattr(request.config, "workerinput") else basetemp
    with store_lock.hold_flock(root / "sweep-run-one-driver.lock"):
        sweep_binary.ensure_built()
        with _bounded():
            yield


def _stand_in(directory: Path, body: str) -> Path:
    program = directory / "unit"
    program.write_text(f"#!/bin/sh\n{body}\n")
    program.chmod(0o755)
    return program


@pytest.mark.usefixtures("one_driver")
def test_a_failing_unit_raises_the_python_drivers_error_after_the_unit_it_names(mini, tmp_path):
    """A unit that fails, here gate:conform's ss06+ss07 unit, ends both drivers with the error `sweep_binary.run_reaped` raises for it, the binary's run naming the unit first, and leaves no unit's process running."""
    program = _stand_in(
        tmp_path,
        "case \"$*\" in *--config=ss06+ss07*) echo 'ams-sweep: boom' >&2; exit 1;; esac\n"
        f'exec "{_binary_copy(tmp_path)}" "$@"',
    )
    out_dir = _build(tmp_path, mini.font)
    with pytest.raises(sweep_binary.SweepRunError) as python:
        parity.python_conform(
            mini.spec, out_dir, MAX_LENGTH, 4, mini.glyphs, mini.sides, "python.json", program=program
        )
    with pytest.raises(sweep_binary.SweepRunError) as rust:
        parity.rust_conform(
            mini.spec, out_dir, MAX_LENGTH, 4, mini.glyphs, mini.sides, "rust.json", program=program
        )
    assert str(python.value) == "the sweep binary exited 1 on sweep-font: ams-sweep: boom"
    assert str(rust.value) == f"unit 3 of 75 (ss06+ss07, swept whole): {python.value}"
    assert not (out_dir / "rust.json").exists()


@pytest.mark.usefixtures("one_driver")
def test_a_stop_signal_to_the_binary_raises_cycle_stopped_and_leaves_no_unit(mini, tmp_path):
    """SIGTERM sent to the binary while its units run kills every unit's process and ends the run with 128 plus the signal's number, which the exec raises as the `artifact_cycle.CycleStopped` the Python driver's stop raises, as `deep_sweep.main` catches it."""
    from engine.tools.artifact_cycle import CycleStopped

    sweep_binary.ensure_built()
    parents = tmp_path / "parents"
    program = _stand_in(tmp_path, f'echo "$PPID" >> "{parents}"\nwhile :; do sleep 1; done')
    out_dir = _build(tmp_path, mini.font)

    def stop() -> None:
        deadline = time.monotonic() + 30
        while not parents.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        time.sleep(0.2)
        os.kill(int(parents.read_text().split()[0]), signal.SIGTERM)

    stopper = threading.Thread(target=stop)
    stopper.start()
    with pytest.raises(CycleStopped) as stopped:
        sweep_run_exec.conform_sweep(
            mini.spec, out_dir, MAX_LENGTH, 3, mini.glyphs, mini.sides, say=None, unit_program=program
        )
    stopper.join()
    assert stopped.value.signum == signal.SIGTERM
