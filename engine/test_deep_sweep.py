"""Tests for the on-demand deep sweep's decisions, with the sweep stubbed out: which inputs it refuses, what it records on a pass, what it clears on a failure, the per-edit sweep's green record it writes, the width it runs at and the price per unit that width comes from, the units it splits the configurations into and how it merges them back, the plan-time check that lets a configuration shape only the texts that name a rune it renames and the counts that follow from it, how the runner shares its width between spawn units and units on threads and kills every unit's process when one fails, the progress report's interval, estimate, and lines, how each unit's count reaches the parent's reports, and the targeted mode's texts, units, price, runner, and green record. A settlement unit's sweep is `ams-sweep sweep-font`, which `engine/test_sweep_font.py` holds equal to `conform._conformance_config` and runs through this runner over a mini font, and so is a targeted unit's, over its list of texts, which that file holds equal to the Python targeted unit it restates; the overlay's and the cosmetic configurations' is `conform.conformance_config_worker`, which the font-facing gates already exercise; `engine/test_conform.py` checks that the units partition a configuration's texts."""

import dataclasses
import gzip
import json
import multiprocessing
import os
import queue
import signal
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import cast

import pytest

from engine.pipeline import conform, model, row_delta, table
from engine.pipeline.model import ResolvedSpec
from engine.tools import artifact_cycle as ac
from engine.tools import console, cycle_paths, deep_sweep, memory_budget, peak_rss

MACHINE_48_GIB = 51_539_607_552
MACHINE_HP_DESKTOP = 32_700_000_000
CHECKS: list = []


@pytest.fixture
def bench(tmp_path, monkeypatch):
    """A stub repo root with a behavior-class sidecar and the compile code files, a tables stamp that counts as current, the deep replay's structure stamp and the tables' imported windows stubbed, since the stub root holds no spec or windows to read them from, `AMS_DEEP_SWEEP_JOBS`, `AMS_DEEP_SWEEP_REPORT_SECONDS` and `AMS_DEEP_SWEEP_MEMO_WINDOWS` unset whatever the developer's shell sets, and every green record and journal line redirected so nothing touches engine/out. The journal lines land in `CHECKS`."""
    from engine.pipeline.emit_gsub import BEHAVIOR_CLASSES_FORMAT

    build_out = tmp_path / "engine" / "out" / "build"
    build_out.mkdir(parents=True)
    (build_out / "behavior_classes.json").write_text(
        json.dumps({"format": BEHAVIOR_CLASSES_FORMAT, "classes": ["namer-dot", "settle:bk0-la2"]})
    )
    for rel in ac.COMPILE_CODE_FILES:
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"# {rel}\n")
    monkeypatch.setattr(deep_sweep, "ROOT", tmp_path)
    monkeypatch.setattr(cycle_paths, "DEEP_SWEEP_GREEN", tmp_path / "deep-sweep-green.json")
    monkeypatch.setattr(cycle_paths, "CONFORM_GREEN", tmp_path / "conform-green.json")
    monkeypatch.setattr(deep_sweep, "tables_stamped", lambda: True)
    monkeypatch.setattr(cycle_paths, "DEEP_REPLAY_GREEN", tmp_path / "deep-replay-green.json")
    monkeypatch.setattr(cycle_paths, "TARGETED_SWEEP_GREEN", tmp_path / "targeted-sweep-green.json")
    monkeypatch.setattr(
        deep_sweep, "refresh_deep_replay", lambda max_length, runes, structure, imports: max_length
    )
    monkeypatch.setattr(deep_sweep, "deep_replay_structure_stamp", lambda root=None, spec=None: "structure-1")
    monkeypatch.setattr(deep_sweep, "tables_imports_digest", lambda root=None: "imports-1")
    monkeypatch.delenv(deep_sweep.JOBS_ENV, raising=False)
    monkeypatch.delenv(deep_sweep.REPORT_ENV, raising=False)
    monkeypatch.delenv(deep_sweep.MEMO_WINDOWS_ENV, raising=False)
    CHECKS.clear()
    monkeypatch.setattr(deep_sweep, "record_check", lambda result, **kw: CHECKS.append((result.outcome, kw)))
    return tmp_path


PEAKS = {config: 1_000 + index for index, config in enumerate(conform.ACCEPTANCE_CONFIGS)}

TOY_ALPHABET = ("a", "b", "c")


def _plan(
    units: tuple[deep_sweep.SweepUnit, ...],
    unconfined=None,
    memo_windows: int = deep_sweep.DEEP_SWEEP_MEMO_WINDOWS,
) -> deep_sweep.SweepPlan:
    return deep_sweep.SweepPlan(
        spec=cast(ResolvedSpec, None),
        glyphs={},
        units=units,
        memo_windows=memo_windows,
        unconfined=unconfined or {},
    )


def _stub_plan(monkeypatch, unconfined=None):
    units = deep_sweep.sweep_units(TOY_ALPHABET, 5)
    monkeypatch.setattr(
        deep_sweep,
        "plan_sweep",
        lambda max_length, memo_windows: _plan(units, unconfined, memo_windows),
    )


def _stub_sweep(monkeypatch, summary, swept=None):
    _stub_plan(monkeypatch)

    def fake(plan, max_length, jobs, report_every):
        if swept is not None:
            swept.append((max_length, jobs, report_every))
        return summary, dict(PEAKS)

    monkeypatch.setattr(deep_sweep, "run_sweep", fake)


def test_a_root_without_a_behavior_class_sidecar_is_refused(bench, monkeypatch):
    (bench / "engine" / "out" / "build" / "behavior_classes.json").unlink()
    _stub_sweep(monkeypatch, {"pass": True, "divergences": 0})
    with pytest.raises(SystemExit, match="behavior-class sidecar"):
        deep_sweep.main([])


@pytest.mark.parametrize("answers", [(False,), (True, False)])
def test_a_stale_tables_stamp_is_refused(bench, monkeypatch, answers):
    """The sweep requires tables stamped from the sources on disk, not a green record. A --gates-only pass can leave a sweepable font without recording a green, and a failed interactive run deletes the green record without changing the artifacts. It checks the stamp before it loads the spec for the deep replay's structure stamp, so a tree whose runes do not load gets this refusal, and again after it reads that stamp and the imported windows, so it records them only when the checks on both sides of that read pass."""
    swept: list = []
    _stub_sweep(monkeypatch, {"pass": True, "divergences": 0}, swept)
    stamped = iter(answers)
    monkeypatch.setattr(deep_sweep, "tables_stamped", lambda: next(stamped))
    read: list = []

    def structure(root=None, spec=None):
        read.append(root)
        return "structure-1"

    monkeypatch.setattr(deep_sweep, "deep_replay_structure_stamp", structure)
    with pytest.raises(SystemExit, match="stale relative to the runes"):
        deep_sweep.main([])
    assert len(read) == len(answers) - 1
    assert swept == []


def test_tables_stamped_asks_the_enumerations_own_stamp(monkeypatch):
    calls: list = []
    monkeypatch.setattr(deep_sweep.run_build, "tables_inputs", lambda: "stamp")
    monkeypatch.setattr(
        deep_sweep.run_build,
        "serialized_tables",
        lambda out_dir, inputs: calls.append((out_dir, inputs)),
    )
    assert deep_sweep.tables_stamped() is False
    assert calls == [(deep_sweep.run_build.OUT_DIR, "stamp")]
    monkeypatch.setattr(deep_sweep.run_build, "serialized_tables", lambda out_dir, inputs: {})
    assert deep_sweep.tables_stamped() is True


def test_a_max_length_below_the_per_edit_sweep_is_refused(bench, monkeypatch):
    swept: list = []
    _stub_sweep(monkeypatch, {"pass": True, "divergences": 0}, swept)
    with pytest.raises(SystemExit, match="shorter than the per-edit sweep"):
        deep_sweep.main(["--max-length", str(ac.CONFORM_MAX_LENGTH_DEFAULT - 1)])
    assert swept == []


def test_a_green_run_records_its_max_length_and_hands_the_per_edit_sweep_its_green(bench, monkeypatch):
    swept: list = []
    _stub_sweep(monkeypatch, {"pass": True, "divergences": 0}, swept)
    assert deep_sweep.main(["--max-length", "6", "--jobs", "3"]) == 0
    assert swept == [(6, 3, deep_sweep.REPORT_SECONDS_DEFAULT)]
    record = ac.read_green_record(bench / "deep-sweep-green.json")
    assert record is not None
    assert record["max_length"] == 6
    assert record["fingerprint"] == ac.deep_sweep_skip_fingerprint(bench)
    assert "class:namer-dot" in record["files"]
    per_edit = ac.read_green_record(bench / "conform-green.json")
    assert per_edit is not None
    assert per_edit["fingerprint"] == ac.conform_skip_fingerprint(bench, ac.CONFORM_MAX_LENGTH_DEFAULT)


def test_a_red_run_records_nothing_and_clears_a_contradicted_green(bench, monkeypatch):
    fingerprint = ac.deep_sweep_skip_fingerprint(bench)
    assert fingerprint is not None
    ac.record_deep_sweep_green(fingerprint, 5, path=bench / "deep-sweep-green.json")
    _stub_sweep(monkeypatch, {"pass": False, "divergences": 2})
    assert deep_sweep.main([]) == 1
    assert ac.read_green_record(bench / "deep-sweep-green.json") is None
    assert ac.read_green_record(bench / "conform-green.json") is None


def test_a_build_finishing_mid_sweep_records_nothing(bench, monkeypatch, capsys):
    _stub_sweep(monkeypatch, {"pass": True, "divergences": 0})
    real = ac.deep_sweep_skip_fingerprint
    calls = [0]

    def moving(root=bench):
        calls[0] += 1
        return f"{real(root)}-{calls[0]}"

    monkeypatch.setattr(deep_sweep, "deep_sweep_skip_fingerprint", moving)
    assert deep_sweep.main([]) == 0
    assert ac.read_green_record(bench / "deep-sweep-green.json") is None
    assert "inputs changed while it ran" in capsys.readouterr().out


def _stub_runes_and_sweep(monkeypatch, edit_mid_sweep, replay_kept=None, unconfined=None):
    current = {"qsPea": "p1"}
    monkeypatch.setattr("engine.pipeline.fingerprint.rune_digests", lambda root: dict(current))
    replay = {"structure": "structure-1", "imports": "imports-1"}
    monkeypatch.setattr(
        deep_sweep, "deep_replay_structure_stamp", lambda root=None, spec=None: replay["structure"]
    )
    monkeypatch.setattr(deep_sweep, "tables_imports_digest", lambda root=None: replay["imports"])

    checks: list = []

    def stamped():
        checks.append(None)
        if len(checks) == 2:
            replay.update(structure="structure-2", imports="imports-2")
        return True

    monkeypatch.setattr(deep_sweep, "tables_stamped", stamped)

    def fake(plan, max_length, jobs, report_every):
        if edit_mid_sweep:
            current["qsPea"] = "p2"
        return {"pass": True, "divergences": 0}, dict(PEAKS)

    _stub_plan(monkeypatch, unconfined=unconfined)
    monkeypatch.setattr(deep_sweep, "run_sweep", fake)
    refreshed: list = []

    def refresh(max_length, runes, structure, imports):
        refreshed.append((max_length, runes, structure, imports))
        return replay_kept or max_length

    monkeypatch.setattr(deep_sweep, "refresh_deep_replay", refresh)
    return refreshed


def test_a_green_sweep_at_the_replay_max_length_refreshes_the_deep_replay_with_what_it_read_before_the_second_tables_check(
    bench, monkeypatch, capsys
):
    """The refresh records the rune digests, the deep replay's structure stamp and the tables' imported windows read before `main`'s second check that the tables were built from the sources on disk, even when the stamp and the windows move during that check, so the stamp and the windows it records are the ones read between two passing checks."""
    refreshed = _stub_runes_and_sweep(monkeypatch, edit_mid_sweep=False)
    assert deep_sweep.main(["--max-length", str(ac.DEEP_REPLAY_MAX_LENGTH_DEFAULT)]) == 0
    assert refreshed == [(ac.DEEP_REPLAY_MAX_LENGTH_DEFAULT, {"qsPea": "p1"}, "structure-1", "imports-1")]
    assert "deep replay: green too" in capsys.readouterr().out


def test_a_rune_edited_mid_sweep_leaves_the_deep_replay_unrecorded(bench, monkeypatch, capsys):
    """The swept font was built from the runes read before the sweep started. A rune edit that adds no behavior class leaves the sweep's own key alone, but the deep replay's record keys on rune digests, so it is refreshed only with that snapshot and only while the runes on disk still match it."""
    refreshed = _stub_runes_and_sweep(monkeypatch, edit_mid_sweep=True)
    assert deep_sweep.main(["--max-length", str(ac.DEEP_REPLAY_MAX_LENGTH_DEFAULT)]) == 0
    assert refreshed == []
    assert "runes changed while the sweep ran" in capsys.readouterr().out
    assert ac.read_green_record(bench / "deep-sweep-green.json") is not None


def test_a_shallower_green_names_the_deeper_length_each_record_keeps(bench, monkeypatch, capsys):
    """A green run shallower than the recorded green under the same key, whose deep replay refresh also finds that record deeper over the same runes, names the maximum length each record keeps instead of claiming its own was recorded."""
    fingerprint = ac.deep_sweep_skip_fingerprint(bench)
    assert fingerprint is not None
    ac.record_deep_sweep_green(
        fingerprint, 6, files=ac.deep_sweep_skip_files(bench), path=bench / "deep-sweep-green.json"
    )
    _stub_runes_and_sweep(monkeypatch, edit_mid_sweep=False, replay_kept=6)
    assert deep_sweep.main(["--max-length", "5"]) == 0
    out = capsys.readouterr().out
    assert "deep sweep: green at maximum length 5 — deep-sweep-green.json keeps maximum length 6" in out
    assert "as `default` does, and deep-replay-green.json keeps maximum length 6" in out
    assert "recorded in deep-sweep-green.json" not in out


def test_a_failed_plan_time_check_refreshes_neither_record(bench, monkeypatch, capsys):
    """A configuration that failed the plan-time check shapes every text, but both refreshes stand for the texts the other configurations skip only through the check, so a green run whose plan names any failure records its own green and refreshes neither gate:conform's record nor the deep replay's, and says why."""
    refreshed = _stub_runes_and_sweep(
        monkeypatch, edit_mid_sweep=False, unconfined={"ss03": ("qsFee.yaml:policy.extend[0]",)}
    )
    assert deep_sweep.main(["--max-length", str(ac.DEEP_REPLAY_MAX_LENGTH_DEFAULT)]) == 0
    assert refreshed == []
    assert ac.read_green_record(bench / "deep-sweep-green.json") is not None
    assert ac.read_green_record(bench / "conform-green.json") is None
    out = capsys.readouterr().out
    assert "deep replay: not recorded — ss03 failed the plan-time check" in out
    assert "gate:conform: not refreshed — ss03 failed the plan-time check" in out


def test_status_exits_on_whether_the_sweep_is_current(bench, monkeypatch, capsys):
    _stub_sweep(monkeypatch, {"pass": True, "divergences": 0})
    assert deep_sweep.main(["--status"]) == 1
    assert "never-run" in capsys.readouterr().out
    deep_sweep.main(["--max-length", "5"])
    assert deep_sweep.main(["--status"]) == 0
    assert "current" in capsys.readouterr().out
    assert deep_sweep.main(["--status", "--max-length", "7"]) == 1


def test_every_fleet_machine_sweeps_as_many_units_as_it_has_cores_at_the_window_ceiling():
    """Every settlement unit is priced at its window ceiling, which its walk memo never passes at any maximum length or on any alphabet, so the width does not depend on either. At DEEP_SWEEP_MEMO_WINDOWS, 7/8 of 2^23, a unit is priced at 0.94 GB, and every fleet machine (`doc/fleet.md`) sweeps as many of the 285 units of maximum length 5 on the alphabet of all 44 letters at once as it has cores, with no shortfall: the 48 GiB MacBook Pro 18 and Mac mini 12, and the HP desktop, at the 32.70 GB it prints, 16. A sweep with fewer units than cores runs them all at once. At the next table size, 7/8 of 2^24, the HP desktop would fit 13, which is why the ceiling is no larger. The suite does not catch a per-window cost that is too low: only a real run's check line, which records each configuration's highest unit peak beside its estimate, does."""
    ceiling = deep_sweep.DEEP_SWEEP_MEMO_WINDOWS
    assert ceiling == 7 * 2**23 // 8
    price = deep_sweep.settlement_unit_bytes(ceiling)
    assert price == deep_sweep.DEEP_SWEEP_UNIT_BYTES + ceiling * deep_sweep.DEEP_SWEEP_WINDOW_BYTES
    assert peak_rss.format_gb(price) == "0.94"
    for cores, total in ((18, MACHINE_48_GIB), (12, MACHINE_48_GIB), (16, MACHINE_HP_DESKTOP)):
        assert deep_sweep.sweep_width(price, 285, ncores=cores, total_bytes=total) == cores
        assert deep_sweep.memory_shortfall(price, total_bytes=total) is None
    assert deep_sweep.sweep_width(price, 16, ncores=18, total_bytes=MACHINE_48_GIB) == 16
    larger = deep_sweep.settlement_unit_bytes(7 * 2**24 // 8)
    assert deep_sweep.sweep_width(larger, 285, ncores=16, total_bytes=MACHINE_HP_DESKTOP) == 13


def test_a_unit_is_priced_at_its_ceiling_and_a_slot_at_no_less_than_a_spawn_process():
    """A settlement unit's price is DEEP_SWEEP_UNIT_BYTES beside DEEP_SWEEP_WINDOW_BYTES for each window of its ceiling, whatever the maximum length. Every slot can hold a spawn process, the overlay's or a cosmetic configuration's, so a ceiling stated low enough to price a settlement unit below WORKER_BASE_BYTES leaves each slot priced at WORKER_BASE_BYTES."""
    assert (
        deep_sweep.settlement_unit_bytes(1_000)
        == deep_sweep.DEEP_SWEEP_UNIT_BYTES + 1_000 * deep_sweep.DEEP_SWEEP_WINDOW_BYTES
    )
    tiny = deep_sweep.settlement_unit_bytes(1)
    assert tiny < deep_sweep.WORKER_BASE_BYTES
    total = 100_000_000_000
    room = total - memory_budget.os_reserve_bytes(total_bytes=total) - deep_sweep.WORKER_BASE_BYTES
    assert (
        deep_sweep.sweep_width(tiny, 10_000, ncores=10_000, total_bytes=total)
        == room // deep_sweep.WORKER_BASE_BYTES
    )


def test_the_overlay_runs_in_a_settlement_units_slot_and_its_need_is_subtracted():
    """The overlay's worker holds far less than a settlement unit, so it is not sized as one, and it never gets a slot of its own: once it finishes, its slot takes a settlement unit, so a slot of its own would let one more settlement unit run than the memory fits. Its need is still subtracted, so a machine with room for five settlement units but not for the overlay beside them runs four. With room to spare, the width is the cores or the units, whichever is fewer."""
    roomy = 1_000_000_000_000
    need = 10_000_000_000
    assert deep_sweep.sweep_width(need, 181, ncores=18, total_bytes=roomy) == 18
    assert deep_sweep.sweep_width(need, 7, ncores=18, total_bytes=roomy) == 7
    total = 100_000_000_000
    room = total - memory_budget.os_reserve_bytes(total_bytes=total) - deep_sweep.WORKER_BASE_BYTES
    assert deep_sweep.sweep_width(room // 5, 181, ncores=18, total_bytes=total) == 5
    assert deep_sweep.sweep_width(room // 5 + 1, 181, ncores=18, total_bytes=total) == 4
    assert "the cosmetic configurations run first in their slots" in deep_sweep.sweep_width_derivation(
        need, 181, ncores=18, total_bytes=roomy
    )


def _longest(config: str, max_length: int) -> int:
    """The longest text `config`'s units shape in a sweep to `max_length`."""
    if config in conform.OVERLAY_CONFIGS:
        return conform.OVERLAY_MAX_LENGTH
    if config in conform.COSMETIC_CONFIGS:
        return conform.COSMETIC_MAX_LENGTH
    return max_length


def test_the_units_are_the_overlay_whole_then_each_settlement_configuration_by_last_symbol():
    """The pool takes the overlay first, whole, then each cosmetic configuration, whole, then each settlement configuration in order, one unit per alphabet symbol in the alphabet's order. A settlement unit shapes one text in every alphabet's worth of each length, so a configuration's units shape every text between them, the overlay shapes its own two lengths, and a cosmetic configuration its own three."""
    units = deep_sweep.sweep_units(TOY_ALPHABET, 4)
    whole = [("ss10", None)] + [(config, None) for config in conform.COSMETIC_CONFIGS]
    assert [(unit.config, unit.last) for unit in units] == whole + [
        (config, symbol) for config in conform.SETTLEMENT_CONFIGS for symbol in TOY_ALPHABET
    ]
    assert units[0].overlay and units[0].texts == 3 + 9
    assert all(unit.cosmetic and unit.texts == 3 + 9 + 27 for unit in units[1 : len(whole)])
    assert all(
        unit.texts == 1 + 3 + 9 + 27 and not unit.overlay and not unit.cosmetic
        for unit in units[len(whole) :]
    )
    assert sum(unit.texts for unit in units if unit.config == "default") == 3 + 9 + 27 + 81


def test_a_unit_with_trigger_letters_counts_the_texts_that_contain_one():
    """A settlement configuration with trigger letters shapes, in the unit of a trigger letter, every text that ends in it, and in any other unit only the texts that contain one, which `conform.sweep_texts` yields; the units' counts sum to `run_build_gates.config_texts`' count for the configuration. The other configurations, and the overlay, keep every text."""
    triggers = {"ss03": frozenset("a"), "ss04": frozenset("bc")}
    units = deep_sweep.sweep_units(TOY_ALPHABET, 4, triggers)
    spec = _gated_spec(("qsTea",))
    alphabet = conform.spec_alphabet(spec)
    for unit in units:
        if unit.overlay:
            assert unit.texts == 3 + 9 and not unit.triggers
            continue
        if unit.cosmetic:
            assert unit.texts == 3 + 9 + 27 and not unit.triggers
            continue
        assert unit.triggers == triggers.get(unit.config, frozenset())
        assert unit.texts == sum(
            1
            for length in range(1, 5)
            for _ in conform.sweep_texts(TOY_ALPHABET, length, unit.last, unit.triggers)
        )
    assert {unit.texts for unit in units if unit.config == "ss03" and unit.last == "a"} == {1 + 3 + 9 + 27}
    letters = {"ss03": frozenset(alphabet[1])}
    counts = deep_sweep.config_texts(spec, 4, letters)
    for config in conform.ACCEPTANCE_CONFIGS:
        longest = _longest(config, 4)
        assert counts[config] == sum(
            1
            for length in range(1, longest + 1)
            for _ in conform.sweep_texts(alphabet, length, triggers=letters.get(config, frozenset()))
        )
    assert counts["ss03"] == sum(
        unit.texts for unit in deep_sweep.sweep_units(alphabet, 4, letters) if unit.config == "ss03"
    )


def test_settlement_units_go_largest_first_and_units_of_one_size_keep_their_order():
    """Trigger letters make a configuration's units differ in size, and the pool takes the settlement units largest first, so no large unit starts after the small ones have run. Units of one size keep `conform.SETTLEMENT_CONFIGS` order and then the alphabet's, and the overlay and the cosmetic configurations stay first. `ss03`'s ·a unit and every unit of a configuration without trigger letters shape all 40 texts that end in their symbol, `ss04`'s ·a unit the 36 of them that contain ·b or ·c, and `ss03`'s ·b and ·c units the 25 that contain ·a."""
    triggers = {"ss03": frozenset("a"), "ss04": frozenset("bc")}
    units = deep_sweep.sweep_units(TOY_ALPHABET, 4, triggers)
    whole = 1 + len(conform.COSMETIC_CONFIGS)
    assert units[0].overlay and all(unit.cosmetic for unit in units[1:whole])
    settlement = units[whole:]
    position = {config: index for index, config in enumerate(conform.SETTLEMENT_CONFIGS)}
    order = [(-unit.texts, position[unit.config], TOY_ALPHABET.index(unit.last or "")) for unit in settlement]
    assert order == sorted(order)
    assert {unit.texts for unit in settlement} == {40, 36, 25}
    assert [(unit.config, unit.last) for unit in settlement[-3:]] == [
        ("ss04", "a"),
        ("ss03", "b"),
        ("ss03", "c"),
    ]


def _gated_spec(right: tuple[str, ...]) -> ResolvedSpec:
    """A spec of the space, ·Tea with an ss03 unlock row, and ·Fee with an ss03 extend record whose right slot names `right`."""
    tea = model.Rune(
        "qsTea",
        codepoint=0xE652,
        stances={
            "full": model.Stance(
                "full",
                "stroke",
                surface=model.Surface(unlocks=(model.Unlock(feature="ss03", entry="x-height"),)),
            )
        },
    )
    extend = model.PolicyRecord(
        kind="extend",
        when=model.When(right=model.Condition(family=right), feature="ss03"),
        exit="x-height",
        by=1,
        provenance=model.Provenance("glyph_data/runes/qsFee.yaml", "policy.extend[0]"),
    )
    fee = model.Rune("qsFee", codepoint=0xE658, policy=model.Policy(extend=(extend,)))
    return ResolvedSpec(
        runes={"qsTea": tea, "qsFee": fee},
        registry=model.ScriptRegistry(boundary_tokens={"space": model.BoundaryToken(0x20, True)}),
    )


def test_a_record_gated_on_ss03_whose_window_can_lack_tea_makes_ss03_shape_every_text(monkeypatch):
    """The plan-time check passes when every record gated on a feature restricts a slot of its window to a rune that feature renames: ·Fee's ss03 extend toward ·Tea, ·Tea being the rune ss03 renames. ss03 and ss03+ss05 then shape only the texts that name ·Tea, while `default`, ss04 and ss05, which rename nothing here, shape every text. Pointed at ·Fee instead, the record can fire in a window without ·Tea, so both configurations fail the check, the plan line names the record, and their units shape every text."""
    monkeypatch.setattr(deep_sweep.run_build, "tables_inputs", lambda: "stamp")
    monkeypatch.setattr(deep_sweep.run_build, "serialized_tables", lambda out_dir, inputs: {})
    monkeypatch.setattr(deep_sweep.run_build, "mint_cell_glyphs", lambda spec, serialized: {})
    monkeypatch.setattr(deep_sweep, "build_kern_sides", lambda: None)
    every = 3 + 9 + 27
    named = every - (2 + 4 + 8)
    for right, swept, failed in ((("qsTea",), named, {}), (("qsFee",), every, {"ss03", "ss03+ss05"})):
        spec = _gated_spec(right)
        monkeypatch.setattr("engine.pipeline.spec_load.load_default_spec", lambda: spec)
        plan = deep_sweep.plan_sweep(3, deep_sweep.DEEP_SWEEP_MEMO_WINDOWS)
        assert set(plan.unconfined) == set(failed)
        assert plan.trigger_runes == ({} if failed else {"ss03": {"qsTea"}, "ss03+ss05": {"qsTea"}})
        texts = {
            config: sum(unit.texts for unit in plan.units if unit.config == config)
            for config in conform.SETTLEMENT_CONFIGS
        }
        assert texts == {
            **{config: every for config in conform.SETTLEMENT_CONFIGS},
            "ss03": swept,
            "ss03+ss05": swept,
        }
        clause = deep_sweep.triggers_clause(plan)
        if failed:
            assert (
                "ss03 shapes every text because glyph_data/runes/qsFee.yaml:policy.extend[0] restricts no slot"
                in clause
            )
        else:
            assert "ss03 and ss03+ss05 only the texts that name qsTea" in clause


def test_a_stated_width_replaces_the_derived_one(bench, monkeypatch, capsys):
    """`AMS_DEEP_SWEEP_JOBS` states the width and `--jobs` overrides it; either is narrowed to the unit count and checked against nothing else. A value that is not a bare count raises an error naming the variable before anything is swept. With neither, the width is the one this machine's memory fits."""
    swept: list = []
    _stub_sweep(monkeypatch, {"pass": True, "divergences": 0}, swept)
    monkeypatch.setenv(deep_sweep.JOBS_ENV, "2")
    assert deep_sweep.main([]) == 0
    assert f"at 2 jobs stated by {deep_sweep.JOBS_ENV}" in capsys.readouterr().out
    assert deep_sweep.main(["--jobs", "3"]) == 0
    assert "at 3 jobs stated by --jobs" in capsys.readouterr().out
    assert deep_sweep.main(["--jobs", "9"]) == 0
    assert deep_sweep.main(["--jobs", "99"]) == 0
    units = len(deep_sweep.sweep_units(TOY_ALPHABET, 5))
    assert [jobs for _, jobs, _ in swept] == [2, 3, 9, units]
    monkeypatch.setenv(deep_sweep.JOBS_ENV, "2GB")
    with pytest.raises(RuntimeError, match=deep_sweep.JOBS_ENV):
        deep_sweep.main([])
    assert len(swept) == 4
    monkeypatch.delenv(deep_sweep.JOBS_ENV)
    assert deep_sweep.main([]) == 0
    assert swept[-1][1] == deep_sweep.sweep_width(
        deep_sweep.settlement_unit_bytes(deep_sweep.DEEP_SWEEP_MEMO_WINDOWS), units
    )


def test_a_stated_window_ceiling_prices_each_unit_and_reaches_the_plan(bench, monkeypatch, capsys):
    """Without `AMS_DEEP_SWEEP_MEMO_WINDOWS` the plan carries DEEP_SWEEP_MEMO_WINDOWS. A stated ceiling replaces it in the plan, and a settlement unit is priced at the ceiling, which the plan line and the check line's estimate both show. A value that is not a bare count of at least one raises an error naming the variable before anything is swept."""
    swept: list = []
    _stub_sweep(monkeypatch, {"pass": True, "divergences": 0}, swept)
    planned: list[int] = []
    stub = deep_sweep.plan_sweep
    monkeypatch.setattr(
        deep_sweep,
        "plan_sweep",
        lambda max_length, memo_windows: planned.append(memo_windows) or stub(max_length, memo_windows),
    )
    assert deep_sweep.main([]) == 0
    monkeypatch.setenv(deep_sweep.MEMO_WINDOWS_ENV, "400")
    assert deep_sweep.main([]) == 0
    assert planned == [deep_sweep.DEEP_SWEEP_MEMO_WINDOWS, 400]
    capped = deep_sweep.settlement_unit_bytes(400)
    assert capped == deep_sweep.DEEP_SWEEP_UNIT_BYTES + 400 * deep_sweep.DEEP_SWEEP_WINDOW_BYTES
    assert (
        f"releases its memos before they pass 400 windows, so it is priced at {peak_rss.format_gb(capped)} GB,"
        in capsys.readouterr().out
    )
    assert CHECKS[-1][1]["worker_estimate_bytes"]["default"] == capped
    for stated in ("0", "5e6", "4GB"):
        monkeypatch.setenv(deep_sweep.MEMO_WINDOWS_ENV, stated)
        with pytest.raises(RuntimeError, match=deep_sweep.MEMO_WINDOWS_ENV):
            deep_sweep.main([])
    assert len(swept) == 2


def test_each_run_records_every_workers_peak_beside_its_estimate(bench, monkeypatch):
    """Green or red, a run writes one `conform-deep` check line with each configuration's highest unit peak footprint and the need its width was derived from: the settlement unit's price for a settlement configuration, and a spawn process's for the overlay and each cosmetic configuration."""
    _stub_sweep(monkeypatch, {"pass": True, "divergences": 0})
    assert deep_sweep.main([]) == 0
    _stub_sweep(monkeypatch, {"pass": False, "divergences": 2})
    assert deep_sweep.main([]) == 1
    assert [outcome for outcome, _ in CHECKS] == ["green", "red"]
    estimate = deep_sweep.settlement_unit_bytes(deep_sweep.DEEP_SWEEP_MEMO_WINDOWS)
    for _, kw in CHECKS:
        assert kw["worker_peak_footprint_bytes"] == PEAKS
        assert kw["worker_estimate_bytes"] == {
            config: estimate if config in conform.SETTLEMENT_CONFIGS else deep_sweep.WORKER_BASE_BYTES
            for config in conform.ACCEPTANCE_CONFIGS
        }


def test_a_unit_that_exceeds_the_machine_is_refused_unless_a_width_is_stated(bench, monkeypatch, capsys):
    """A settlement unit estimated past a fleet machine's memory in all is refused by `memory_shortfall`, and one past its memory less the reserve but within the memory is only warned about. At the checked-in window ceiling a unit reaches neither, so only a ceiling stated far above it can. `main` refuses such a run before sweeping anything and names the way to run it anyway; a stated width starts it with the warning instead."""
    beyond = deep_sweep.settlement_unit_bytes(500_000_000)
    assert (
        deep_sweep.memory_shortfall(
            deep_sweep.settlement_unit_bytes(deep_sweep.DEEP_SWEEP_MEMO_WINDOWS), total_bytes=MACHINE_48_GIB
        )
        is None
    )
    shortfall = deep_sweep.memory_shortfall(beyond, total_bytes=MACHINE_48_GIB)
    assert shortfall is not None and shortfall[0]
    shortfall = deep_sweep.memory_shortfall(48_000_000_000, total_bytes=MACHINE_48_GIB)
    assert shortfall is not None and not shortfall[0] and "may swap" in shortfall[1]
    swept: list = []
    _stub_sweep(monkeypatch, {"pass": True, "divergences": 0}, swept)
    _stub_plan(monkeypatch)
    monkeypatch.setenv(deep_sweep.MEMO_WINDOWS_ENV, str(10**15))
    with pytest.raises(SystemExit, match=deep_sweep.JOBS_ENV):
        deep_sweep.main([])
    assert swept == []
    assert deep_sweep.main(["--jobs", "1"]) == 0
    assert "would swap for its whole length" in capsys.readouterr().out
    assert [jobs for _, jobs, _ in swept] == [1]


def test_the_report_interval_is_twenty_minutes_unless_its_variable_states_one(bench, monkeypatch, capsys):
    """`AMS_DEEP_SWEEP_REPORT_SECONDS` states the interval in decimal seconds, so a debugging run can report every few seconds, and the plan line names the interval. A value that is not a positive, finite number of seconds raises an error naming the variable before anything is swept."""
    swept: list = []
    _stub_sweep(monkeypatch, {"pass": True, "divergences": 0}, swept)
    assert deep_sweep.main([]) == 0
    assert "a progress report every 20m00s" in capsys.readouterr().out
    monkeypatch.setenv(deep_sweep.REPORT_ENV, "2.5")
    assert deep_sweep.main([]) == 0
    assert "a progress report every 2.5s" in capsys.readouterr().out
    for stated in ("0", "-60", "20m", "nan", "inf"):
        monkeypatch.setenv(deep_sweep.REPORT_ENV, stated)
        with pytest.raises(RuntimeError, match=deep_sweep.REPORT_ENV):
            deep_sweep.main([])
    assert [every for _, _, every in swept] == [1200.0, 2.5]


def test_the_estimate_places_each_queued_unit_in_the_slot_that_frees_first():
    """Two slots, running units with 100 and 300 seconds left, and two queued ones taking 200 and 50: the first queued one takes the slot freed at 100 and ends at 300, and the second takes a slot freed at 300 and ends at 350. A free slot starts a queued unit at once."""
    assert deep_sweep.schedule_finish({1: 100.0, 2: 300.0}, [(3, 200.0), (4, 50.0)], 2) == {
        1: 100.0,
        2: 300.0,
        3: 300.0,
        4: 350.0,
    }
    assert deep_sweep.schedule_finish({1: 100.0}, [(3, 200.0)], 2) == {1: 100.0, 3: 200.0}


def _many_unit_sweep() -> deep_sweep.SweepProgress:
    """Two slots over the overlay's 1,000 texts and two settlement configurations split into two units of 10,000 texts each, slots 1 and 2 for `default` and 3 and 4 for `ss03`, as read up to 115 seconds in. The overlay ran from 5 to 50 seconds, between two readings, so only its worker's own start dates it. `default`'s first unit started at 5 and ran at 100 texts a second, then 60, then 100 over its last tenth of the texts; its second took the overlay's slot at 55 and has run at 40, then 100. `ss03`'s units wait for slots."""
    units = (
        deep_sweep.SweepUnit("ss10", None, 1_000),
        deep_sweep.SweepUnit("default", "a", 10_000),
        deep_sweep.SweepUnit("default", "b", 10_000),
        deep_sweep.SweepUnit("ss03", "a", 10_000),
        deep_sweep.SweepUnit("ss03", "b", 10_000),
    )
    progress = deep_sweep.SweepProgress(units, 2, 0.0)
    progress.observe(1, 0, 5.0)
    progress.finish(0, 50.0, 1_000, began=5.0)
    progress.observe(2, 0, 55.0)
    for moment, first, second in ((55.0, 5_000, 0), (105.0, 8_000, 2_000), (115.0, 9_000, 3_000)):
        progress.observe(1, first, moment)
        progress.observe(2, second, moment)
    return progress


def test_the_estimate_runs_each_unit_at_its_own_rate_and_schedules_the_queue_at_its_kinds():
    """Each running unit's rate is taken over its last tenth of the texts, 100 a second, not its whole run's, which leaves `default`'s first unit 10 seconds and its second 70. Projected at those rates, the two whole walks take 120 and 130 seconds, so a settlement unit runs at 80 texts a second, and each queued `ss03` unit takes 125 seconds: the first from the slot freed at 10, ending at 135, and the second from the slot freed at 70, ending the sweep at 195. The units outnumber the slots, so the schedule, not the kind's rate over every unit at once, decides the finish. Once `default`'s first unit finishes at 125 and `ss03`'s first starts in its slot, that unit has shaped less than a tenth of its texts at a rate its worker's setup still slows, so it takes the settlement rate, and the second `ss03` unit starts when `default`'s second finishes."""
    progress = _many_unit_sweep()
    finishes, total = progress.estimate(115.0)
    assert finishes == pytest.approx({1: 10.0, 2: 70.0, 3: 135.0, 4: 195.0})
    assert total == pytest.approx(195.0)
    assert progress.config_finish("default", finishes) == pytest.approx(70.0)
    assert progress.config_finish("ss03", finishes) == pytest.approx(195.0)
    progress.observe(2, 4_000, 125.0)
    progress.finish(1, 125.0, 10_000)
    progress.observe(3, 300, 130.0, began=125.0)
    progress.observe(2, 4_500, 130.0)
    finishes, total = progress.estimate(130.0)
    assert finishes == pytest.approx({2: 55.0, 3: 9_700 / 80, 4: 55.0 + 125.0})
    assert total == pytest.approx(180.0)
    fresh = deep_sweep.SweepProgress(
        (deep_sweep.SweepUnit("default", "a", 100_000), deep_sweep.SweepUnit("default", "b", 100_000)), 1, 0.0
    )
    fresh.observe(0, 0, 5.0)
    assert fresh.estimate(10.0) == ({0: None, 1: None}, None)


def test_a_cosmetic_configuration_prices_only_units_of_its_own_kind():
    """A cosmetic configuration's texts stop at `conform.COSMETIC_MAX_LENGTH` and shape faster than a settlement unit's, so its finished unit does not set the settlement units' rate. Two slots: the cosmetic configuration shaped its 1,000 texts in its first second, `default`'s first unit has shaped 500 in 5 seconds and its second 400 in the 4 seconds since it took the freed slot, neither yet a tenth of its 10,000, and a third waits. The settlement rate is the running units' 100 texts a second, not the cosmetic configuration's 1,000, so the running units have 95 and 96 seconds left and the queued one ends at 195."""
    units = (
        deep_sweep.SweepUnit(conform.COSMETIC_CONFIGS[0], None, 1_000),
        deep_sweep.SweepUnit("default", "a", 10_000),
        deep_sweep.SweepUnit("default", "b", 10_000),
        deep_sweep.SweepUnit("default", "c", 10_000),
    )
    progress = deep_sweep.SweepProgress(units, 2, 0.0)
    progress.finish(0, 1.0, 1_000, began=0.0)
    progress.observe(1, 500, 5.0, began=0.0)
    progress.observe(2, 400, 5.0, began=1.0)
    assert progress.kind_rate("cosmetic", 5.0) == pytest.approx(1_000.0)
    assert progress.kind_rate("settlement", 5.0) == pytest.approx(100.0)
    finishes, total = progress.estimate(5.0)
    assert finishes == pytest.approx({1: 95.0, 2: 96.0, 3: 195.0})
    assert total == pytest.approx(195.0)


def test_a_report_is_a_counter_line_with_one_line_per_configuration_after_it():
    """The report's first line is a `[progress]` counter over every unit's texts that `console.parse_line` reads, with the elapsed time, the rate, the finish, the running units' footprint and the swap in use riding on it; one plain line per configuration follows in submission order, summing its units, counting the ones running and finished, and ending when its last unit does. The next report's rates run from this one."""
    progress = _many_unit_sweep()
    wall = 1_790_000_000.0

    def at(seconds: float) -> str:
        return time.strftime("%a %H:%M", time.localtime(wall + seconds))

    lines = progress.report(115.0, wall, {1: 2_000_000_000, 2: 1_500_000_000}, 1_250_000_000)
    assert lines == [
        f"[progress] 13000/41000 texts, 1m55s elapsed, 113 texts/s since the start, finishing in 3m15s, at {at(195)}, 2 workers hold 3.50 GB, 1.25 GB of swap in use",
        "deep sweep[ss10]: 1,000/1,000 texts, finished in 45.0s",
        f"deep sweep[default]: 12,000/20,000 texts, 2 of 2 units running, running for 1m50s, 109 texts/s since it started, finishing in 1m10s, at {at(70)}, holding 3.50 GB",
        f"deep sweep[ss03]: 0/20,000 texts, queued, finishing in 3m15s, at {at(195)}",
    ]
    event = console.parse_line(lines[0])
    assert isinstance(event, console.Progress) and (event.done, event.total) == (13_000, 41_000)
    assert all(console.parse_line(line) is None for line in lines[1:])
    progress.observe(2, 4_000, 125.0)
    progress.finish(1, 125.0, 10_000)
    progress.observe(3, 300, 130.0, began=125.0)
    progress.observe(2, 4_500, 130.0)
    later = progress.report(130.0, wall + 15, {2: None, 3: 500_000_000}, None)
    assert "187 texts/s since the last report" in later[0]
    assert later[0].endswith("1 worker holds 0.50 GB, swap unreadable")
    assert later[2].startswith("deep sweep[default]: 14,500/20,000 texts, 1 of 2 units running, 1 finished,")
    assert "167 texts/s since the last report" in later[2] and later[2].endswith("footprint unreadable")
    assert later[3].startswith("deep sweep[ss03]: 300/20,000 texts, 1 of 2 units running, running for 5.0s,")
    assert later[3].endswith("holding 0.50 GB")


def test_a_worker_writes_its_start_pid_and_counts_into_its_own_slot_only(monkeypatch):
    """Outside a pool that attached the shared arrays a worker has nowhere to write, so it gets no writer. Inside one, it records its clock start and pid in its own slot, and its writer stores each count there, leaving every other slot alone."""
    monkeypatch.setattr(deep_sweep, "_COUNTERS", None)
    assert deep_sweep._counter_writer(1) is None
    context = multiprocessing.get_context("spawn")
    shaped, pids, began = context.RawArray("q", 3), context.RawArray("q", 3), context.RawArray("d", 3)
    deep_sweep._attach_counters(shaped, pids, began)
    before = time.time()
    store = deep_sweep._counter_writer(1)
    assert store is not None
    store(4_096)
    store(8_192)
    assert list(shaped) == [0, 8_192, 0]
    assert list(pids) == [0, os.getpid(), 0]
    assert began[0] == began[2] == 0.0 and before <= began[1] <= time.time()


class _ThreadPool(ThreadPoolExecutor):
    """A thread pool in the spawn pool's place, which calls the pool's initializer in this process, so a worker stub stores its counts into the runner's own arrays, and records each shutdown it is asked for."""

    shutdowns: list[bool] = []

    def __init__(self, max_workers, mp_context, max_tasks_per_child, initializer, initargs):
        initializer(*initargs)
        super().__init__(max_workers=max_workers)

    def shutdown(self, wait=True, *, cancel_futures=False):
        _ThreadPool.shutdowns.append(wait)
        super().shutdown(wait=wait, cancel_futures=cancel_futures)

    def kill_workers(self):
        self.shutdown(wait=False, cancel_futures=True)


class _Process:
    """A stand-in for a unit's `ams-sweep` process: this process's pid, so a footprint read finds a live process, and a `kill` that only records it was asked for."""

    def __init__(self) -> None:
        self.pid = os.getpid()
        self.killed = False

    def kill(self) -> None:
        self.killed = True


def _process() -> subprocess.Popen:
    """A `_Process`, typed as the process a unit reports."""
    return cast(subprocess.Popen, _Process())


def _thread_sweep(tmp_path, monkeypatch, worker, max_length, units, settlement=None):
    """Point `run_sweep` at `worker` through a thread pool in place of the spawn pool for the overlay and the cosmetic configurations, and at `settlement` in place of `_settlement_unit` for each settlement unit, or when none is given at `worker` again, handed the unit's slot in `units` and the arguments a spawn worker gets once the unit has reported a `_Process` as spawned. The crate, the sweep binary, the spec dump, the facts file, the guard verdicts and the output directory are stubbed, and each configuration's text count is taken from the toy alphabet at `max_length` (`run_build_gates.config_texts`)."""
    monkeypatch.setattr(deep_sweep, "_COUNTERS", None)
    monkeypatch.setattr(deep_sweep.kernel_exec, "ensure_built", lambda: None)
    monkeypatch.setattr(deep_sweep.kernel_exec, "guard_sweep", lambda spec: {})
    monkeypatch.setattr(deep_sweep.kernel_exec, "_spec_dump", lambda spec: tmp_path / "spec.json")
    monkeypatch.setattr(deep_sweep.sweep_exec, "ensure_built", lambda: None)
    monkeypatch.setattr(
        deep_sweep.sweep_exec, "sweep_facts", lambda path, font_path, spec, glyphs, kern_sides: path
    )
    monkeypatch.setattr(conform, "spec_alphabet", lambda spec: TOY_ALPHABET)
    monkeypatch.setattr(deep_sweep.run_build, "OUT_DIR", tmp_path)
    monkeypatch.setattr(deep_sweep, "ProcessPoolExecutor", _ThreadPool)
    monkeypatch.setattr(deep_sweep, "_unit_worker", worker)

    def through_worker(spec, facts, font_path, unit, max_length, memo_windows, child):
        child.spawned(_process())
        slot = units.index(unit)
        return worker(
            spec, font_path, unit.config, unit.last, unit.triggers, max_length, {}, {}, memo_windows, slot
        )

    monkeypatch.setattr(deep_sweep, "_settlement_unit", settlement or through_worker)


def test_the_sweep_reports_the_counts_its_units_store_on_the_report_interval(tmp_path, monkeypatch):
    """`run_sweep` driven through a thread pool in place of the spawn pool, with every unit storing half its texts and then waiting until the third report or a later one shows them all: the overlay's and each cosmetic configuration's worker through the arrays the pool's initializer attached, and each settlement unit through its `child`, once it has reported its process as spawned. Such a report counts the stored halves, reads the footprint of every running unit by the pid its worker or its process recorded, and dates each unit from the clock start recorded for it, converted to the parent's clock. Reports come at most one to each interval of `report_every` from the start, never one per reading. Once the units return, every unit is finished with the texts it returned, each walk's samples hold the half its slot showed, and each configuration's peak is its units' highest."""
    max_length = 3
    units = deep_sweep.sweep_units(TOY_ALPHABET, max_length)
    halves = sum(unit.texts // 2 for unit in units)
    footprint_pids: list[int] = []
    monkeypatch.setattr(
        deep_sweep.peak_rss, "footprint_bytes", lambda pid: footprint_pids.append(pid) or 1_000_000_000
    )
    monkeypatch.setattr(deep_sweep.peak_rss, "swap_used_bytes", lambda: None)
    release = threading.Event()
    started: dict[int, float] = {}

    def worker(
        spec,
        font_path,
        config,
        last,
        triggers,
        max_length,
        glyphs,
        guard_verdicts,
        memo_windows,
        slot,
        kern_sides=None,
    ):
        started[slot] = time.monotonic()
        store = deep_sweep._counter_writer(slot)
        assert store is not None
        assert units[slot].overlay or units[slot].cosmetic
        assert (units[slot].config, units[slot].last) == (config, last)
        store(units[slot].texts // 2)
        release.wait(timeout=30)
        return conform.ConformanceConfigResult(config=config, sequences=units[slot].texts), 7 + slot

    def settlement(spec, facts, font_path, unit, max_length, memo_windows, child):
        slot = units.index(unit)
        started[slot] = time.monotonic()
        child.spawned(_process())
        child.counted(unit.texts // 2)
        release.wait(timeout=30)
        return conform.ConformanceConfigResult(config=unit.config, sequences=unit.texts), 7 + slot

    sweeps: list[deep_sweep.SweepProgress] = []
    reports: list[tuple[float, list[str]]] = []

    class Recorded(deep_sweep.SweepProgress):
        def __init__(self, *args) -> None:
            super().__init__(*args)
            sweeps.append(self)

        def report(self, now, wall, footprints, swap):
            lines = super().report(now, wall, footprints, swap)
            reports.append((now, lines))
            event = console.parse_line(lines[0])
            if isinstance(event, console.Progress) and event.done == halves and len(reports) >= 3:
                release.set()
            return lines

    _thread_sweep(tmp_path, monkeypatch, worker, max_length, units, settlement)
    monkeypatch.setattr(deep_sweep, "SweepProgress", Recorded)
    every = 0.2
    summary, peaks = deep_sweep.run_sweep(_plan(units), max_length, len(units), report_every=every)
    assert release.is_set()
    assert summary["pass"] and summary["sequences"] == 3 + 9 + 27
    assert peaks == {
        config: 7 + max(slot for slot, unit in enumerate(units) if unit.config == config)
        for config in conform.ACCEPTANCE_CONFIGS
    }
    (progress,) = sweeps
    intervals = [int((now - progress.started) // every) for now, _ in reports]
    assert intervals[0] >= 1 and intervals == sorted(set(intervals))
    shown = next(
        lines for _, lines in reports if f"{halves}/{sum(unit.texts for unit in units)} texts" in lines[0]
    )
    whole = len(conform.OVERLAY_CONFIGS) + len(conform.COSMETIC_CONFIGS)
    assert f"{len(units)} workers hold {len(units)}.00 GB" in shown[0]
    assert all(line.endswith("holding 1.00 GB") for line in shown[1 : 1 + whole])
    assert all(
        f"{len(TOY_ALPHABET)} of {len(TOY_ALPHABET)} units running, running for" in line
        and line.endswith(f"holding {len(TOY_ALPHABET)}.00 GB")
        for line in shown[1 + whole :]
    )
    assert set(footprint_pids) == {os.getpid()}
    for slot, walk in enumerate(progress.walks):
        assert walk.first is not None and walk.first[0] == pytest.approx(started[slot], abs=0.05)
        assert walk.finished is not None and walk.done == units[slot].texts
        assert any(done == units[slot].texts // 2 for _, done in walk.samples)


def test_the_units_merge_per_configuration_and_a_short_count_records_nothing(tmp_path, monkeypatch):
    """Each configuration's units merge into one result before the configurations merge, so the summary's exemplars come in configuration order and then in each configuration's text order, whatever the order the units finish in (here the last symbol runs backwards). A configuration whose units shaped fewer texts than every text of its lengths raises before the summary is written, so no green can be recorded from it."""
    max_length = 2
    units = deep_sweep.sweep_units(TOY_ALPHABET, max_length)
    ranks = {symbol: index for index, symbol in enumerate(TOY_ALPHABET)}
    lost: list[str] = []

    def worker(
        spec,
        font_path,
        config,
        last,
        triggers,
        max_length,
        glyphs,
        guard_verdicts,
        memo_windows,
        slot,
        kern_sides=None,
    ):
        if last is not None:
            time.sleep(0.01 * (len(TOY_ALPHABET) - ranks[last]))
        result = conform.ConformanceConfigResult(config=config)
        tally = conform.DivergenceTally(result, TOY_ALPHABET)
        lengths = range(1, _longest(config, 2) + 1)
        for text in (text for length in lengths for text in conform.sweep_texts(TOY_ALPHABET, length, last)):
            result.sequences += 1
            if config in lost and text == "aa":
                result.sequences -= 1
            tally.append(conform.Divergence(text, config, 0, "want", "got", f"kind-{text[-1]}"))
        return result, 1

    _thread_sweep(tmp_path, monkeypatch, worker, max_length, units)
    summary, _peaks = deep_sweep.run_sweep(_plan(units), max_length, len(units), report_every=60.0)
    expected = [
        f"{config} {':'.join(f'{ord(ch):04X}' for ch in text)} position 0 [kind-{text[-1]}] expected want got got"
        for config in conform.ACCEPTANCE_CONFIGS
        for text in ("a", "b", "c", "aa", "ab", "ac", "ba", "bb", "bc", "ca", "cb", "cc")
    ][: conform.EXEMPLAR_LIMIT]
    assert summary["divergence_exemplars"] == expected
    assert summary["divergences"] == sum(
        sum(3**length for length in range(1, _longest(config, 2) + 1))
        for config in conform.ACCEPTANCE_CONFIGS
    )
    written = json.loads((tmp_path / deep_sweep.SUMMARY_NAME).read_text())
    assert list(written["divergences_by_kind"]) == ["kind-a", "kind-b", "kind-c"]
    (tmp_path / deep_sweep.SUMMARY_NAME).unlink()
    lost.append("ss04")
    with pytest.raises(RuntimeError, match=r"deep sweep\[ss04\]: its units shaped 11 texts, not the 12"):
        deep_sweep.run_sweep(_plan(units), max_length, len(units), report_every=60.0)
    assert not (tmp_path / deep_sweep.SUMMARY_NAME).exists()


def test_a_configuration_with_trigger_letters_must_shape_exactly_the_texts_that_contain_one(
    tmp_path, monkeypatch
):
    """Each unit's worker gets its unit's trigger letters and the plan's window ceiling, and a configuration whose units carry them must shape the texts that contain one, no more, before the summary is written, which then states each configuration's count. A worker that shapes every text where its configuration skips texts raises instead."""
    max_length = 3
    units = deep_sweep.sweep_units(TOY_ALPHABET, max_length, {"ss03": frozenset("a")})
    ignoring: list[str] = []

    def worker(
        spec,
        font_path,
        config,
        last,
        triggers,
        max_length,
        glyphs,
        guard_verdicts,
        memo_windows,
        slot,
        kern_sides=None,
    ):
        assert triggers == units[slot].triggers and memo_windows == 4_321
        letters = frozenset() if config in ignoring else triggers
        longest = _longest(config, max_length)
        result = conform.ConformanceConfigResult(config=config)
        result.sequences = sum(
            1
            for length in range(1, longest + 1)
            for _ in conform.sweep_texts(TOY_ALPHABET, length, last, letters)
        )
        return result, 1

    _thread_sweep(tmp_path, monkeypatch, worker, max_length, units)
    summary, _peaks = deep_sweep.run_sweep(
        _plan(units, memo_windows=4_321), max_length, len(units), report_every=60.0
    )
    every = 3 + 9 + 27
    assert summary["sequences_by_config"] == {
        **{config: every for config in conform.SETTLEMENT_CONFIGS},
        "ss03": every - (2 + 4 + 8),
        "ss10": 3 + 9,
        **{config: 3 + 9 + 27 for config in conform.COSMETIC_CONFIGS},
    }
    (tmp_path / deep_sweep.SUMMARY_NAME).unlink()
    ignoring.append("ss03")
    with pytest.raises(
        RuntimeError,
        match=r"deep sweep\[ss03\]: its units shaped 39 texts, not the 25 of every length it sweeps that contain one of its trigger letters",
    ):
        deep_sweep.run_sweep(_plan(units, memo_windows=4_321), max_length, len(units), report_every=60.0)
    assert not (tmp_path / deep_sweep.SUMMARY_NAME).exists()


def test_a_unit_that_raises_cancels_the_units_still_queued(tmp_path, monkeypatch):
    """At width 1, when the first unit raises, `run_sweep` re-raises its error having started no other unit: the runner starts a unit only once a slot is free, and starts none after a failure."""
    max_length = 2
    units = deep_sweep.sweep_units(TOY_ALPHABET, max_length)
    ran: list[int] = []

    def worker(
        spec,
        font_path,
        config,
        last,
        triggers,
        max_length,
        glyphs,
        guard_verdicts,
        memo_windows,
        slot,
        kern_sides=None,
    ):
        ran.append(slot)
        raise ValueError(f"unit {slot} failed")

    _thread_sweep(tmp_path, monkeypatch, worker, max_length, units)
    with pytest.raises(ValueError, match="unit 0 failed"):
        deep_sweep.run_sweep(_plan(units), max_length, 1, report_every=60.0)
    assert ran == [0]


def _mixed_units() -> tuple[deep_sweep.SweepUnit, ...]:
    """Spawn units (the overlay and a cosmetic configuration) between settlement units, which run on threads."""
    return (
        deep_sweep.SweepUnit("ss10", None, 1),
        deep_sweep.SweepUnit("default", "a", 1),
        deep_sweep.SweepUnit(conform.COSMETIC_CONFIGS[0], None, 1),
        deep_sweep.SweepUnit("default", "b", 1),
        deep_sweep.SweepUnit("default", "c", 1),
        deep_sweep.SweepUnit("ss03", "a", 1),
    )


def test_the_runner_keeps_jobs_units_running_in_their_order_whatever_their_kind(monkeypatch):
    """`_run_units` two at a time over spawn units and units on threads, each unit held until the test releases it: the first two start together and no third until one finishes, and then the next in slot order takes the freed slot whichever kind finished, so the width is shared by both kinds. Once the last spawn unit is done the spawn pool is shut down without waiting, so it keeps no idle worker while the settlement units run. A unit whose peak cannot be read records none, and each configuration records its units' highest peak."""
    monkeypatch.setattr(deep_sweep, "ProcessPoolExecutor", _ThreadPool)
    monkeypatch.setattr(_ThreadPool, "shutdowns", [])
    units = _mixed_units()
    started: queue.Queue[int] = queue.Queue()
    gates = {slot: threading.Event() for slot in range(len(units))}
    threads: dict[int, bool] = {}

    def run(slot: int) -> tuple[conform.ConformanceConfigResult, int | None]:
        started.put(slot)
        assert gates[slot].wait(timeout=30)
        return conform.ConformanceConfigResult(config=units[slot].config, sequences=1), (
            None if slot == 4 else 100 + slot
        )

    def on_thread(slot: int, child: deep_sweep.UnitChild):
        threads[slot] = True
        child.spawned(_process())
        return run(slot)

    def task(slot: int):
        if units[slot].overlay or units[slot].cosmetic:
            return (run, slot)
        return deep_sweep.OnThread(on_thread, (slot,))

    outcome: dict = {}
    runner = threading.Thread(target=lambda: outcome.update(ran=deep_sweep._run_units(units, 2, 60.0, task)))
    runner.start()
    assert {started.get(timeout=10), started.get(timeout=10)} == {0, 1}
    with pytest.raises(queue.Empty):
        started.get(timeout=0.3)
    for freed, taken in ((1, 2), (0, 3), (3, 4)):
        gates[freed].set()
        assert started.get(timeout=10) == taken
    assert _ThreadPool.shutdowns == []
    gates[2].set()
    assert started.get(timeout=10) == 5
    assert _ThreadPool.shutdowns[0] is False
    gates[4].set()
    gates[5].set()
    runner.join(timeout=30)
    collected, peaks = outcome["ran"]
    assert sorted(collected) == list(range(len(units)))
    assert sorted(threads) == [1, 3, 4, 5]
    assert peaks == {"ss10": 100, conform.COSMETIC_CONFIGS[0]: 102, "default": 103, "ss03": 105}


@pytest.mark.parametrize("error", [ValueError("unit 2 failed"), KeyboardInterrupt()])
def test_a_failing_unit_kills_the_running_processes_and_starts_no_more(monkeypatch, error):
    """Three settlement units at once, the first two each in a real process that would sleep for a minute, and two more queued. When the third raises, an error or the KeyboardInterrupt a stop signal raises (`artifact_cycle.stop_signals`), the run re-raises it within seconds, both running processes have been killed and reaped by their units, and the queued units never start. Once the run has killed its processes, a process a unit reports after that is killed as it is reported."""
    monkeypatch.setattr(deep_sweep, "ProcessPoolExecutor", _ThreadPool)
    units = tuple(deep_sweep.SweepUnit("default", symbol, 1) for symbol in "abcde")
    processes: dict[int, subprocess.Popen] = {}
    spawned = {slot: threading.Event() for slot in range(2)}
    began: list[int] = []

    def sleeper(slot: int, child: deep_sweep.UnitChild):
        began.append(slot)
        if slot == 2:
            for event in spawned.values():
                assert event.wait(timeout=30)
            raise error
        process = subprocess.Popen(["sleep", "60"])
        processes[slot] = process
        child.spawned(process)
        spawned[slot].set()
        process.wait()
        return conform.ConformanceConfigResult(config="default", sequences=1), None

    clock = time.monotonic()
    with pytest.raises(type(error)):
        deep_sweep._run_units(units, 3, 60.0, lambda slot: deep_sweep.OnThread(sleeper, (slot,)))
    assert time.monotonic() - clock < 20
    assert sorted(began) == [0, 1, 2]
    assert all(process.returncode == -signal.SIGKILL for process in processes.values())
    assert sorted(processes) == [0, 1]
    children = deep_sweep._Children()
    children.kill()
    late = _Process()
    children.add(0, cast(subprocess.Popen, late))
    assert late.killed


TEA, FEE = "\ue652", "\ue658"


def _toy_rule(input_glyph: str, backtrack, look4, outcome: str) -> table.Rule:
    return table.Rule(
        input_glyph, backtrack, ("qsTea_qsFee",), ("qsTea@ss03",), ("qsFee",), look4, outcome, (), False
    )


def _toy_tables(look4=("qsTea", "space"), outcome="qsFee.sole.ex-y0") -> dict[str, table.DecisionTable]:
    """`default`'s table holds one settle:bk1-la4 rule, whose backtrack class names ·Tea twice (two settled glyphs) and ·Fee once, and whose lookahead names the ·Tea·Fee ligature, an ss03 marker tag, and the space, beside a rule with no backtrack and one with no fourth lookahead slot. The other configurations' tables are empty."""
    targeted = _toy_rule(
        "qsFee", ("qsTea.full.ex-y5", "qsTea.full.ex-y0", "qsFee.sole.ex-y0"), look4, outcome
    )
    rules = (
        targeted,
        _toy_rule("qsFee", None, ("qsTea",), "qsFee.sole.ex-y5"),
        _toy_rule("qsTea", ("qsFee.sole.ex-y0",), None, "qsTea.full.ex-y5"),
    )
    certificates = (
        ("qsTea", "qsFee", "qsTea_qsFee", "qsTea", "qsFee", "space", "qsTea"),
        ("qsFee", "qsTea"),
        ("qsFee", "qsTea", "qsFee"),
    )
    return {
        config: (
            table.DecisionTable(config=config, rules=rules, certificates=certificates)
            if config == "default"
            else table.DecisionTable(config=config)
        )
        for config in conform.SETTLEMENT_CONFIGS
    }


def _toy_spec() -> ResolvedSpec:
    runes = {
        "qsTea": model.Rune("qsTea", codepoint=0xE652),
        "qsFee": model.Rune("qsFee", codepoint=0xE658),
        "qsTea_qsFee": model.Rune("qsTea_qsFee", sequence=("qsTea", "qsFee")),
    }
    return ResolvedSpec(
        runes=runes,
        registry=model.ScriptRegistry(boundary_tokens={"space": model.BoundaryToken(0x20, True)}),
    )


def test_the_targeted_set_holds_each_bk1_la4_rules_certificate_and_its_six_slot_contexts():
    """Only the settle:bk1-la4 rule contributes. Its contexts take ·Tea or ·Fee before the input, ·Fee as the input, the ligature spelled by its sequence, the marker tag by its rune, ·Fee, then ·Tea or the space: four texts, each alone and after each of the three symbols. Its certificate is shaped too, and the other two rules' certificates are not. The units hold every text once, each group whole, each unit's texts in length and product order."""
    spec = _toy_spec()
    texts = deep_sweep.targeted_texts(spec, _toy_tables())
    assert texts.rules == {config: int(config == "default") for config in conform.SETTLEMENT_CONFIGS}
    assert texts.guards == {config: 0 for config in conform.SETTLEMENT_CONFIGS}
    contexts = {left + FEE + TEA + FEE + TEA + FEE + right for left in (TEA, FEE) for right in (TEA, " ")}
    alphabet = conform.spec_alphabet(spec)
    shaped = [text for group in texts.groups["default"] for text in group]
    certificate = TEA + FEE + TEA + FEE + TEA + FEE + " " + TEA
    assert sorted(shaped) == sorted(
        {certificate} | contexts | {symbol + text for text in contexts for symbol in alphabet}
    )
    assert FEE + TEA not in shaped and FEE + TEA + FEE not in shaped
    assert all(not groups for config, groups in texts.groups.items() if config != "default")
    units, slices = deep_sweep.targeted_units(alphabet, texts.groups, unit_texts=5)
    assert [(unit.config, unit.texts) for unit in units] == [("default", 8), ("default", 8), ("default", 1)]
    assert sorted(text for unit_texts in slices for text in unit_texts) == sorted(shaped)
    rank = {symbol: index for index, symbol in enumerate(alphabet)}
    for unit_texts in slices:
        keys = [(len(text), [rank[ch] for ch in text]) for text in unit_texts]
        assert keys == sorted(keys)


def _write_heads(root, tables: dict[str, table.DecisionTable]) -> None:
    out_dir = root / "engine" / "out" / "build"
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
        out_dir.mkdir(parents=True, exist_ok=True)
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


TARGETED_CEILINGS: list[int] = []


def _stub_targeted(monkeypatch, summary):
    """Stub the targeted mode's plan, which records the ceiling it is planned at in TARGETED_CEILINGS and carries it, and its run, which returns `summary`."""
    plan = deep_sweep.TargetedPlan(
        spec=_toy_spec(),
        glyphs={},
        texts=deep_sweep.TargetedTexts(
            groups={config: () for config in conform.SETTLEMENT_CONFIGS},
            rules={config: 0 for config in conform.SETTLEMENT_CONFIGS},
            guards={config: 0 for config in conform.SETTLEMENT_CONFIGS},
        ),
        units=(),
        slices=(),
        memo_windows=deep_sweep.DEEP_SWEEP_MEMO_WINDOWS,
    )
    monkeypatch.setattr(
        deep_sweep,
        "plan_targeted",
        lambda memo_windows: TARGETED_CEILINGS.append(memo_windows)
        or dataclasses.replace(plan, memo_windows=memo_windows),
    )
    monkeypatch.setattr(deep_sweep, "run_targeted", lambda plan, jobs, report_every: (summary, {}))


def test_a_rune_edit_makes_the_targeted_mode_due_only_when_it_changes_a_bk1_la4_rule(
    bench, monkeypatch, capsys
):
    """The targeted mode keeps its own green record and refreshes no other. Under it, a build whose only change is a rule outside the settle:bk1-la4 class leaves the mode current, while a changed bk1-la4 rule or certificate makes it due and names its configuration. A red run clears the record it contradicts. `--targeted` takes no `--max-length`."""
    _write_heads(bench, _toy_tables())
    _stub_targeted(monkeypatch, {"pass": True, "divergences": 0, "sequences_by_config": {}})
    TARGETED_CEILINGS.clear()
    assert deep_sweep.main(["--targeted", "--status"]) == 1
    assert "never-run" in capsys.readouterr().out
    assert deep_sweep.main(["--targeted"]) == 0
    assert "targeted green — recorded in targeted-sweep-green.json" in capsys.readouterr().out
    assert [outcome for outcome, _ in CHECKS] == ["green"]
    assert ac.read_green_record(bench / "deep-sweep-green.json") is None
    assert ac.read_green_record(bench / "conform-green.json") is None
    assert deep_sweep.main(["--targeted", "--status"]) == 0
    tables = _toy_tables()
    first, _second, third = tables["default"].rules
    tables["default"].rules = (first, _toy_rule("qsFee", None, ("qsFee",), "qsFee.sole.ex-y5"), third)
    _write_heads(bench, tables)
    assert deep_sweep.main(["--targeted", "--status"]) == 0
    _write_heads(bench, _toy_tables(look4=("qsTea",)))
    assert deep_sweep.main(["--targeted", "--status"]) == 1
    assert "settle:bk1-la4[default] (changed)" in capsys.readouterr().out
    _write_heads(bench, _toy_tables())
    _stub_targeted(monkeypatch, {"pass": False, "divergences": 1, "sequences_by_config": {}})
    assert deep_sweep.main(["--targeted"]) == 1
    assert ac.read_green_record(bench / "targeted-sweep-green.json") is None
    with pytest.raises(SystemExit, match="drop --max-length"):
        deep_sweep.main(["--targeted", "--max-length", "6"])


def test_a_targeted_unit_is_priced_as_a_settlement_unit_at_the_stated_ceiling(bench, monkeypatch, capsys):
    """A targeted unit runs in the sweep binary as a settlement unit does, so its plan carries the settlement units' ceiling, DEEP_SWEEP_MEMO_WINDOWS, or the one `AMS_DEEP_SWEEP_MEMO_WINDOWS` states, and each unit is priced at it by `settlement_unit_bytes`, which the plan line and the check line's estimate for every settlement configuration both show."""
    _write_heads(bench, _toy_tables())
    _stub_targeted(monkeypatch, {"pass": True, "divergences": 0, "sequences_by_config": {}})
    TARGETED_CEILINGS.clear()
    assert deep_sweep.main(["--targeted"]) == 0
    monkeypatch.setenv(deep_sweep.MEMO_WINDOWS_ENV, "400")
    assert deep_sweep.main(["--targeted"]) == 0
    assert TARGETED_CEILINGS == [deep_sweep.DEEP_SWEEP_MEMO_WINDOWS, 400]
    out = capsys.readouterr().out
    for ceiling in TARGETED_CEILINGS:
        price = deep_sweep.settlement_unit_bytes(ceiling)
        assert (
            f"releases its memos before they pass {ceiling} windows, so it is priced at {peak_rss.format_gb(price)} GB,"
            in out
        )
    assert [kw["worker_estimate_bytes"] for _, kw in CHECKS] == [
        {config: deep_sweep.settlement_unit_bytes(ceiling) for config in conform.SETTLEMENT_CONFIGS}
        for ceiling in TARGETED_CEILINGS
    ]


def test_the_targeted_units_run_on_threads_and_must_shape_every_planned_text(tmp_path, monkeypatch):
    """`run_targeted` runs each unit on a thread (`_targeted_unit`), handing it the spec, the facts file it wrote for the font, the font, the unit's configuration, the unit's own texts and the plan's ceiling, and merges each configuration's units, writing its own summary and counting every configuration's texts there. A configuration whose units shaped fewer texts than were planned for it raises before the summary is written."""
    spec = _toy_spec()
    texts = deep_sweep.targeted_texts(spec, _toy_tables())
    units, slices = deep_sweep.targeted_units(conform.spec_alphabet(spec), texts.groups, unit_texts=5)
    plan = deep_sweep.TargetedPlan(spec, {}, texts, units, slices, 4_321)
    handed: list = []
    short: list[str] = []

    def targeted(spec_, facts, font_path, config, unit_texts, memo_windows, child):
        assert spec_ is spec and memo_windows == 4_321
        assert facts.name == "facts.json" and font_path == tmp_path / "Senior-Regular.otf"
        child.spawned(_process())
        handed.append((config, unit_texts))
        shaped = len(unit_texts) - (config in short and unit_texts == slices[0])
        return conform.ConformanceConfigResult(config=config, sequences=shaped, shaping_runs=shaped), 1

    def no_spawn(*_args, **_kwargs):
        raise AssertionError("the targeted mode starts no spawn process")

    _thread_sweep(tmp_path, monkeypatch, no_spawn, 8, units)
    monkeypatch.setattr(deep_sweep, "ProcessPoolExecutor", no_spawn)
    monkeypatch.setattr(deep_sweep, "_targeted_unit", targeted)
    summary, peaks = deep_sweep.run_targeted(plan, 2, report_every=60.0)
    assert sorted(handed) == sorted(zip((unit.config for unit in units), slices))
    assert summary["pass"] and summary["sequences"] == 17
    assert summary["sequences_by_config"] == {
        config: 17 * (config == "default") for config in conform.SETTLEMENT_CONFIGS
    }
    assert peaks == {"default": 1}
    assert json.loads((tmp_path / deep_sweep.TARGETED_SUMMARY_NAME).read_text())["sequences"] == 17
    (tmp_path / deep_sweep.TARGETED_SUMMARY_NAME).unlink()
    short.append("default")
    with pytest.raises(
        RuntimeError, match=r"deep sweep\[default\]: its targeted units shaped 16 texts, not the 17"
    ):
        deep_sweep.run_targeted(plan, 2, report_every=60.0)
    assert not (tmp_path / deep_sweep.TARGETED_SUMMARY_NAME).exists()
