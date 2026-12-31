"""Tests for the on-demand deep sweep's decisions, with the sweep driver stubbed out: which inputs it refuses, what it records on a pass, what it clears on a failure, the per-edit sweep's green record it writes, the width it runs at, the plan-time check that lets a configuration shape only the texts that name a rune it renames and the trigger letters it hands the driver, the progress report's interval, the targeted mode's window ceiling and green record, and the boundary with the driver: the request it writes, the summary and peaks it reads, `pass` read from the summary, and a failed or stopped run. The units, their texts and counts, the merges, the report's lines and estimate, and the targeted texts are the driver's, which its tests hold (`engine/sweep-blood/sweep_request_tests.blood`, `sweep_run_tests.blood`, `sweep_report_tests.blood` and `sweep_targeted_tests.blood`); the boundary's process handling, a stop forwarded to the driver among it, is engine/test_sweep_boundary.py's."""

import contextlib
import dataclasses
import gzip
import json
from pathlib import Path
from typing import cast

import pytest

from engine.fixtures import table_readings
from engine.pipeline import conform, fingerprint, fixtures, model, row_delta, spec_load, table
from engine.pipeline.model import ResolvedSpec
from engine.test_sweep_boundary import build_mini_spec, driver_answer
from engine.tools import (
    ams_program,
    cycle_paths,
    cycle_stop,
    deep_sweep,
    green_record,
    skip_keys,
    sweep_run_exec,
    write_meter,
)

# The deep replay's refresh as it stands, which the bench stubs and a test that reads the refreshed record restores.
REFRESH_DEEP_REPLAY = deep_sweep.refresh_deep_replay

# What the sweep reads of the build as it stands, which the bench stubs and a test of the build moving restores.
REAL_SWEPT_BUILD = deep_sweep.swept_build

CHECKS: list = []


@pytest.fixture
def bench(tmp_path, monkeypatch):
    """A stub repo root with a behavior-class sidecar and the sweep's own Python, a table stamp that counts as current, a table head and a font that read the same before and after a sweep, the deep replay's structure stamp stubbed, since the stub root holds no spec to read it from, `AMS_DEEP_SWEEP_JOBS`, `AMS_DEEP_SWEEP_REPORT_SECONDS` and `AMS_DEEP_SWEEP_MEMO_WINDOWS` unset whatever the developer's shell sets, and every green record and journal line redirected so nothing touches engine/out. The journal lines land in `CHECKS`."""
    build_out = tmp_path / "engine" / "out" / "build"
    build_out.mkdir(parents=True)
    (build_out / "behavior_classes.json").write_text(
        json.dumps({"format": skip_keys.BEHAVIOR_CLASSES_FORMAT, "classes": ["namer-dot", "settle:bk0-la2"]})
    )
    for rel in skip_keys.SWEEP_CODE_FILES:
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"# {rel}\n")
    monkeypatch.setattr(deep_sweep, "ROOT", tmp_path)
    monkeypatch.setattr(ams_program, "ensure_current", lambda: None)
    monkeypatch.setattr(cycle_paths, "DEEP_SWEEP_GREEN", tmp_path / "deep-sweep-green.json")
    monkeypatch.setattr(cycle_paths, "CONFORM_GREEN", tmp_path / "conform-green.json")
    monkeypatch.setattr(deep_sweep, "tables_stamped", lambda: True)
    monkeypatch.setattr(deep_sweep, "swept_build", lambda: ("head-1", "font-1"))
    monkeypatch.setattr(cycle_paths, "DEEP_REPLAY_GREEN", tmp_path / "deep-replay-green.json")
    monkeypatch.setattr(cycle_paths, "TARGETED_SWEEP_GREEN", tmp_path / "targeted-sweep-green.json")
    monkeypatch.setattr(
        deep_sweep,
        "refresh_deep_replay",
        lambda max_length, combined_max_length, runes, structure: skip_keys.ReplayDepths(max_length),
    )
    monkeypatch.setattr(deep_sweep, "deep_replay_structure_stamp", lambda root=None, spec=None: "structure-1")
    monkeypatch.delenv(deep_sweep.JOBS_ENV, raising=False)
    monkeypatch.delenv(deep_sweep.REPORT_ENV, raising=False)
    monkeypatch.delenv(deep_sweep.MEMO_WINDOWS_ENV, raising=False)
    CHECKS.clear()
    monkeypatch.setattr(deep_sweep, "record_check", lambda result, **kw: CHECKS.append((result.outcome, kw)))
    return tmp_path


PEAKS = {config: 1_000 + index for index, config in enumerate(conform.ACCEPTANCE_CONFIGS)}

# The units the stubbed driver plans: the overlay, the two cosmetic configurations and one unit a settlement configuration and symbol of a three-symbol alphabet.
UNITS = 3 + 6 * 3


def _plan(
    units: int = UNITS, unconfined=None, memo_windows: int = deep_sweep.DEEP_SWEEP_MEMO_WINDOWS
) -> deep_sweep.SweepPlan:
    return deep_sweep.SweepPlan(
        spec=cast(ResolvedSpec, None), units=units, memo_windows=memo_windows, unconfined=unconfined or {}
    )


@contextlib.contextmanager
def _inputs(prefix):
    yield deep_sweep.SweepInputs(build_mini_spec(), Path("facts.json"), Path("Senior-Regular.otf"))


def _stub_plan(monkeypatch, unconfined=None):
    """Stub what the sweep reads before it plans (the spec and the facts, `sweep_inputs`) and the driver's plan, which cuts `UNITS` units."""
    monkeypatch.setattr(deep_sweep, "sweep_inputs", _inputs)
    monkeypatch.setattr(
        deep_sweep,
        "plan_sweep",
        lambda inputs, max_length, memo_windows: _plan(UNITS, unconfined, memo_windows),
    )


def _answer(summary: dict, peaks=None, texts=None, targeted=None) -> sweep_run_exec.Answer:
    """A driver's answer around `summary`, with each acceptance configuration's peak (`PEAKS`) unless `peaks` gives others."""
    return sweep_run_exec.Answer(
        summary={"sequences": 0, "shaping_runs": 0, "notes": [], **summary},
        sequences_by_config=dict(texts or {}),
        results=[],
        peaks=dict(PEAKS if peaks is None else peaks),
        driver_peak={"footprint": 1, "resident": 2},
        units=UNITS,
        width=1,
        targeted=targeted,
    )


def _stub_sweep(monkeypatch, summary, swept=None):
    _stub_plan(monkeypatch)

    def fake(inputs, plan, max_length, jobs, report_every):
        if swept is not None:
            swept.append((max_length, jobs, report_every))
        return _answer(summary)

    monkeypatch.setattr(deep_sweep, "run_sweep", fake)


def test_a_root_without_a_behavior_class_sidecar_is_refused(bench, monkeypatch):
    (bench / "engine" / "out" / "build" / "behavior_classes.json").unlink()
    _stub_sweep(monkeypatch, {"pass": True, "divergences": 0})
    with pytest.raises(SystemExit, match="behavior-class sidecar"):
        deep_sweep.main([])


@pytest.mark.parametrize("answers", [(False,), (True, False)])
def test_a_stale_tables_stamp_is_refused(bench, monkeypatch, answers):
    """The sweep requires tables stamped from the sources on disk, not a green record. A failed interactive run deletes the green record without changing the artifacts. It checks the stamp before it loads the spec for the deep replay's structure stamp, so a tree whose runes do not load gets this refusal, and again after it reads that stamp and the imported windows, so it records them only when the checks on both sides of that read pass."""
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
        deep_sweep.main(["--max-length", str(skip_keys.CONFORM_MAX_LENGTH_DEFAULT - 1)])
    assert swept == []


def test_a_green_run_records_its_max_length_and_hands_the_per_edit_sweep_its_green(bench, monkeypatch):
    swept: list = []
    _stub_sweep(monkeypatch, {"pass": True, "divergences": 0}, swept)
    assert deep_sweep.main(["--max-length", "6", "--jobs", "3"]) == 0
    assert swept == [(6, 3, deep_sweep.REPORT_SECONDS_DEFAULT)]
    record = green_record.read_green_record(bench / "deep-sweep-green.json")
    assert record is not None
    assert record["max_length"] == 6
    assert record["fingerprint"] == skip_keys.deep_sweep_skip_fingerprint(bench)
    assert "class:namer-dot" in record["files"]
    per_edit = green_record.read_green_record(bench / "conform-green.json")
    assert per_edit is not None
    assert per_edit["fingerprint"] == skip_keys.conform_skip_fingerprint(
        bench, skip_keys.CONFORM_MAX_LENGTH_DEFAULT
    )


def test_a_red_run_records_nothing_and_clears_a_contradicted_green(bench, monkeypatch):
    fingerprint = skip_keys.deep_sweep_skip_fingerprint(bench)
    assert fingerprint is not None
    skip_keys.record_deep_sweep_green(fingerprint, 5, path=bench / "deep-sweep-green.json")
    _stub_sweep(monkeypatch, {"pass": False, "divergences": 2})
    assert deep_sweep.main([]) == 1
    assert green_record.read_green_record(bench / "deep-sweep-green.json") is None
    assert green_record.read_green_record(bench / "conform-green.json") is None


def test_a_build_finishing_mid_sweep_records_nothing(bench, monkeypatch, capsys):
    _stub_sweep(monkeypatch, {"pass": True, "divergences": 0})
    real = skip_keys.deep_sweep_skip_fingerprint
    calls = [0]

    def moving(root=bench):
        calls[0] += 1
        return f"{real(root)}-{calls[0]}"

    monkeypatch.setattr(deep_sweep, "deep_sweep_skip_fingerprint", moving)
    assert deep_sweep.main([]) == 0
    assert green_record.read_green_record(bench / "deep-sweep-green.json") is None
    assert "inputs changed while it ran" in capsys.readouterr().out


def _stub_runes_and_sweep(monkeypatch, edit_mid_sweep, replay_kept=None, unconfined=None):
    current = {"qsPea": "p1"}
    monkeypatch.setattr("engine.pipeline.fingerprint.rune_digests", lambda root: dict(current))
    replay = {"structure": "structure-1"}
    monkeypatch.setattr(
        deep_sweep, "deep_replay_structure_stamp", lambda root=None, spec=None: replay["structure"]
    )

    checks: list = []

    def stamped():
        checks.append(None)
        if len(checks) == 2:
            replay.update(structure="structure-2")
        return True

    monkeypatch.setattr(deep_sweep, "tables_stamped", stamped)

    def fake(inputs, plan, max_length, jobs, report_every):
        if edit_mid_sweep:
            current["qsPea"] = "p2"
        return _answer({"pass": True, "divergences": 0})

    _stub_plan(monkeypatch, unconfined=unconfined)
    monkeypatch.setattr(deep_sweep, "run_sweep", fake)
    refreshed: list = []

    def refresh(max_length, combined_max_length, runes, structure):
        refreshed.append((max_length, runes, structure))
        return skip_keys.ReplayDepths(replay_kept or max_length)

    monkeypatch.setattr(deep_sweep, "refresh_deep_replay", refresh)
    return refreshed


def test_a_green_sweep_at_the_replay_max_length_refreshes_the_deep_replay_with_what_it_read_before_the_second_tables_check(
    bench, monkeypatch, capsys
):
    """The refresh records the rune digests and the deep replay's structure stamp read before `main`'s second check that the table was built from the sources on disk, even when the stamp moves during that check, so the stamp it records is the one read between two passing checks."""
    refreshed = _stub_runes_and_sweep(monkeypatch, edit_mid_sweep=False)
    assert deep_sweep.main(["--max-length", str(skip_keys.DEEP_REPLAY_MAX_LENGTH_DEFAULT)]) == 0
    assert refreshed == [(skip_keys.DEEP_REPLAY_MAX_LENGTH_DEFAULT, {"qsPea": "p1"}, "structure-1")]
    assert "deep replay: green too" in capsys.readouterr().out


HEAD = {
    "inputs": "sources-1",
    "table_digest": "table-1",
    "head_file": {"name": "h", "size": 1, "sha256": "s"},
}


def _swept_build(monkeypatch, bench, *heads):
    """Read the build the sweep swept through the real `deep_sweep.swept_build`, over a font under the bench's engine/out/build, with `table.read_head_line` answering each of `heads` in turn: a head with those stamps, or an exception it raises. Returns the font's path."""
    build_out = bench / "engine" / "out" / "build"
    font = build_out / sweep_run_exec.FONT_NAME
    font.write_bytes(b"font-1")
    queue = iter(heads)

    def read(out_dir):
        assert out_dir == build_out
        answer = next(queue)
        if isinstance(answer, BaseException):
            raise answer
        base = row_delta.Part(row_delta.base_name(table.WINDOWS_OUTPUT, 0), 0, "", 0, 0)
        return row_delta.Head(table.WINDOWS_OUTPUT, 0, 0, answer, base, (), row_delta.MERGE_KEY), b""

    monkeypatch.setattr(deep_sweep.run_build, "OUT_DIR", build_out)
    monkeypatch.setattr(deep_sweep, "swept_build", REAL_SWEPT_BUILD)
    monkeypatch.setattr(deep_sweep.table, "read_head_line", read)
    return font


def test_a_rune_edited_mid_sweep_under_a_held_build_refreshes_the_deep_replay_at_the_digests_read_first(
    bench, monkeypatch, capsys
):
    """The spec, the tables and the font the sweep read are the ones the rune digests read before it started describe, and a rune edit that no build follows changes none of them, so the refresh records those digests, and the deep replay's status then names the edited rune as moved since. A rune edit that adds no behavior class leaves the sweep's own key alone too."""
    _swept_build(monkeypatch, bench, HEAD, dict(HEAD))
    _stub_runes_and_sweep(monkeypatch, edit_mid_sweep=True)
    monkeypatch.setattr(deep_sweep, "refresh_deep_replay", REFRESH_DEEP_REPLAY)
    monkeypatch.setattr(cycle_paths, "DEEP_REPLAY_GREEN", bench / "engine" / "out" / "deep-replay-green.json")
    monkeypatch.setattr(skip_keys, "deep_replay_structure_stamp", lambda root=None, spec=None: "structure-1")
    assert deep_sweep.main(["--max-length", str(skip_keys.DEEP_REPLAY_MAX_LENGTH_DEFAULT)]) == 0
    assert "deep replay: green too" in capsys.readouterr().out
    record = green_record.read_green_record(bench / "engine" / "out" / "deep-replay-green.json")
    assert record is not None and record["files"] == {"qsPea": "p1"}
    status, note = skip_keys.deep_replay_status(bench)
    assert status == "due" and note.startswith("qsPea moved since the last walk")
    assert green_record.read_green_record(bench / "deep-sweep-green.json") is not None


@pytest.mark.parametrize(
    ("after", "font"),
    [
        ({**HEAD, "inputs": "sources-2"}, None),
        ({**HEAD, "table_digest": "table-2"}, None),
        ({**HEAD, "head_file": {**HEAD["head_file"], "sha256": "t"}}, None),
        (ValueError("the head file is not the one the head records"), None),
        (FileNotFoundError("no windows head"), None),
        (HEAD, b"font-2"),
        (HEAD, False),
    ],
)
def test_a_build_rewritten_or_unread_during_the_sweep_leaves_the_deep_replay_unrecorded(
    bench, monkeypatch, capsys, after, font
):
    """A build that commits other tables while the sweep runs can leave the facts written over tables other than the ones the digests describe, and one that writes another font over the tables it reuses hands the sweep's later units that font to shape, so a head whose stamps moved, a font whose bytes moved, or a head or a font that does not read once the sweep ends, as a build caught partway leaves them, refreshes nothing, though the sweep's own green is recorded."""
    path = _swept_build(monkeypatch, bench, HEAD, after)
    refreshed = _stub_runes_and_sweep(monkeypatch, edit_mid_sweep=False)
    sweep = deep_sweep.run_sweep

    def rebuilding(*args, **kwargs):
        if font is False:
            path.unlink()
        elif font is not None:
            path.write_bytes(font)
        return sweep(*args, **kwargs)

    monkeypatch.setattr(deep_sweep, "run_sweep", rebuilding)
    assert deep_sweep.main(["--max-length", str(skip_keys.DEEP_REPLAY_MAX_LENGTH_DEFAULT)]) == 0
    assert refreshed == []
    assert "changed or did not read while the sweep ran" in capsys.readouterr().out
    assert green_record.read_green_record(bench / "deep-sweep-green.json") is not None


@pytest.mark.parametrize("after", [HEAD, OSError("no windows head")], ids=["read-after", "unread-after"])
def test_a_head_that_does_not_read_before_the_sweep_leaves_the_deep_replay_unrecorded(
    bench, monkeypatch, capsys, after
):
    """A head that does not read before the sweep refreshes nothing, whether or not it reads once the sweep ends, so two head reads that both fail do not match each other."""
    _swept_build(monkeypatch, bench, OSError("no windows head"), after)
    refreshed = _stub_runes_and_sweep(monkeypatch, edit_mid_sweep=False)
    assert deep_sweep.main(["--max-length", str(skip_keys.DEEP_REPLAY_MAX_LENGTH_DEFAULT)]) == 0
    assert refreshed == []
    assert "changed or did not read while the sweep ran" in capsys.readouterr().out


def test_a_shallower_green_names_the_deeper_length_each_record_keeps(bench, monkeypatch, capsys):
    """A green run shallower than the recorded green under the same key, whose deep replay refresh also finds that record deeper over the same runes, names the maximum length each record keeps instead of claiming its own was recorded."""
    fingerprint = skip_keys.deep_sweep_skip_fingerprint(bench)
    assert fingerprint is not None
    skip_keys.record_deep_sweep_green(
        fingerprint, 6, files=skip_keys.deep_sweep_skip_files(bench), path=bench / "deep-sweep-green.json"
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
    assert deep_sweep.main(["--max-length", str(skip_keys.DEEP_REPLAY_MAX_LENGTH_DEFAULT)]) == 0
    assert refreshed == []
    assert green_record.read_green_record(bench / "deep-sweep-green.json") is not None
    assert green_record.read_green_record(bench / "conform-green.json") is None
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
    """The plan-time check passes when every record gated on a feature belongs to a rune that feature renames or is confined to one by its right slot: ·Fee's ss03 extend toward ·Tea, ·Tea being the rune ss03 renames. ss03 and ss03+ss05 then hand the driver ·Tea's letter as their trigger, so their units shape only the texts that name ·Tea, while `default`, ss04 and ss05, which rename nothing here, hand it none and shape every text. Pointed at ·Fee instead, the record can fire in a window without ·Tea, so both configurations fail the check, the plan line names the record, and neither hands the driver a trigger. The plan's unit count is the driver's (`sweep_run_exec.plan`), which cuts the units and counts their texts (`sweep_units` in engine/sweep-blood/sweep_request.blood)."""
    asked: list[dict] = []
    monkeypatch.setattr(
        deep_sweep.sweep_run_exec, "request_document", lambda spec, facts, font, summary, **fields: fields
    )
    for right, failed in ((("qsTea",), {}), (("qsFee",), {"ss03", "ss03+ss05"})):
        spec = _gated_spec(right)
        monkeypatch.setattr(
            deep_sweep.sweep_run_exec,
            "plan",
            lambda request, spec=spec: asked.append(request) or _planned(spec, request),
        )
        inputs = deep_sweep.SweepInputs(spec, Path("facts.json"), Path("Senior-Regular.otf"))
        plan = deep_sweep.plan_sweep(inputs, 3, deep_sweep.DEEP_SWEEP_MEMO_WINDOWS)
        assert plan.units == 10 and set(plan.unconfined) == set(failed)
        assert plan.trigger_runes == ({} if failed else {"ss03": {"qsTea"}, "ss03+ss05": {"qsTea"}})
        texts = asked[-1]["texts"]
        assert (texts["kind"], texts["max_length"]) == ("exhaustive", 3)
        assert texts["triggers"] == ({} if failed else {"ss03": [[0xE652]], "ss03+ss05": [[0xE652]]})
        assert asked[-1]["memo_windows"] == deep_sweep.DEEP_SWEEP_MEMO_WINDOWS
        clause = deep_sweep.triggers_clause(plan)
        if failed:
            assert (
                "ss03 shapes every text because glyph_data/runes/qsFee.yaml:policy.extend[0] is not confined"
                in clause
            )
        else:
            assert "ss03 and ss03+ss05 only the texts that name qsTea" in clause


def test_the_deep_sweep_takes_each_combination_as_one_settlement_priced_unit_no_deeper_than_its_own_length(
    bench, monkeypatch, capsys
):
    """The deep sweep hands the driver each combination's trigger groups beside the settlement configurations' trigger letters, holds the plan to every configuration it covers, and at maximum length 6 counts a combination's texts to `conform.COMBINED_MAX_LENGTH`. The plan line names the texts each combination shapes, and the run's check line holds each combination's unit to a settlement unit's price and ss06 beside every settlement set to a whole unit's. The run's refresh of the deep replay's record holds the settlement configurations' walks at 6 and every other walk at `conform.COMBINED_MAX_LENGTH`."""
    spec = build_mini_spec()
    asked: list[dict] = []
    monkeypatch.setattr(
        deep_sweep.sweep_run_exec, "request_document", lambda spec, facts, font, summary, **fields: fields
    )
    monkeypatch.setattr(
        deep_sweep.sweep_run_exec, "plan", lambda request: asked.append(request) or _planned(spec, request)
    )
    inputs = deep_sweep.SweepInputs(spec, Path("facts.json"), Path("Senior-Regular.otf"))
    plan = deep_sweep.plan_sweep(inputs, 6, deep_sweep.DEEP_SWEEP_MEMO_WINDOWS)
    assert plan.configs == tuple(plan.texts) == conform.swept_configs(spec)
    assert asked[-1]["texts"]["triggers"]["ss03+ss04"] == [[0xE652], [0xE670]]
    assert asked[-1]["texts"]["triggers"]["ss03"] == [[0xE652]]
    six = sweep_run_exec.expected_texts(spec, 6, plan.letters)
    assert {config: plan.texts[config] for config in conform.ACCEPTANCE_CONFIGS} == {
        config: six[config] for config in conform.ACCEPTANCE_CONFIGS
    }
    five = sweep_run_exec.expected_texts(spec, 5, plan.letters)
    assert all(plan.texts[config] == five[config] for config in conform.combined_configs(spec))
    clause = deep_sweep.triggers_clause(plan)
    assert "ss03+ss04 only the texts that name qsTea and qsIt" in clause

    monkeypatch.setattr(deep_sweep, "sweep_inputs", _inputs)
    monkeypatch.setattr(deep_sweep, "plan_sweep", lambda inputs, max_length, memo_windows: plan)
    peaks = dict.fromkeys(plan.configs, 5)
    monkeypatch.setattr(
        deep_sweep,
        "run_sweep",
        lambda *args, **fields: _answer({"pass": True, "divergences": 0}, peaks, plan.texts),
    )
    monkeypatch.setattr(deep_sweep, "refresh_deep_replay", REFRESH_DEEP_REPLAY)
    assert deep_sweep.main(["--max-length", "6"]) == 0
    out = capsys.readouterr().out
    assert "deep sweep[ss03+ss04]: " in out
    assert "every text up to length 6 was settled here under the settlement configurations" in out
    assert f"and under the other combinations up to length {conform.COMBINED_MAX_LENGTH};" in out
    assert "deep replay: green too" in out
    record = green_record.read_green_record(bench / "deep-replay-green.json")
    assert record is not None and record["max_length"] == conform.COMBINED_MAX_LENGTH
    assert record["walk_max_lengths"] == dict.fromkeys(sorted(conform.SETTLEMENT_CONFIGS), 6)


def _planned(spec: ResolvedSpec, request: dict, units: int = 10) -> dict:
    """The driver's plan for an exhaustive `request` over `spec`: `units` units and each configuration's texts as `sweep_run_exec.expected_texts` counts them for the request's maximum length and trigger groups."""
    texts = request["texts"]
    letters = {
        config: tuple(frozenset(map(chr, points)) for points in groups)
        for config, groups in texts["triggers"].items()
    }
    return {
        "units": [{}] * units,
        "config_texts": sweep_run_exec.expected_texts(spec, texts["max_length"], letters),
        "targeted": None,
    }


def test_a_stated_width_replaces_the_core_count(bench, monkeypatch, capsys):
    """`AMS_DEEP_SWEEP_JOBS` states the width and `--jobs` overrides it; either is narrowed to the unit count and checked against nothing else. A value that is not a bare count raises an error naming the variable before anything is swept. With neither, the width is the usable cores."""
    swept: list = []
    _stub_sweep(monkeypatch, {"pass": True, "divergences": 0}, swept)
    monkeypatch.setenv(deep_sweep.JOBS_ENV, "2")
    assert deep_sweep.main([]) == 0
    assert f"at 2 jobs stated by {deep_sweep.JOBS_ENV}" in capsys.readouterr().out
    assert deep_sweep.main(["--jobs", "3"]) == 0
    assert "at 3 jobs stated by --jobs" in capsys.readouterr().out
    assert deep_sweep.main(["--jobs", "9"]) == 0
    assert deep_sweep.main(["--jobs", "99"]) == 0
    units = UNITS
    assert [jobs for _, jobs, _ in swept] == [2, 3, 9, units]
    monkeypatch.setenv(deep_sweep.JOBS_ENV, "2GB")
    with pytest.raises(RuntimeError, match=deep_sweep.JOBS_ENV):
        deep_sweep.main([])
    assert len(swept) == 4
    monkeypatch.delenv(deep_sweep.JOBS_ENV)
    for cores, width in ((5, 5), (99, units)):
        monkeypatch.setattr(deep_sweep, "usable_cores", lambda cores=cores: cores)
        assert deep_sweep.main([]) == 0
        assert swept[-1][1] == width


def test_a_stated_window_ceiling_reaches_the_plan(bench, monkeypatch, capsys):
    """Without `AMS_DEEP_SWEEP_MEMO_WINDOWS` the plan carries DEEP_SWEEP_MEMO_WINDOWS. A stated ceiling replaces it in the plan, and the plan line shows it. A value that is not a bare count of at least one raises an error naming the variable before anything is swept."""
    swept: list = []
    _stub_sweep(monkeypatch, {"pass": True, "divergences": 0}, swept)
    planned: list[int] = []
    stub = deep_sweep.plan_sweep
    monkeypatch.setattr(
        deep_sweep,
        "plan_sweep",
        lambda inputs, max_length, memo_windows: planned.append(memo_windows)
        or stub(inputs, max_length, memo_windows),
    )
    assert deep_sweep.main([]) == 0
    monkeypatch.setenv(deep_sweep.MEMO_WINDOWS_ENV, "400")
    assert deep_sweep.main([]) == 0
    assert planned == [deep_sweep.DEEP_SWEEP_MEMO_WINDOWS, 400]
    assert "releases its memos before they pass 400 windows" in capsys.readouterr().out
    for stated in ("0", "5e6", "4GB"):
        monkeypatch.setenv(deep_sweep.MEMO_WINDOWS_ENV, stated)
        with pytest.raises(RuntimeError, match=deep_sweep.MEMO_WINDOWS_ENV):
            deep_sweep.main([])
    assert len(swept) == 2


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


def _toy_rule(input_glyph: str, backtrack, look4, outcome: str) -> table.Rule:
    return table.Rule(
        input_glyph, backtrack, ("qsTea_qsFee",), ("qsTea@ss03",), ("qsFee",), look4, outcome, (), False
    )


def toy_table(look4=("qsTea", "space"), outcome="qsFee.sole.ex-y0") -> table.DecisionTable:
    """The table holds one settle:bk1-la4 rule, whose backtrack class names ·Tea twice (two settled glyphs) and ·Fee once, and whose lookahead names the ·Tea·Fee ligature, an ss03 marker tag, and the space, beside a rule with no backtrack and one with no fourth lookahead slot."""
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
    return table.DecisionTable(config=table.TABLE, rules=rules, certificates=certificates)


def toy_spec() -> ResolvedSpec:
    """An alphabet of the space, ·Tea, ·Fee and the ·Tea·Fee ligature, which `toy_table` settles."""
    runes = {
        "qsTea": model.Rune("qsTea", codepoint=0xE652),
        "qsFee": model.Rune("qsFee", codepoint=0xE658),
        "qsTea_qsFee": model.Rune("qsTea_qsFee", sequence=("qsTea", "qsFee")),
    }
    return ResolvedSpec(
        runes=runes,
        registry=model.ScriptRegistry(boundary_tokens={"space": model.BoundaryToken(0x20, True)}),
    )


def _write_head(root, decision: table.DecisionTable) -> None:
    """Write `decision`'s head under `root`'s build directory as a build commits it: its head file, holding its rules and certificates and no cell, and the windows head over a base with no row."""
    out_dir = root / "engine" / "out" / "build"
    head = {
        "inputs": "stamp",
        "config": decision.config,
        "rules": [table_readings.rule_row(rule) for rule in decision.rules],
        "identity_guard_rules": 0,
        "cited_provenance": [],
        "deep_classes": [],
        "certificates": [list(tokens) for tokens in decision.certificates],
        "cells": [],
        "combinations": {
            "sets": list(decision.combinations.sets),
            "beside": {},
            "rules": [1] * len(decision.rules),
        },
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    head_file = table.windows_head_file(out_dir)
    with gzip.open(head_file, "wt") as handle:
        handle.write(f"# {table.WINDOWS_FORMAT}\t{json.dumps(head)}\n")
    output = table.WINDOWS_OUTPUT
    stamps = {
        table.INPUTS_STAMP: "stamp",
        table.HEAD_FILE_STAMP: {
            "name": head_file.name,
            "size": head_file.stat().st_size,
            "sha256": fingerprint.file_sha256(head_file),
        },
    }
    base = row_delta.Part(row_delta.base_name(output, 0), 0, "", 0, 0)
    fixtures.put_head(out_dir, row_delta.Head(output, 0, 0, stamps, base, (), row_delta.MERGE_KEY))


TARGETED_CEILINGS: list[int] = []


def _stub_targeted(monkeypatch, summary):
    """Stub the targeted mode's inputs, its plan, which records the ceiling it is planned at in TARGETED_CEILINGS and carries it, and its run, which returns `summary`."""
    plan = deep_sweep.TargetedPlan(
        spec=toy_spec(),
        units=0,
        rules={config: 0 for config in conform.SETTLEMENT_CONFIGS},
        texts={config: 0 for config in conform.SETTLEMENT_CONFIGS},
        memo_windows=deep_sweep.DEEP_SWEEP_MEMO_WINDOWS,
    )
    monkeypatch.setattr(deep_sweep, "sweep_inputs", _inputs)
    monkeypatch.setattr(
        deep_sweep,
        "plan_targeted",
        lambda inputs, memo_windows, rules: TARGETED_CEILINGS.append(memo_windows)
        or dataclasses.replace(plan, memo_windows=memo_windows),
    )
    monkeypatch.setattr(
        deep_sweep, "run_targeted", lambda inputs, plan, jobs, report_every: _answer(summary, peaks={})
    )


def test_a_rune_edit_makes_the_targeted_mode_due_only_when_it_changes_a_bk1_la4_rule(
    bench, monkeypatch, capsys
):
    """The targeted mode keeps its own green record and refreshes no other. Under it, a build whose only change is a rule outside the settle:bk1-la4 class leaves the mode current, while a changed bk1-la4 rule or certificate makes it due and names the table. A red run clears the record it contradicts. `--targeted` takes no `--max-length`."""
    _write_head(bench, toy_table())
    _stub_targeted(monkeypatch, {"pass": True, "divergences": 0})
    TARGETED_CEILINGS.clear()
    assert deep_sweep.main(["--targeted", "--status"]) == 1
    assert "never-run" in capsys.readouterr().out
    assert deep_sweep.main(["--targeted"]) == 0
    assert "targeted green — recorded in targeted-sweep-green.json" in capsys.readouterr().out
    assert [outcome for outcome, _ in CHECKS] == ["green"]
    assert isinstance(CHECKS[0][1]["written"], write_meter.WriteFigure)
    assert green_record.read_green_record(bench / "deep-sweep-green.json") is None
    assert green_record.read_green_record(bench / "conform-green.json") is None
    assert deep_sweep.main(["--targeted", "--status"]) == 0
    toy = toy_table()
    first, _second, third = toy.rules
    toy.rules = (first, _toy_rule("qsFee", None, ("qsFee",), "qsFee.sole.ex-y5"), third)
    _write_head(bench, toy)
    assert deep_sweep.main(["--targeted", "--status"]) == 0
    _write_head(bench, toy_table(look4=("qsTea",)))
    assert deep_sweep.main(["--targeted", "--status"]) == 1
    assert "settle:bk1-la4[every-set] (changed)" in capsys.readouterr().out
    _write_head(bench, toy_table())
    _stub_targeted(monkeypatch, {"pass": False, "divergences": 1})
    assert deep_sweep.main(["--targeted"]) == 1
    assert green_record.read_green_record(bench / "targeted-sweep-green.json") is None
    with pytest.raises(SystemExit, match="drop --max-length"):
        deep_sweep.main(["--targeted", "--max-length", "6"])


def test_the_targeted_mode_takes_the_tables_rules_under_every_combination(bench, monkeypatch, capsys):
    """The targeted mode's record is over the table's rules, keyed on one line that names it, and it needs the table's head. The report counts the one table's rules and every combination's texts, and the request names no table."""
    assert deep_sweep.targeted_lines(bench) is None
    _write_head(bench, toy_table())
    lines = deep_sweep.targeted_lines(bench)
    assert lines is not None
    assert [line.split("\t")[0] for line in lines if line.startswith(deep_sweep.TARGETED_CLASS)] == [
        "settle:bk1-la4[every-set]"
    ]
    _write_head(bench, toy_table(look4=("qsTea",)))
    assert deep_sweep.targeted_lines(bench) != lines

    spec = spec_load.load_default_spec()
    configs = deep_sweep.targeted_configs(spec)
    assert configs == (*conform.SETTLEMENT_CONFIGS, *conform.combined_configs(spec))
    handed: list[dict] = []

    def planned(request: dict) -> dict:
        handed.append(request)
        return _targeted_planned(request, {config: 1 for config in configs}) | {"units": [{}] * len(configs)}

    def ran(request: dict) -> dict:
        counted = planned(request)["targeted"]
        return driver_answer({config: counted[config]["texts"] for config in configs}, len(configs), counted)

    _driver_stubs(monkeypatch, spec, planned, ran)
    assert deep_sweep.main(["--targeted"]) == 0
    out = capsys.readouterr().out
    assert "by the rules of the one table every-set" in out
    for config in configs:
        assert f"deep sweep[{config}]: targeted, 3 texts, the certificates of every-set's 1 " in out
    for request in handed:
        assert "every_set" not in request["texts"]


def test_a_targeted_plan_carries_the_stated_window_ceiling(bench, monkeypatch, capsys):
    """A targeted unit runs as a settlement unit does, so its plan carries the settlement units' ceiling, DEEP_SWEEP_MEMO_WINDOWS, or the one `AMS_DEEP_SWEEP_MEMO_WINDOWS` states, which the plan line shows."""
    _write_head(bench, toy_table())
    _stub_targeted(monkeypatch, {"pass": True, "divergences": 0})
    TARGETED_CEILINGS.clear()
    assert deep_sweep.main(["--targeted"]) == 0
    monkeypatch.setenv(deep_sweep.MEMO_WINDOWS_ENV, "400")
    assert deep_sweep.main(["--targeted"]) == 0
    assert TARGETED_CEILINGS == [deep_sweep.DEEP_SWEEP_MEMO_WINDOWS, 400]
    out = capsys.readouterr().out
    for ceiling in TARGETED_CEILINGS:
        assert f"releases its memos before they pass {ceiling} windows" in out


def test_a_run_that_ends_cleanly_with_pass_false_is_red(bench, monkeypatch):
    """The driver exits 0 for a run whose units diverged, so the sweep reads the summary's `pass`, never the exit: a summary that says `pass` false is red, records no green and clears a contradicted one, even when it counts no divergence."""
    fingerprint = skip_keys.deep_sweep_skip_fingerprint(bench)
    assert fingerprint is not None
    skip_keys.record_deep_sweep_green(fingerprint, 5, path=bench / "deep-sweep-green.json")
    _stub_sweep(monkeypatch, {"pass": False, "divergences": 0})
    assert deep_sweep.main([]) == 1
    assert green_record.read_green_record(bench / "deep-sweep-green.json") is None
    assert [outcome for outcome, _ in CHECKS] == ["red"]


def test_a_targeted_run_that_ends_cleanly_with_pass_false_is_red(bench, monkeypatch):
    """The targeted mode reads the summary's `pass` as the exhaustive sweep does: a summary that says `pass` false is red, records no green and clears a targeted green it contradicts, even when it counts no divergence."""
    _write_head(bench, toy_table())
    lines = deep_sweep.targeted_lines(bench)
    assert lines is not None
    targeted_green = bench / "targeted-sweep-green.json"
    deep_sweep.record_green(targeted_green, deep_sweep._digest_lines(lines))
    _stub_targeted(monkeypatch, {"pass": False, "divergences": 0})
    assert deep_sweep.main(["--targeted"]) == 1
    assert green_record.read_green_record(targeted_green) is None
    assert [outcome for outcome, _ in CHECKS] == ["red"]


def _driver_stubs(monkeypatch, spec: ResolvedSpec, plan, run) -> None:
    """Stub the inputs, which yield `spec`, the request, and the driver's plan and run, which answer `plan(request)` and `run(request)`."""

    @contextlib.contextmanager
    def inputs(prefix):
        yield deep_sweep.SweepInputs(spec, Path("facts.json"), Path("Senior-Regular.otf"))

    monkeypatch.setattr(deep_sweep, "sweep_inputs", inputs)
    monkeypatch.setattr(
        sweep_run_exec, "request_document", lambda spec, facts, font, summary, **fields: fields
    )
    monkeypatch.setattr(sweep_run_exec, "plan", plan)
    monkeypatch.setattr(sweep_run_exec, "run", run)


def _ran(spec: ResolvedSpec, request: dict, *, texts=None, units: int = 10, targeted=None) -> dict:
    """The answer to an exhaustive `request` over `spec` that sweeps every text and unit the plan counts and passes, or the whole answer to another run: over `texts`, in `units` units, or with `targeted` counts."""
    counted = _planned(spec, request)["config_texts"] if texts is None else texts
    return driver_answer(counted, units, targeted)


def _skewed(counts: dict) -> dict:
    """`counts` with its first configuration's count one higher."""
    first = next(iter(counts))
    return {**counts, first: counts[first] + 1}


@pytest.mark.parametrize(
    ("plan", "run", "message"),
    [
        (
            lambda spec, request: {**_planned(spec, request), "config_texts": {"default": 1}},
            None,
            r"deep sweep: the plan failed: sweep-run planned other than it was asked to: it planned the configurations \['default'\]",
        ),
        (
            lambda spec, request: {
                **_planned(spec, request),
                "config_texts": _skewed(_planned(spec, request)["config_texts"]),
            },
            None,
            r"deep sweep: the plan failed: sweep-run planned the texts .*, not the .* of every length each configuration sweeps",
        ),
        (
            _planned,
            lambda spec, request: _ran(spec, request, texts={"default": 3}),
            r"deep sweep: the sweep failed: sweep-run answered a run other than the one asked for: it answered results for \['default'\]",
        ),
        (
            _planned,
            lambda spec, request: _ran(spec, request, texts=_skewed(_planned(spec, request)["config_texts"])),
            r"deep sweep: the sweep failed: sweep-run answered a run other than the one asked for: it counted the texts shaped as",
        ),
        (
            _planned,
            lambda spec, request: _ran(spec, request, units=9),
            r"deep sweep: the sweep failed: sweep-run answered a run other than the one asked for: it counted the units as 9, not the 10 asked for",
        ),
        (
            _planned,
            lambda spec, request: _ran(
                spec,
                request,
                targeted={
                    config: {"rules": 0, "texts": count}
                    for config, count in _planned(spec, request)["config_texts"].items()
                },
            ),
            r"deep sweep: the sweep failed: sweep-run answered a run other than the one asked for: it counted the targeted rules and texts as",
        ),
        (
            _planned,
            lambda spec, request: {
                **_ran(spec, request),
                "results": [{"config": config} for config in _planned(spec, request)["config_texts"]],
                "summary": {"pass": True},
            },
            r"deep sweep: the sweep failed: sweep-run answered other than its specification says: its summary holds \['pass'\]",
        ),
    ],
    ids=[
        "plan-configurations",
        "plan-texts",
        "answer-configurations",
        "answer-texts",
        "answer-units",
        "answer-targeted",
        "answer-without-its-counts",
    ],
)
def test_a_plan_or_an_answer_to_another_sweep_stops_it_and_records_nothing(
    bench, monkeypatch, plan, run, message
):
    """The sweep holds the driver to what it asked for: the plan must count every acceptance configuration, in order, and for each every text of its lengths, or of them every one that holds a trigger letter, as `sweep_run_exec.expected_texts` counts them apart from the driver, and the answer must count the texts and the units the plan counted, name no targeted counts and hold every field an answer has. Either that does not, even an answer whose summary passed, stops the sweep with the mismatch, records no check line and no green, and leaves a green it would have contradicted, as a failed driver does."""
    spec = _gated_spec(("qsTea",))
    ran: list[dict] = []
    _driver_stubs(
        monkeypatch,
        spec,
        lambda request: plan(spec, request),
        lambda request: ran.append(request) or (run or _ran)(spec, request),
    )
    with pytest.raises(SystemExit, match=message):
        deep_sweep.main([])
    assert CHECKS == []
    assert green_record.read_green_record(bench / "deep-sweep-green.json") is None
    assert green_record.read_green_record(bench / "conform-green.json") is None
    assert len(ran) == (0 if run is None else 1)


def test_a_sweep_held_to_its_plan_records_its_green(bench, monkeypatch):
    """The checks that stop a sweep answering another run pass the run that was asked for: a plan and an answer that count every text of every configuration's lengths record the green."""
    spec = _gated_spec(("qsTea",))
    _driver_stubs(
        monkeypatch, spec, lambda request: _planned(spec, request), lambda request: _ran(spec, request)
    )
    assert deep_sweep.main([]) == 0
    assert [outcome for outcome, _ in CHECKS] == ["green"]
    assert isinstance(CHECKS[0][1]["written"], write_meter.WriteFigure)
    assert green_record.read_green_record(bench / "deep-sweep-green.json") is not None


TOY_RULES = dict.fromkeys(conform.SETTLEMENT_CONFIGS, 1)


def _targeted_planned(request: dict, rules=None) -> dict:
    """The driver's targeted plan over the toy head: a unit for each configuration, the table's one `settle:bk1-la4` rule for each configuration (`TOY_RULES`) unless `rules` gives others, and three texts a rule."""
    counted = TOY_RULES if rules is None else rules
    targeted = {config: {"rules": count, "texts": 3 * count} for config, count in counted.items()}
    return {
        "units": [{}] * len(TOY_RULES),
        "config_texts": {config: counts["texts"] for config, counts in targeted.items()},
        "targeted": targeted,
    }


def _targeted_ran(request: dict, targeted=None) -> dict:
    """The passing answer to a targeted `request` that counts what the plan does, or `targeted` in its place."""
    counted = _targeted_planned(request)["targeted"] if targeted is None else targeted
    texts = {config: counts["texts"] for config, counts in counted.items()}
    return driver_answer(texts, len(TOY_RULES), counted)


@pytest.mark.parametrize(
    ("plan", "run", "message"),
    [
        (
            lambda request: _targeted_planned(request, {**TOY_RULES, "default": 2}),
            None,
            r"deep sweep: the plan failed: sweep-run planned other than it was asked to: the rules .*, not the .* in the heads",
        ),
        (
            lambda request: {**_targeted_planned(request), "config_texts": {"default": 3}},
            None,
            r"deep sweep: the plan failed: sweep-run planned other than it was asked to: it planned the configurations \['default'\]",
        ),
        (
            _targeted_planned,
            lambda request: _targeted_ran(
                request,
                targeted={
                    **_targeted_planned(request)["targeted"],
                    "default": {"rules": 2, "texts": 3},
                },
            ),
            r"deep sweep: the sweep failed: sweep-run answered a run other than the one asked for: it counted the targeted rules and texts as",
        ),
        (
            _targeted_planned,
            lambda request: _targeted_ran(request, targeted={"default": {"rules": 1, "texts": 3}}),
            r"deep sweep: the sweep failed: sweep-run answered a run other than the one asked for: it answered results for \['default'\]",
        ),
    ],
    ids=["plan-rules", "plan-configurations", "answer-rules", "answer-texts"],
)
def test_a_targeted_plan_or_answer_to_another_sweep_stops_it_and_records_nothing(
    bench, monkeypatch, plan, run, message
):
    """The targeted mode holds the driver to what it asked for: the plan must count every configuration, in order, and for each the `settle:bk1-la4` rules in the head the run is keyed on (`targeted_key`), and the answer the rules, guards and texts the plan counted. Either that does not, even an answer whose summary passed, stops the run with the mismatch and records no check line and no green."""
    _write_head(bench, toy_table())
    ran: list[dict] = []
    _driver_stubs(
        monkeypatch, toy_spec(), plan, lambda request: ran.append(request) or (run or _targeted_ran)(request)
    )
    with pytest.raises(SystemExit, match=message):
        deep_sweep.main(["--targeted"])
    assert CHECKS == []
    assert green_record.read_green_record(bench / "targeted-sweep-green.json") is None
    assert len(ran) == (0 if run is None else 1)
    _driver_stubs(monkeypatch, toy_spec(), _targeted_planned, _targeted_ran)
    assert deep_sweep.main(["--targeted"]) == 0
    assert green_record.read_green_record(bench / "targeted-sweep-green.json") is not None


@pytest.mark.parametrize("targeted", [False, True], ids=["exhaustive", "targeted"])
def test_a_plan_the_driver_refuses_stops_with_its_message_and_records_nothing(bench, monkeypatch, targeted):
    """A request the driver refuses at plan time (`ams_program.RunError` from `sweep_run_exec.plan`) stops the sweep with the driver's message, as a failed run does, never a traceback, and records nothing."""
    _write_head(bench, toy_table())

    def refused(request):
        raise deep_sweep.ams_program.RunError("a request whose configurations name no roster")

    _driver_stubs(monkeypatch, toy_spec() if targeted else _gated_spec(("qsTea",)), refused, None)
    with pytest.raises(
        SystemExit, match="deep sweep: the plan failed: a request whose configurations name no roster"
    ):
        deep_sweep.main(["--targeted"] if targeted else [])
    assert CHECKS == []


def test_a_failed_driver_stops_with_its_message_and_records_nothing(bench, monkeypatch):
    """A unit that failed or a count that did not add up ends the driver's run with its message (`ams_program.RunError`), which stops the sweep with that message, records no check line and leaves the green records as they were."""
    _stub_plan(monkeypatch)

    def failed(inputs, plan, max_length, jobs, report_every):
        raise deep_sweep.ams_program.RunError("unit 3 of 21 (ss06+ss07, swept whole): boom")

    monkeypatch.setattr(deep_sweep, "run_sweep", failed)
    with pytest.raises(
        SystemExit, match=r"deep sweep: the sweep failed: unit 3 of 21 \(ss06\+ss07, swept whole\): boom"
    ):
        deep_sweep.main([])
    assert CHECKS == []
    assert green_record.read_green_record(bench / "deep-sweep-green.json") is None


def _unbuilt(error):
    def ensure_built():
        raise error

    return ensure_built


@pytest.mark.parametrize("targeted", [False, True], ids=["exhaustive", "targeted"])
def test_a_binary_that_does_not_build_stops_the_sweep_with_its_message_and_records_nothing(
    bench, monkeypatch, targeted
):
    """A program that does not build stops the sweep as refused facts do where the facts' writer asks for the build, and as a failed driver does where the driver's runner does, each with the build's message in place of a traceback, no check line recorded and no green."""
    from engine.pipeline import spec_load

    argv = ["--targeted"] if targeted else []
    _write_head(bench, toy_table())
    spec = toy_spec() if targeted else _gated_spec(("qsTea",))
    monkeypatch.setattr(spec_load, "load_default_spec", lambda: spec)
    monkeypatch.setattr(deep_sweep, "build_kern_classes", lambda: bench / "kern-classes.json")
    monkeypatch.setattr(deep_sweep.run_build, "tables_inputs", lambda: "stamp")
    monkeypatch.setattr("engine.pipeline.fingerprint.rune_digests", lambda root: {})
    monkeypatch.setattr(ams_program, "ensure_built", _unbuilt(ams_program.BuildError("no blood on PATH")))
    with pytest.raises(SystemExit, match="deep sweep: the sweep's facts were refused: no blood on PATH"):
        deep_sweep.main(argv)
    with monkeypatch.context() as stale:
        stale.setattr(ams_program, "ensure_current", _unbuilt(ams_program.BuildError("a source is broken")))
        with pytest.raises(SystemExit, match="^deep sweep: a source is broken$"):
            deep_sweep.main(argv)
    monkeypatch.setattr(deep_sweep, "sweep_inputs", _inputs)
    monkeypatch.setattr(sweep_run_exec, "request_document", lambda *args, **fields: fields)
    monkeypatch.setattr(deep_sweep, "sweep_triggers", lambda spec: ({}, {}))
    monkeypatch.setattr(
        ams_program, "ensure_built", _unbuilt(ams_program.BuildError("the program did not build"))
    )
    with pytest.raises(SystemExit, match="deep sweep: the plan failed: the program did not build"):
        deep_sweep.main(argv)
    assert CHECKS == []
    assert green_record.read_green_record(bench / "deep-sweep-green.json") is None
    assert green_record.read_green_record(bench / "targeted-sweep-green.json") is None


def test_a_sidecar_lost_while_the_sweep_ran_hands_gate_conform_no_green(bench, monkeypatch, capsys):
    """The refresh of gate:conform's green needs the per-edit sweep's key from before the sweep and the same key after it: a build whose behavior-class sidecar does not read has none (`skip_keys.conform_skip_fingerprint` returns None), and two missing keys are no match, so nothing is recorded for gate:conform."""
    _stub_sweep(monkeypatch, {"pass": True, "divergences": 0})
    monkeypatch.setattr(deep_sweep, "conform_skip_fingerprint", lambda root, max_length: None)
    assert deep_sweep.main([]) == 0
    assert not (bench / "conform-green.json").exists()
    assert "gate:conform: green too" not in capsys.readouterr().out


def test_a_stop_that_reaches_the_driver_ends_the_sweep_with_its_signal(bench, monkeypatch, capsys):
    """A stop signal that ended the driver's run (`cycle_stop.CycleStopped`, which `sweep_run_exec.run` raises for the driver's 128 plus the signal, and the stop handler raises for one that reaches this process) ends the sweep with 128 plus the signal's number, saying so, and records nothing."""
    import signal

    _stub_plan(monkeypatch)

    def stopped(inputs, plan, max_length, jobs, report_every):
        raise cycle_stop.CycleStopped(signal.SIGTERM)

    monkeypatch.setattr(deep_sweep, "run_sweep", stopped)
    assert deep_sweep.main([]) == 128 + signal.SIGTERM
    assert (
        f"stopped by signal {int(signal.SIGTERM)}, every unit's process killed — nothing recorded"
        in capsys.readouterr().err
    )
    assert CHECKS == []


def test_the_runs_ask_the_driver_and_return_its_summary_and_peaks(monkeypatch):
    """`run_sweep` and `run_targeted` hand the driver the deep sweep's request (`driver: deep`, the width, the window ceiling, the report's interval, the summary's name under the build, and the texts: the exhaustive mode's maximum length and each configuration's trigger letters, or the targeted mode over the build's heads at `TARGETED_UNIT_TEXTS`), and return its answer, whose summary the sweep prints with the texts each configuration shaped beside its sequences (`sweep_run_exec.Answer.deep_summary`) and whose peaks it records. `plan_targeted` takes the units and each configuration's rules, guards and texts from the driver's plan."""
    monkeypatch.setattr(deep_sweep, "targeted_configs", lambda spec: conform.SETTLEMENT_CONFIGS)
    from engine.tools import sweep_run_exec

    handed: list[dict] = []
    monkeypatch.setattr(
        sweep_run_exec,
        "request_document",
        lambda spec, facts, font, summary, **fields: {"summary": summary, **fields},
    )
    answer = {**driver_answer({"default": 5, "ss03": 2}, 4), "peaks": {"default": 11}, "width": 2}
    monkeypatch.setattr(sweep_run_exec, "run", lambda request: handed.append(request) or answer)
    inputs = deep_sweep.SweepInputs(cast(ResolvedSpec, None), Path("facts.json"), Path("font.otf"))
    plan = dataclasses.replace(
        _plan(4), letters={"ss03": (frozenset("\ue652"),)}, memo_windows=9, texts={"default": 5, "ss03": 2}
    )
    ran = deep_sweep.run_sweep(inputs, plan, 6, 2, report_every=30.0)
    assert ran.passed
    summary, peaks = ran.deep_summary(), ran.peaks
    assert summary == {
        "sequences": 5,
        "sequences_by_config": {"default": 5, "ss03": 2},
        "shaping_runs": 14,
        "divergences": 0,
        "pass": True,
        "notes": [],
    }
    assert list(summary) == [
        "sequences",
        "sequences_by_config",
        "shaping_runs",
        "divergences",
        "pass",
        "notes",
    ]
    assert peaks == {"default": 11}
    (request,) = handed
    assert (request["driver"], request["jobs"], request["memo_windows"], request["report_seconds"]) == (
        "deep",
        2,
        9,
        30.0,
    )
    assert request["texts"] == {"kind": "exhaustive", "max_length": 6, "triggers": {"ss03": [[0xE652]]}}
    assert request["summary"] == deep_sweep.run_build.OUT_DIR / deep_sweep.SUMMARY_NAME
    counts = {config: {"rules": 2, "texts": 30} for config in conform.SETTLEMENT_CONFIGS}
    monkeypatch.setattr(
        sweep_run_exec,
        "plan",
        lambda request: handed.append(request)
        or {
            "units": [{}] * 6,
            "config_texts": {config: 30 for config in conform.SETTLEMENT_CONFIGS},
            "targeted": counts,
        },
    )
    targeted = deep_sweep.plan_targeted(inputs, 9, 2)
    assert (targeted.units, targeted.texts["ss03"], targeted.memo_windows) == (
        6,
        30,
        9,
    )
    assert handed[-1]["texts"] == {
        "kind": "targeted",
        "build": str(deep_sweep.run_build.OUT_DIR),
        "unit_texts": deep_sweep.TARGETED_UNIT_TEXTS,
    }
    answer = driver_answer({config: 30 for config in conform.SETTLEMENT_CONFIGS}, 6, counts)
    assert deep_sweep.run_targeted(inputs, targeted, 3, report_every=30.0).targeted == counts
    assert handed[-1]["summary"] == deep_sweep.run_build.OUT_DIR / deep_sweep.TARGETED_SUMMARY_NAME
    assert handed[-1]["jobs"] == 3
