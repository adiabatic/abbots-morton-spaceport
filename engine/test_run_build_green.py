"""Tests for the green records and check lines run_build writes, plus its exit handling and the conformance sweep's units. An interactive run_build, `--conform-only`, and `--gates-only` record the same green files the artifact cycle skips on, so a fix verified by hand is not verified again by the next cycle, and each records its result as a check line in the timings journal. The results come from artifact_cycle's evaluators (`evaluate_run_build_gate`, `evaluate_conform_gate`). `--gates-only` records run_build's green only when a prior green exists and every input that moved since it is gate-side (`artifact_cycle.gates_only_rerun`), so the next cycle can skip run_build after a contact allow-list bless."""

import contextlib
import dataclasses
import fcntl
import io
import json
import os
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.pipeline import (
    build_lock,
    conform,
    every_set,
    fingerprint,
    fixtures,
    glyph_chain_exec,
    glyph_facts,
    kernel_exec,
    run_build,
    run_build_exec,
    run_build_gates,
    table_build_exec,
)
from engine.tools import artifact_cycle as ac
from engine.tools import build_fonts
from engine.tools import calibrate_budgets as cb
from engine.tools import console
from engine.tools import cycle_paths, green_record, sweep_binary, sweep_facts_exec, sweep_run_exec
from engine.tools import cycle_timings as ct

LONG_AGO_NS = 1_000_000_000

STAGE_A = {"data": "d", "pipeline_code": "p"}
# The defect fields of a chain that found nothing, as the build binary's glyph chain answers them in its summary.
CLEAN_DEFECTS = {key: [] for key in glyph_chain_exec.DEFECT_SUMMARY_KEYS}
# The facing pairs of a chain that resolved one, as the build binary's glyph chain answers them, less the keys no test here reads.
RESOLUTION = {
    "sides": [
        ["qsNo", "leading", "loop", "none", None, False],
        ["qsTea", "following", None, None, None, False],
    ],
    "pairs": [[0, 1, 0, [], [0], []]],
}
CONTACT_ERROR = {**CLEAN_DEFECTS, "defect_errors": ["E-CONTACT qsAh~qsBay: ink collision"]}


@pytest.fixture
def green_store(tmp_path):
    return tmp_path / "build-green.json"


def _checks():
    """The check lines this test recorded. `ct.JOURNAL` is read at call time because engine/conftest.py's autouse fixture redirects it under tmp_path. The same fixture removes the cycle's run id from the environment; without that, running this suite inside a real cycle would make every entry point here skip its check line."""
    return ct.load_checks(ct.JOURNAL)


def _phases(output):
    """The phases this run opened and the labels its `[t]` lines closed, parsed with `console.parse_line` as the cycle console parses a child's output. A phase with no matching timing would reach the terminal with no duration."""
    events = [console.parse_line(line) for line in output.splitlines()]
    opened = [event.name for event in events if isinstance(event, console.Phase)]
    closed = [event.label for event in events if isinstance(event, console.Timing)]
    return opened, closed


def _keys(values):
    calls = iter(values)
    return lambda: next(calls)


class HardExit(Exception):
    pass


class FlushRecorder:
    def __init__(self, name, events):
        self.name = name
        self.events = events

    def flush(self):
        self.events.append(f"flush {self.name}")

    def write(self, value):
        self.events.append(f"write {self.name} {value}")
        return len(value)


def test_hard_exit_flushes_both_streams_before_os_exit(monkeypatch):
    events = []
    monkeypatch.setattr(run_build_gates.sys, "stdout", FlushRecorder("stdout", events))
    monkeypatch.setattr(run_build_gates.sys, "stderr", FlushRecorder("stderr", events))

    def exit_(status):
        events.append(f"exit {status}")
        raise HardExit

    monkeypatch.setattr(run_build_gates.os, "_exit", exit_)
    with pytest.raises(HardExit):
        run_build_gates._hard_exit(7)
    assert events == ["flush stdout", "flush stderr", "exit 7"]


def test_cli_flushes_output_before_preserving_string_system_exit(monkeypatch):
    events = []
    monkeypatch.setattr(run_build_gates.sys, "stdout", FlushRecorder("stdout", events))
    monkeypatch.setattr(run_build_gates.sys, "stderr", FlushRecorder("stderr", events))

    def main():
        print("summary")
        raise SystemExit("expected failure")

    def exit_(status):
        events.append(f"exit {status}")
        raise HardExit(status)

    monkeypatch.setattr(run_build_gates, "main", main)
    monkeypatch.setattr(run_build_gates.os, "_exit", exit_)
    with pytest.raises(HardExit, match="1"):
        run_build_gates._run_cli()
    assert events.index("flush stdout") < events.index("write stderr expected failure")
    assert events[-3:] == ["flush stdout", "flush stderr", "exit 1"]


def test_cli_hard_exits_zero_after_a_normal_return(monkeypatch):
    monkeypatch.setattr(run_build_gates, "main", lambda: None)
    monkeypatch.setattr(run_build_gates, "_hard_exit", lambda status: (_ for _ in ()).throw(HardExit(status)))
    with pytest.raises(HardExit, match="0"):
        run_build_gates._run_cli()


def test_cli_leaves_unexpected_exceptions_to_the_interpreter(monkeypatch):
    monkeypatch.setattr(run_build_gates, "main", lambda: (_ for _ in ()).throw(RuntimeError("boom")))
    monkeypatch.setattr(run_build_gates, "_hard_exit", lambda _status: pytest.fail("must not hard-exit"))
    with pytest.raises(RuntimeError, match="boom"):
        run_build_gates._run_cli()


def test_records_when_the_key_holds_across_the_run(green_store):
    run_build_gates._settle_green(green_store, "fp-1", True, _keys(["fp-1"]), "run_build")
    record = ac.read_green_record(green_store)
    assert record is not None
    assert record["fingerprint"] == "fp-1"


def test_records_nothing_when_the_inputs_moved_mid_run(green_store, capsys):
    run_build_gates._settle_green(green_store, "fp-1", True, _keys(["fp-2"]), "run_build")
    assert ac.read_green_record(green_store) is None
    assert "changed while it ran" in capsys.readouterr().out


def test_red_deletes_a_contradicted_record(green_store):
    ac.record_green(green_store, "fp-1")
    run_build_gates._settle_green(green_store, "fp-1", False, _keys([]), "run_build")
    assert ac.read_green_record(green_store) is None


def test_red_leaves_a_record_for_other_content_alone(green_store):
    ac.record_green(green_store, "fp-other")
    run_build_gates._settle_green(green_store, "fp-1", False, _keys([]), "run_build")
    record = ac.read_green_record(green_store)
    assert record is not None
    assert record["fingerprint"] == "fp-other"


@pytest.mark.parametrize("ok", [True, False])
def test_a_cycle_child_leaves_green_finalization_to_its_parent(monkeypatch, green_store, ok):
    """The presence of the cycle run id gives the parent ownership, including when its value is empty. A child neither publishes nor invalidates, and does not read finalization inputs."""
    monkeypatch.setenv(ct.CYCLE_RUN_ENV, "")
    monkeypatch.setattr(
        green_record, "settle_green", lambda *args, **kwargs: pytest.fail("child finalized a green")
    )
    run_build_gates._settle_green(green_store, "fp-1", ok, _keys([]), "run_build")


def _answered(red=None, **fields):
    """The answer of a build binary's run that passed every stage, or went red at `red`'s, with the given fields in place of its own."""
    stages: dict[str, str] = dict.fromkeys(run_build_exec.STAGES, "passed")
    if red is not None:
        stages[red.stage] = "refused" if red.finding else "failed"
    answer = run_build_exec.Answer(
        red=red,
        stages=stages,
        replaced=red is None or red.stage != "outgoing",
        summary={"defect_errors": [], "notes": []} if red is None else None,
        lines=(),
        peaks={},
        pending=None,
    )
    return dataclasses.replace(answer, **fields)


def _red(stage, message="why", name: str | None = "SystemExit", issues=None):
    return run_build_exec.Red(stage, name, None, message, issues)


REQUEST = {"tables": {"reuse": {"lines": {"spec": "dump"}}}}


def _stub_full_run(monkeypatch, out_dir, *, defect_errors=(), pins=True, pins_in_scope=143, answer=None):
    """Stubs everything `run_build.full_run` calls, the Stage A capture included, and points `run_build.OUT_DIR`, where the Stage A record is deleted and written, at `out_dir`. The build binary's run gives `answer`, or one that passed with `defect_errors` in its summary."""
    monkeypatch.setattr(run_build, "OUT_DIR", out_dir)
    monkeypatch.setattr(run_build.fingerprint, "stage_a", lambda root: dict(STAGE_A))
    monkeypatch.setattr(run_build, "load_default_spec", lambda: object())
    monkeypatch.setattr(run_build, "run_request", lambda *_args, **_rest: REQUEST)
    monkeypatch.setattr(table_build_exec, "ensure_built", lambda: None)
    monkeypatch.setattr(ac, "run_build_skip_files", lambda root=None: {})
    if answer is None:
        answer = _answered(summary={"defect_errors": list(defect_errors), "notes": []})
    monkeypatch.setattr(run_build_exec, "run", lambda request, *, lock: answer)
    monkeypatch.setattr(
        run_build_gates,
        "run_manual_pin_gate",
        lambda spec: {
            "pass": pins,
            "disagreements": [],
            "pins_in_scope": pins_in_scope,
            "replayed": pins_in_scope,
        },
    )
    monkeypatch.setattr(run_build_gates, "kern_inventory_check_failure", lambda out_dir, inputs, spec: None)


def test_main_runs_the_build_then_the_gates_that_stay_its_own(monkeypatch, tmp_path, capsys):
    """A bare run builds both binaries before the run starts, and over a run that passed replays the Manual pins and then checks the inventory. Each phase it opens on the console closes with a timing line. The fingerprint is taken before the build, so the green records the key the run started under."""
    store = tmp_path / "build-green.json"
    monkeypatch.setattr(cycle_paths, "BUILD_GREEN", store)
    monkeypatch.setattr(ac, "run_build_skip_fingerprint", lambda root=None: "fp-live")
    _stub_full_run(monkeypatch, tmp_path)
    events = []
    monkeypatch.setattr(table_build_exec, "ensure_built", lambda: events.append("built"))
    monkeypatch.setattr(run_build_exec, "run", lambda request, *, lock: events.append("run") or _answered())
    monkeypatch.setattr(
        run_build_gates,
        "run_manual_pin_gate",
        lambda spec: events.append("pins")
        or {"pass": True, "disagreements": [], "pins_in_scope": 4, "replayed": 4},
    )
    monkeypatch.setattr(
        run_build_gates,
        "kern_inventory_check_failure",
        lambda out_dir, inputs, spec: events.append(("inventory", out_dir)) or None,
    )
    run_build_gates.main([])
    assert events == ["built", "run", "pins", ("inventory", tmp_path)]
    opened, closed = _phases(capsys.readouterr().out)
    assert opened == ["spec_load", "run_total", "run_manual_pin_gate", "kern_inventory_check"]
    assert opened == closed
    record = ac.read_green_record(store)
    assert record is not None
    assert record["fingerprint"] == "fp-live"


@pytest.mark.parametrize(
    ("argv", "stated"),
    [
        ([], {}),
        (["--kernel-threads", "1"], {"kernel": 1}),
        (["--replay-threads", "1"], {"replay": 1}),
        (["--kernel-threads", "2", "--scratch-beside-default", "0"], {"kernel": 2, "beside": 0}),
        (["--fresh-tables"], {"force": True}),
    ],
)
def test_each_flag_reaches_its_own_field_of_the_request(monkeypatch, tmp_path, argv, stated):
    """`--kernel-threads`, `--replay-threads`, `--scratch-beside-default` and `--fresh-tables` each state one field of the request the run is started with, and one left out leaves its field to this machine. If one arrived as another, every later test would still pass while the cycle sized the wrong stage."""
    request_of = run_build.run_request
    asked = []

    def run(request, *, lock):
        asked.append(request)
        return _answered(summary={"defect_errors": [], "notes": []})

    _stub_full_run(monkeypatch, tmp_path)
    monkeypatch.setattr(run_build, "run_request", request_of)
    monkeypatch.setattr(run_build, "load_default_spec", fixtures.mini_spec)
    monkeypatch.setattr(run_build_exec, "run", run)
    for module in (run_build_exec, table_build_exec):
        monkeypatch.setattr(module, "usable_cores", lambda: 40)
    monkeypatch.setattr(kernel_exec, "kernel_threads_default", lambda **_terms: 3)
    monkeypatch.setattr(kernel_exec, "replay_threads_default", lambda **_terms: 4)
    monkeypatch.setattr(kernel_exec, "deltas_from_scratch", lambda *_width, **_terms: 1)
    monkeypatch.setattr(cycle_paths, "BUILD_GREEN", tmp_path / "build-green.json")
    monkeypatch.setattr(ac, "run_build_skip_fingerprint", lambda root=None: "fp-live")
    run_build_gates.main(argv)
    (request,) = asked
    derived = {"kernel": 3, "replay": 4, "beside": 1, "force": False}
    assert {
        "kernel": request["tables"]["threads"],
        "replay": request["gates"]["threads"]["replay"],
        "beside": request["tables"]["scratch_beside_default"],
        "force": request["tables"]["reuse"]["force"],
    } == {**derived, **stated}


def test_a_passing_run_records_a_green_and_exits_zero(monkeypatch, tmp_path):
    store = tmp_path / "build-green.json"
    monkeypatch.setattr(cycle_paths, "BUILD_GREEN", store)
    monkeypatch.setattr(ac, "run_build_skip_fingerprint", lambda root=None: "fp-live")
    _stub_full_run(monkeypatch, tmp_path)
    run_build_gates.main([])
    record = ac.read_green_record(store)
    assert record is not None
    assert record["fingerprint"] == "fp-live"


def test_a_green_vouches_for_the_fonts_on_disk_as_it_is_recorded(monkeypatch, tmp_path):
    monkeypatch.setattr(ac, "run_build_skip_fingerprint", lambda root=None: "fp-live")
    _stub_full_run(monkeypatch, tmp_path)
    for font in cycle_paths.BUILD_FONTS:
        font.write_bytes(b"built")
    run_build_gates.main([])
    assert not green_record.artifacts_replaced(ac.read_green_record(cycle_paths.BUILD_GREEN))
    for font in cycle_paths.BUILD_FONTS:
        font.write_bytes(b"edited")
        assert green_record.artifacts_replaced(ac.read_green_record(cycle_paths.BUILD_GREEN))
        font.write_bytes(b"built")


@pytest.mark.parametrize(
    ("answer", "recorded"),
    [
        (
            _answered(
                peaks={
                    "replay": {"walks": 3, "resident": 900, "footprint": 800},
                    "driver": {"resident": 70, "footprint": 60},
                }
            ),
            [
                (run_build.REPLAY_POOL_UNIT, 3, {"per walk": 300}, "resident"),
                (run_build.DRIVER_POOL_UNIT, 1, {"driver": 60}, "footprint"),
            ],
        ),
        (
            _answered(peaks={"replay": None, "driver": {"resident": 70, "footprint": None}}),
            [(run_build.DRIVER_POOL_UNIT, 1, {"driver": 70}, "resident")],
        ),
        (
            _answered(
                peaks={
                    "replay": {"walks": 3, "resident": 900, "footprint": 800},
                    "combinations": {"walks": 2, "resident": 1000, "footprint": 800},
                    "driver": {"resident": 70, "footprint": 60},
                }
            ),
            [
                (run_build.REPLAY_POOL_UNIT, 3, {"per walk": 300}, "resident"),
                (run_build.REPLAY_POOL_UNIT, 2, {"per walk": 500}, "resident"),
                (run_build.DRIVER_POOL_UNIT, 1, {"driver": 60}, "footprint"),
            ],
        ),
        (
            _answered(
                _red("glyph_chain"),
                peaks={
                    "replay": {"walks": 2, "resident": 900, "footprint": None},
                    "driver": {"resident": 70, "footprint": 60},
                },
            ),
            [(run_build.REPLAY_POOL_UNIT, 2, {"per walk": 450}, "resident")],
        ),
    ],
    ids=["whole", "nothing walked", "every-set", "red"],
)
def test_a_bare_run_records_what_its_processes_held(monkeypatch, tmp_path, answer, recorded):
    """The replay's kernel is recorded a walk, wherever one walked, and the build's own process where the run passed, under the units `make job-costs` reads."""
    monkeypatch.setattr(ac, "run_build_skip_fingerprint", lambda root=None: "fp-live")
    _stub_full_run(monkeypatch, tmp_path, answer=answer)
    with contextlib.suppress(SystemExit):
        run_build_gates.main([])
    records = ct.load_pool_records(ct.JOURNAL)
    assert [
        (r["unit"], r["width"], r["worker_peak_rss_bytes"], r["worker_reading"]) for r in records
    ] == recorded
    assert {unit for unit, *_rest in recorded} <= {name for unit in cb.UNITS for name in unit.pool_units}


def test_an_interactive_run_files_the_gates_result(monkeypatch, tmp_path):
    """The check line records the gate's green. It has no `run` field because no cycle started this run."""
    monkeypatch.setattr(ac, "run_build_skip_fingerprint", lambda root=None: "fp-live")
    _stub_full_run(monkeypatch, tmp_path)
    run_build_gates.main([])
    checks = _checks()
    assert len(checks) == 1
    assert checks[0]["check"] == "build"
    assert checks[0]["outcome"] == "green"
    assert "run" not in checks[0]


@pytest.mark.parametrize("red", [None, _red("replay")], ids=["green", "red"])
def test_an_interactive_run_files_its_builds_phases_and_a_run_that_builds_nothing_files_none(
    monkeypatch, tmp_path, red
):
    """A standalone run's check line carries the lines its build answered for it as `inner`, red or green. An invocation that builds nothing carries none, even in the process that ran the earlier build."""
    monkeypatch.setattr(ac, "run_build_skip_fingerprint", lambda root=None: "fp-live")
    lines = ("[t] enumerate[default] 0.1s", "[t] kernel_build_tables 1.5s structure=5 runes=12")
    _stub_full_run(monkeypatch, tmp_path, answer=_answered(red, lines=lines))
    with contextlib.suppress(SystemExit):
        run_build_gates.main([])
    _stub_full_run(monkeypatch, tmp_path)
    run_build_gates.main([])
    built, bare = _checks()
    assert [phase["label"] for phase in built["inner"]] == ["enumerate[default]", "kernel_build_tables"]
    assert built["inner"][-1]["runes"] == 12
    assert "inner" not in bare


def test_a_run_that_never_reached_its_evaluator_files_the_gate_that_stopped_it(monkeypatch, tmp_path):
    """A defect gate that stops the build leaves nothing for the evaluator to read, so the red check line carries the defect gate's failure, the text `--gates-only` and the cycle file for it (`artifact_cycle._defect_gate_failure`), and no failed ids. Only the exit message adds where to look."""
    monkeypatch.setattr(ac, "run_build_skip_fingerprint", lambda root=None: "fp-live")
    _stub_full_run(monkeypatch, tmp_path, defect_errors=["qsAh: contact"])
    with pytest.raises(SystemExit) as error:
        run_build_gates.main([])
    failure = "1 defect-gate error(s): qsAh: contact"
    assert str(error.value) == f"{failure}; see pipeline_summary.json"
    checks = _checks()
    assert len(checks) == 1
    assert checks[0]["outcome"] == "red"
    assert checks[0]["failures"] == [failure]
    assert checks[0]["failed_ids"] == []


@pytest.mark.parametrize("pins", [True, False])
@pytest.mark.parametrize("prior_key", [None, "fp-live", "fp-other"])
def test_a_cycle_spawned_run_publishes_no_checks_or_greens(monkeypatch, tmp_path, pins, prior_key):
    """The cycle owns a launched child's check line and green record. A passing child cannot publish or refresh a record, and a failed child leaves matching and unrelated prior records for the parent to settle. All a child does to the record is mark it as one whose files it replaced (`green_record.mark_artifacts_replaced`)."""
    store = tmp_path / "build-green.json"
    monkeypatch.setattr(cycle_paths, "BUILD_GREEN", store)
    if prior_key is not None:
        ac.record_green(store, prior_key)
    before = ac.read_green_record(store)
    monkeypatch.setenv(ct.CYCLE_RUN_ENV, "cafef00d1234")
    monkeypatch.setattr(ac, "run_build_skip_fingerprint", lambda root=None: "fp-live")
    _stub_full_run(monkeypatch, tmp_path, pins=pins)
    if pins:
        run_build_gates.main([])
    else:
        with pytest.raises(SystemExit):
            run_build_gates.main([])
    marked = None if before is None else {**before, "fingerprint": "", "replaced": prior_key}
    assert ac.read_green_record(store) == marked
    assert _checks() == []


RUNE = "glyph_data/runes/qsNo.yaml"
KERN = "glyph_data/runes/qsNo.yaml#kern"
ALLOW = "engine/contact-allow.yaml"


class _Sources:
    """The run_build key's inputs as a test edits them while a run is going: `lines`, which `run_build_skip_files` gives and the key is a function of."""

    def __init__(self, monkeypatch, **lines):
        self.lines = dict(lines)
        monkeypatch.setattr(ac, "run_build_skip_files", lambda root=None: dict(self.lines))
        monkeypatch.setattr(ac, "run_build_skip_fingerprint", lambda root=None: self.key())

    def key(self):
        return json.dumps(self.lines, sort_keys=True)

    def record(self, store):
        ac.record_green(store, self.key(), files=dict(self.lines))


def _full_run_over(monkeypatch, tmp_path, lines, **stubs):
    """A stubbed full run whose green record covers `lines`, which the sources on disk still hold."""
    store = tmp_path / "build-green.json"
    monkeypatch.setattr(cycle_paths, "BUILD_GREEN", store)
    _stub_full_run(monkeypatch, tmp_path, **stubs)
    sources = _Sources(monkeypatch, **lines)
    sources.record(store)
    return store, sources


def test_an_edit_saved_as_a_full_build_loads_the_runes_records_no_green(monkeypatch, tmp_path):
    """The key is taken before the runes are loaded, so an edit saved while they load is a key that moved: the build, whose font may lack the edit, records no green for it."""
    store, sources = _full_run_over(monkeypatch, tmp_path, {KERN: "k1"})
    monkeypatch.setattr(run_build, "load_default_spec", lambda: sources.lines.update({KERN: "k2"}))
    run_build_gates.main([])
    record = ac.read_green_record(store)
    assert record is not None and record["fingerprint"] == ""


def test_a_font_edit_put_back_after_a_full_build_read_it_leaves_the_old_green_unusable(monkeypatch, tmp_path):
    """The build compiled the font over a kern edit that was put back while it ran, so the Stage A record it writes matches the sources and so does the older green's key, over another font. The mark keeps the plain skip from standing on that green, and the next pass recompiles the font."""
    store, sources = _full_run_over(monkeypatch, tmp_path, {KERN: "k1"})
    sources.lines[KERN] = "k2"
    stubbed = run_build_exec.run

    def run(*args, **named):
        sources.lines[KERN] = "k1"
        return stubbed(*args, **named)

    monkeypatch.setattr(run_build_exec, "run", run)
    run_build_gates.main([])
    assert fingerprint.read_stage_a(tmp_path) == STAGE_A
    record = ac.read_green_record(store)
    assert record is not None and record["fingerprint"] != sources.key()
    assert ac.kern_only_rebuild(record, dict(sources.lines)) == []


@pytest.mark.parametrize("cycle", [False, True])
@pytest.mark.parametrize("pins", [True, False])
@pytest.mark.parametrize("moved", [RUNE, KERN])
def test_a_build_that_outlives_the_green_of_another_leaves_nothing_that_skips_on_its_font(
    monkeypatch, tmp_path, moved, pins, cycle
):
    """Build A runs over an edit. The edit is put back while A runs, and a hand build B runs over the sources on disk and goes green. A then writes the edit's font last, and its key has moved. B would wait for A but for the lock's file, which is deleted while A holds it. B's green, and B's Stage A record when the edit is one that record covers or A went red, describe a font no longer on disk, so neither may let a later pass skip, whether A passes or fails its pins, by hand or as a cycle's child."""
    store, sources = _full_run_over(monkeypatch, tmp_path, {RUNE: "old", KERN: "old"})
    monkeypatch.setattr(
        run_build.fingerprint, "stage_a", lambda root: {"data": sources.lines[RUNE], "pipeline_code": "p"}
    )
    font = tmp_path / "Senior-Regular.otf"
    stubbed, passing = run_build_exec.run, run_build_gates.run_manual_pin_gate

    def build_b(*args, **named):
        font.write_text("old")
        return stubbed(*args, **named)

    def build_a(*args, **named):
        sources.lines[moved] = "old"
        with monkeypatch.context() as other:
            other.delenv(ct.CYCLE_RUN_ENV, raising=False)
            other.setattr(run_build_exec, "run", build_b)
            other.setattr(run_build_gates, "run_manual_pin_gate", passing)
            build_lock.lock_path(tmp_path).unlink()
            run_build_gates.main([])
        left = ac.read_green_record(store)
        assert left is not None and left["fingerprint"] == sources.key()
        # B runs in this process, where A's own note of what it is writing would have outlived it.
        run_build_gates._writing_under = tmp_path
        font.write_text("edit")
        return stubbed(*args, **named)

    if cycle:
        monkeypatch.setenv(ct.CYCLE_RUN_ENV, "cafef00d1234")
    sources.lines[moved] = "edit"
    monkeypatch.setattr(run_build_exec, "run", build_a)
    if pins:
        run_build_gates.main([])
    else:
        failing = {"pass": False, "disagreements": [], "pins_in_scope": 4, "replayed": 4}
        monkeypatch.setattr(run_build_gates, "run_manual_pin_gate", lambda spec: failing)
        with pytest.raises(SystemExit):
            run_build_gates.main([])
    assert font.read_text() == "edit"
    # A cycle settles its passing child's green itself (`_do_run_build`).
    if not (cycle and pins):
        left = ac.read_green_record(store)
        assert left is not None and left["fingerprint"] != sources.key()
    if moved == RUNE or not pins:
        assert fingerprint.read_stage_a(tmp_path) is None


class _Runs:
    """Runs of `run_build` that overlap, each on a thread of its own, over the stubs of `_full_run_over`: the build binary's run writes the run's name into a table and then into the font, and does between the two what `between` holds for it. `log` is what each did, in order. The lock is held through an open file of each run's own, so threads exclude each other as processes do."""

    FILES = ("settlement-default.tsv", "Senior-Regular.otf")

    def __init__(self, monkeypatch, out_dir):
        self.out_dir = out_dir
        self.log: list[tuple[str, str]] = []
        self.between: dict[str, Callable[[], object]] = {}
        self.ended: dict[str, BaseException | None] = {}
        self.said: list[str] = []
        self.waits = threading.Event()
        self.threads: list[threading.Thread] = []
        monkeypatch.setattr(run_build_exec, "run", self._run)
        warn = build_lock.console.warn

        def warned(text):
            warn(text)
            if text.startswith("waiting for "):
                self.said.append(text)
                self.waits.set()

        monkeypatch.setattr(build_lock.console, "warn", warned)

    def _run(self, request, *, lock):
        assert os.fstat(lock).st_ino == build_lock.lock_path(self.out_dir).stat().st_ino
        name = threading.current_thread().name
        for nth, file in enumerate(self.FILES):
            if nth:
                self.between.get(name, lambda: None)()
            (self.out_dir / file).write_text(name)
            self.log.append((name, file))
        return _answered()

    def start(self, name, run=lambda: run_build_gates.main([])):
        def body():
            try:
                run()
                self.ended[name] = None
            except BaseException as error:
                self.ended[name] = error

        thread = threading.Thread(target=body, name=name, daemon=True)
        self.threads.append(thread)
        thread.start()
        return thread

    def join(self):
        """Wait for every run, which a deadlock would leave running."""
        for thread in self.threads:
            thread.join(60)
            assert not thread.is_alive(), f"{thread.name} did not end"

    def waited_on(self):
        """Wait until some run has said that it waits."""
        assert self.waits.wait(60)
        self.waits.clear()

    def on_disk(self):
        return [(self.out_dir / file).read_text() for file in self.FILES]


class _Killed(BaseException):
    """What ends a run here as a kill would: none of its handlers runs."""


@pytest.mark.parametrize("first", ["the green one", "the killed one"])
def test_a_build_killed_partway_beside_another_leaves_no_green_over_its_files(monkeypatch, tmp_path, first):
    """Two builds of the same sources overlap, and one is killed once it has replaced a table and before it writes a font. The one that comes second waits. When that is the killed one, the green it found is marked before it writes; when it is the other, its build is whole and its green is over its own files."""
    store, sources = _full_run_over(monkeypatch, tmp_path, {ALLOW: "a1"})
    runs = _Runs(monkeypatch, tmp_path)
    names = ["the green one", "the killed one"]
    second = next(name for name in names if name != first)

    def killed():
        raise _Killed

    def overlap(then):
        runs.start(second)
        runs.waited_on()
        then()

    acts = {"the green one": lambda: None, "the killed one": killed}
    runs.between[second] = acts[second]
    runs.between[first] = lambda: overlap(acts[first])
    runs.start(first)
    runs.join()
    assert isinstance(runs.ended["the killed one"], _Killed) and runs.ended["the green one"] is None
    record = ac.read_green_record(store)
    assert record is not None
    if first == "the green one":
        assert runs.on_disk() == ["the killed one", "the green one"]
        assert green_record.artifacts_replaced(record) and fingerprint.read_stage_a(tmp_path) is None
    else:
        assert runs.on_disk() == ["the green one", "the green one"]
        assert record["fingerprint"] == sources.key() and fingerprint.read_stage_a(tmp_path) == STAGE_A


def test_two_builds_whose_writes_would_interleave_run_one_after_the_other(monkeypatch, tmp_path):
    """The second waits, says once for what, and takes its key once it holds the lock, so an edit saved while it waited is in its build and its green."""
    store, sources = _full_run_over(monkeypatch, tmp_path, {RUNE: "r1"})
    runs = _Runs(monkeypatch, tmp_path)

    def between():
        runs.start("second")
        runs.waited_on()
        sources.lines[RUNE] = "r2"

    runs.between["first"] = between
    runs.start("first")
    runs.join()
    assert runs.ended == {"first": None, "second": None}
    assert runs.log == [(name, file) for name in ("first", "second") for file in runs.FILES]
    record = ac.read_green_record(store)
    assert record is not None and record["fingerprint"] == sources.key() and record["files"] == {RUNE: "r2"}
    (said,) = runs.said
    assert said.startswith(f"waiting for a full build (process {os.getpid()}, started at ")


@pytest.mark.parametrize("flag", [None, "--gates-only"])
def test_a_run_takes_the_lock_before_it_looks_at_the_sources_and_keeps_it_to_the_end(
    monkeypatch, tmp_path, flag
):
    """Every key a run takes, the one its failure handler settles with among them, is taken under the lock, and so is its last record."""
    _store, sources = _full_run_over(monkeypatch, tmp_path, {ALLOW: "a1"})
    held = []

    def look(what):
        with build_lock.lock_path(tmp_path).open("a") as other:
            try:
                fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)
                held.append((what, False))
            except BlockingIOError:
                held.append((what, True))

    monkeypatch.setattr(ac, "run_build_skip_fingerprint", lambda root=None: look("key") or sources.key())
    record = run_build_gates._record_cli_check
    monkeypatch.setattr(run_build_gates, "_record_cli_check", lambda *args: look("check") or record(*args))
    monkeypatch.setattr(run_build_exec, "run", lambda request, *, lock: _answered())
    if flag is None:
        run_build_gates.main([])
    else:
        monkeypatch.setattr(run_build_gates, "gates_only_base", lambda out_dir, inputs: "no build")
        with pytest.raises(SystemExit, match="no build"):
            run_build_gates.main([flag])
    assert {what for what, _held in held} == {"key", "check"} and all(under for _what, under in held)


def test_a_full_build_marks_the_green_before_its_first_write(monkeypatch, tmp_path):
    """A build killed after its first write leaves the prior green marked, so a gates-only rerun never stands on it over what the build left."""
    store, sources = _full_run_over(monkeypatch, tmp_path, {ALLOW: "a1"})
    sources.lines[ALLOW] = "a2"

    def killed(*args, **named):
        record = ac.read_green_record(store)
        assert green_record.artifacts_replaced(record)
        assert ac.gates_only_rerun(record, dict(sources.lines)) is None
        raise KeyboardInterrupt

    monkeypatch.setattr(run_build_exec, "run", killed)
    with pytest.raises(KeyboardInterrupt):
        run_build_gates.main([])
    assert green_record.artifacts_replaced(ac.read_green_record(store))


@pytest.mark.parametrize("cycle", [False, True])
@pytest.mark.parametrize(("moved", "stands"), [(ALLOW, True), (KERN, False)])
def test_a_red_full_build_leaves_the_green_usable_only_over_its_own_build_side_inputs(
    monkeypatch, tmp_path, cycle, moved, stands
):
    """A build is deterministic, so one that goes red with only gate-side inputs moved since the green wrote that green's files again, and the gates can rerun over them once the gate-side edit is fixed. With a kern block moved, the font on disk is the red build's."""
    store, sources = _full_run_over(monkeypatch, tmp_path, {ALLOW: "a1", KERN: "k1"}, pins=False)
    if cycle:
        monkeypatch.setenv(ct.CYCLE_RUN_ENV, "cafef00d1234")
    green = ac.read_green_record(store)
    sources.lines[moved] = "edited"
    with pytest.raises(SystemExit):
        run_build_gates.main([])
    record = ac.read_green_record(store)
    assert (record == green) is stands
    assert green_record.artifacts_replaced(record) is not stands
    sources.lines.update({ALLOW: "fixed", KERN: "k1"})
    assert (ac.gates_only_rerun(record, dict(sources.lines)) is not None) is stands


def test_a_red_full_build_that_may_have_read_an_edit_leaves_the_green_marked(monkeypatch, tmp_path):
    """Only a gate-side input had moved when the build began, but a kern edit landed while it ran, so the font it left may be the edit's and not the one the green vouches for."""
    store, sources = _full_run_over(monkeypatch, tmp_path, {ALLOW: "a1", KERN: "k1"}, pins=False)
    sources.lines[ALLOW] = "a2"
    stubbed = run_build_exec.run

    def run(*args, **named):
        sources.lines[KERN] = "k2"
        return stubbed(*args, **named)

    monkeypatch.setattr(run_build_exec, "run", run)
    with pytest.raises(SystemExit):
        run_build_gates.main([])
    assert green_record.artifacts_replaced(ac.read_green_record(store))


@pytest.mark.parametrize("raised", [False, True])
def test_a_red_full_build_whose_inputs_moved_leaves_the_green_over_the_sources_it_began_with(
    monkeypatch, tmp_path, raised
):
    """The build began over the green's own sources, and an edit landed while it ran, so its red, or the exception that ended it, may be the edit's. The green stays, marked once the build has begun to write."""
    store, sources = _full_run_over(monkeypatch, tmp_path, {KERN: "k1"}, pins=False)
    key = sources.key()

    def load_default_spec():
        sources.lines[KERN] = "k2"
        if raised:
            raise ValueError("half a rune file")

    monkeypatch.setattr(run_build, "load_default_spec", load_default_spec)
    with pytest.raises(ValueError if raised else SystemExit):
        run_build_gates.main([])
    record = ac.read_green_record(store)
    assert record is not None and record[("fingerprint" if raised else green_record.REPLACED_KEY)] == key


def test_a_run_that_raises_after_its_edit_is_put_back_leaves_the_green_over_the_sources_on_disk(
    monkeypatch, tmp_path
):
    """The run began over an edit and raised on it, and by then the sources were the green's again: the red is over the key the run began with, not over the one it finds when it stops."""
    store, sources = _full_run_over(monkeypatch, tmp_path, {KERN: "k1"})
    green = store.read_bytes()
    sources.lines[KERN] = "k2"

    def load_default_spec():
        sources.lines[KERN] = "k1"
        raise ValueError("half a rune file")

    monkeypatch.setattr(run_build, "load_default_spec", load_default_spec)
    with pytest.raises(ValueError):
        run_build_gates.main([])
    assert store.read_bytes() == green


def test_a_defect_gate_failure_clears_the_record(monkeypatch, tmp_path):
    store = tmp_path / "build-green.json"
    monkeypatch.setattr(cycle_paths, "BUILD_GREEN", store)
    monkeypatch.setattr(ac, "run_build_skip_fingerprint", lambda root=None: "fp-live")
    ac.record_green(store, "fp-live")
    _stub_full_run(monkeypatch, tmp_path, defect_errors=["qsAh: contact"])
    with pytest.raises(SystemExit):
        run_build_gates.main([])
    assert ac.read_green_record(store) is None


def test_a_failed_manual_pin_gate_clears_the_record(monkeypatch, tmp_path):
    store = tmp_path / "build-green.json"
    monkeypatch.setattr(cycle_paths, "BUILD_GREEN", store)
    monkeypatch.setattr(ac, "run_build_skip_fingerprint", lambda root=None: "fp-live")
    ac.record_green(store, "fp-live")
    _stub_full_run(monkeypatch, tmp_path, pins=False)
    with pytest.raises(SystemExit):
        run_build_gates.main([])
    assert ac.read_green_record(store) is None


def test_a_kern_inventory_that_fails_its_check_is_the_builds_red(monkeypatch, tmp_path):
    """The kern inventory's position check runs after the Manual-pin gate over what the build wrote (`run_build_gates.kern_inventory_check_failure`, handed the build's directory, its tables' stamp and the spec), and its failure ends the run with the check's own words on the `build` check line, no traceback, the green cleared and no Stage A record written."""
    store = tmp_path / "build-green.json"
    monkeypatch.setattr(cycle_paths, "BUILD_GREEN", store)
    monkeypatch.setattr(ac, "run_build_skip_fingerprint", lambda root=None: "fp-live")
    monkeypatch.setattr(run_build, "tables_inputs", lambda: "fp-tables")
    ac.record_green(store, "fp-live")
    _stub_full_run(monkeypatch, tmp_path)
    failure = (
        "1 kern inventory text(s) disagree with HarfBuzz on Senior-Regular.otf with kern off: texts[0] ·Pea"
    )
    asked = []
    monkeypatch.setattr(
        run_build_gates,
        "kern_inventory_check_failure",
        lambda out_dir, inputs, spec: asked.append((out_dir, inputs)) or failure,
    )
    with pytest.raises(SystemExit) as error:
        run_build_gates.main([])
    assert str(error.value) == failure
    assert asked == [(tmp_path, "fp-tables")]
    assert [(check["outcome"], check["failures"]) for check in _checks()] == [("red", [failure])]
    assert ac.read_green_record(store) is None
    assert fingerprint.read_stage_a(tmp_path) is None


# What each stage's red puts on the check line and exits with: a message that does not say what refused has its class's name before it.
REDS = [
    (_red("outgoing", "qsTea_qsOy: dropped", "LigatureOutgoingError"), "qsTea_qsOy: dropped"),
    (
        _red("replay", "the string replay found the tables incomplete: (qsPea)"),
        "the string replay found the tables incomplete: (qsPea)",
    ),
    (_red("witnesses", "1 rule(s)", "WitnessError"), "1 rule(s)"),
    (_red("shipped_order", "the shipped settlement order"), "the shipped settlement order"),
    (_red("glyph_chain", "a label of 64 bytes", "GlyphChainError"), "GlyphChainError: a label of 64 bytes"),
    (_red("glyph_chain", "&T", "KernInventoryRefusal"), "KernInventoryRefusal: &T"),
    (_red("glyph_chain", "E666:E652", "KernInventoryError"), "KernInventoryError: E666:E652"),
    (_red("glyph_chain", "a tag", "FontCompileError"), "FontCompileError: a tag"),
    (_red("glyph_chain", "GSUB", "ReadbackRunError"), "ReadbackRunError: GSUB"),
    (_red("glyph_chain", "3 read-back divergence(s)", "ReadbackError"), "3 read-back divergence(s)"),
    (_red("glyph_chain", "E-KERN: why", "KernError", (("E-KERN", "why"),)), "E-KERN: why"),
]


@pytest.mark.parametrize("cycle", [False, True])
@pytest.mark.parametrize(("red", "said"), REDS, ids=lambda value: getattr(value, "name", None))
def test_what_the_run_finds_is_a_red_build_with_its_message(monkeypatch, tmp_path, capsys, red, said, cycle):
    """A finding of any stage is an error of the sources: the run records it red on the `build` check line with its message and exits with it, with no traceback, and clears a green over the same content. A cycle's child reports the same words for the cycle to file (`artifact_cycle._reported_red`)."""
    store = tmp_path / "build-green.json"
    monkeypatch.setattr(cycle_paths, "BUILD_GREEN", store)
    monkeypatch.setattr(ac, "run_build_skip_fingerprint", lambda root=None: "fp-live")
    ac.record_green(store, "fp-live")
    if cycle:
        monkeypatch.setenv(ct.CYCLE_RUN_ENV, "cafef00d1234")
    _stub_full_run(monkeypatch, tmp_path, answer=_answered(red))
    with pytest.raises(SystemExit) as stopped:
        run_build_gates.main([])
    assert str(stopped.value) == said
    if cycle:
        reported = ac._reported_red(capsys.readouterr().out, "build")
        assert reported is not None and reported.failures == [said]
        assert ac.read_green_record(store) is not None
    else:
        assert [(check["outcome"], check["failures"]) for check in _checks()] == [("red", [said])]
        assert ac.read_green_record(store) is None


def _vouched(monkeypatch, tmp_path, **stubs):
    """A stubbed full run over a build whose green and Stage A record stand, with only the contact allow-list moved since, and the texts of the two."""
    store, sources = _full_run_over(monkeypatch, tmp_path, {ALLOW: "a1", KERN: "k1"}, **stubs)
    sources.lines[ALLOW] = "a2"
    stage_a = tmp_path / fingerprint.STAGE_A_FILENAME
    stage_a.write_text(json.dumps({"format": fingerprint.FORMAT, **STAGE_A}))
    return store, stage_a


def _raising(error):
    def run(request, *, lock):
        raise error

    return run


@pytest.mark.parametrize("cycle", [False, True])
@pytest.mark.parametrize("name", ["LigatureOutgoingError", None], ids=["finding", "failure"])
@pytest.mark.parametrize("marked", [False, True])
def test_a_run_that_changed_nothing_puts_back_what_vouches_for_the_build(
    monkeypatch, tmp_path, marked, name, cycle
):
    """An outgoing check that finds something, or does not run, answers that nothing under the directory changed, so the green and the Stage A record are what they were, byte for byte. A mark an earlier run left on the green is that run's and stays."""
    store, stage_a = _vouched(monkeypatch, tmp_path, answer=_answered(_red("outgoing", name=name)))
    if cycle:
        monkeypatch.setenv(ct.CYCLE_RUN_ENV, "cafef00d1234")
    if marked:
        green_record.mark_artifacts_replaced(store)
    before = ac.read_green_record(store), stage_a.read_bytes()
    with pytest.raises(run_build_exec.RunBuildError if name is None else SystemExit):
        run_build_gates.main([])
    assert (ac.read_green_record(store), stage_a.read_bytes()) == before


def test_a_record_that_cannot_be_put_back_hides_no_finding(monkeypatch, tmp_path, capsys):
    """On a full disk the run still ends with what the outgoing check found, and the green stays marked."""
    store, _stage_a = _vouched(monkeypatch, tmp_path, answer=_answered(_red("outgoing", "it is dropped")))

    def full(*_args, **_named):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(run_build.output_sink, "replace_output", full)
    with pytest.raises(SystemExit, match="it is dropped"):
        run_build_gates.main([])
    assert "could not be put back" in capsys.readouterr().out
    assert green_record.artifacts_replaced(ac.read_green_record(store))


@pytest.mark.parametrize(
    "red",
    [
        *(_red(stage) for stage in run_build_exec.STAGES[1:]),
        *(_red(stage, name=None) for stage in run_build_exec.STAGES[1:]),
    ],
    ids=lambda red: f"{red.stage}-{'found' if red.finding else 'failed'}",
)
def test_a_red_stage_leaves_nothing_that_vouches_for_the_build(monkeypatch, tmp_path, red):
    """Past the outgoing check a run that does not pass has removed summaries and may have replaced any file, so the mark stays, though only gate-side inputs had moved since the green, and there is no Stage A record and nothing to settle."""
    store, stage_a = _vouched(monkeypatch, tmp_path, answer=_answered(red))
    monkeypatch.setattr(table_build_exec, "settle", lambda *_args: pytest.fail("a red run was settled"))
    with pytest.raises(SystemExit if red.finding else run_build_exec.RunBuildError):
        run_build_gates.main([])
    assert green_record.artifacts_replaced(ac.read_green_record(store))
    assert not stage_a.exists()
    assert [check["outcome"] for check in _checks()] == ["red"]


@pytest.mark.parametrize("cycle", [False, True])
@pytest.mark.parametrize(
    "error",
    [
        run_build_exec.RunBuildError("the build binary exited 1 on run: a request it cannot use"),
        run_build_exec.RunBuildError("the build binary exited 101 on run: "),
        run_build_exec.RunBuildError("the build binary exited 143 on run: stopped by SIGTERM"),
        run_build_exec.RunBuildError("the build binary was killed by signal 9 on run: "),
        KeyboardInterrupt(),
    ],
    ids=["exit 1", "panic", "stopped", "killed", "interrupt"],
)
def test_a_run_with_no_answer_propagates_and_leaves_nothing_that_vouches(monkeypatch, tmp_path, error, cycle):
    """A run that gives no answer may have replaced any file, so the green stays marked and the Stage A record stays deleted, whatever the exit. It is no error of the sources: its exception propagates with its traceback, recorded red by `run_build_gates._recording_failure`, but for an interrupt, which files nothing."""
    store, stage_a = _vouched(monkeypatch, tmp_path)
    if cycle:
        monkeypatch.setenv(ct.CYCLE_RUN_ENV, "cafef00d1234")
    monkeypatch.setattr(run_build_exec, "run", _raising(error))
    monkeypatch.setattr(table_build_exec, "settle", lambda *_args: pytest.fail("an unanswered run settled"))
    with pytest.raises(type(error)):
        run_build_gates.main([])
    assert green_record.artifacts_replaced(ac.read_green_record(store))
    assert not stage_a.exists()
    filed = [] if cycle or isinstance(error, KeyboardInterrupt) else [[f"RunBuildError: {error}"]]
    assert [check["failures"] for check in _checks()] == filed


@pytest.mark.parametrize("gate", ["defects", "pins", "inventory"])
def test_a_red_of_the_callers_own_gates_takes_the_mark_back_and_settles_nothing(monkeypatch, tmp_path, gate):
    """Every stage passed and the build is deterministic, so over inputs that moved only on the gate side the files on disk are the green's again and its mark comes off. The Stage A record is written only by a run whose gates pass, and so is the table-reuse record."""
    stubs = {"defects": {"defect_errors": ["qsAh: contact"]}, "pins": {"pins": False}}.get(gate, {})
    store, stage_a = _vouched(monkeypatch, tmp_path, **stubs)
    if gate == "inventory":
        monkeypatch.setattr(run_build_gates, "kern_inventory_check_failure", lambda *_args: "a text differs")
    monkeypatch.setattr(table_build_exec, "settle", lambda *_args: pytest.fail("a red run was settled"))
    with pytest.raises(SystemExit):
        run_build_gates.main([])
    assert not green_record.artifacts_replaced(ac.read_green_record(store))
    assert not stage_a.exists()


@pytest.mark.parametrize("failed", [False, True])
def test_a_green_run_has_its_table_reuse_record_settled_under_the_key_as_it_is_now(
    monkeypatch, tmp_path, capsys, failed
):
    """The settle gets what the run answered and the key computed again, but for the dump's line, which is the run's own. One that fails warns and leaves the run green."""
    store = tmp_path / "build-green.json"
    monkeypatch.setattr(cycle_paths, "BUILD_GREEN", store)
    monkeypatch.setattr(ac, "run_build_skip_fingerprint", lambda root=None: "fp-live")
    _stub_full_run(monkeypatch, tmp_path, answer=_answered(pending={"files": {}}))
    monkeypatch.setattr(run_build, "memo_structure_stamp", lambda spec: "now")
    monkeypatch.setattr(
        run_build,
        "table_reuse_lines",
        lambda spec, configs, structure: {"spec": spec, "structure": structure},
    )
    settled = []

    def settle(directory, lines, pending):
        settled.append((directory, lines, pending))
        if failed:
            raise table_build_exec.TableBuildError("no room")

    monkeypatch.setattr(table_build_exec, "settle", settle)
    run_build_gates.main([])
    assert settled == [(tmp_path, {"spec": "dump", "structure": "now"}, {"files": {}})]
    assert ("table-reuse record was not written: no room" in capsys.readouterr().out) is failed
    record = ac.read_green_record(store)
    assert record is not None and record["fingerprint"] == "fp-live"


def test_a_manual_pin_summary_that_comes_out_the_same_is_left_in_place(monkeypatch, tmp_path):
    """A second run of the Manual-pin gate whose summary comes out the same leaves `manual_pins_summary.json` in place, keeping its inode and its modification time, here set long ago so that any write would move it."""
    monkeypatch.setattr(run_build_gates, "load_default_spec", lambda: None)
    monkeypatch.setattr(run_build_gates.manual_pins, "run_gate", lambda font, spec: None)
    monkeypatch.setattr(
        run_build_gates.manual_pins,
        "summarize",
        lambda report: {"pass": True, "disagreements": [], "pins_in_scope": 4, "replayed": 4},
    )
    summary = tmp_path / "manual_pins_summary.json"
    run_build_gates.run_manual_pin_gate(tmp_path)
    os.utime(summary, ns=(LONG_AGO_NS, LONG_AGO_NS))
    inode = summary.stat().st_ino
    run_build_gates.run_manual_pin_gate(tmp_path)
    assert (summary.stat().st_ino, summary.stat().st_mtime_ns) == (inode, LONG_AGO_NS)


def test_a_manual_pin_gate_with_nothing_in_scope_clears_the_record(monkeypatch, tmp_path):
    """`pass` is `not disagreements`, so a gate that replayed no pin reports a pass. run_build also requires pins in scope, so an empty replay fails the build."""
    store = tmp_path / "build-green.json"
    monkeypatch.setattr(cycle_paths, "BUILD_GREEN", store)
    monkeypatch.setattr(ac, "run_build_skip_fingerprint", lambda root=None: "fp-live")
    ac.record_green(store, "fp-live")
    _stub_full_run(monkeypatch, tmp_path, pins_in_scope=0)
    with pytest.raises(SystemExit) as error:
        run_build_gates.main([])
    assert "no pins in scope" in str(error.value)
    assert ac.read_green_record(store) is None


def test_a_bare_run_that_raises_before_its_handlers_files_the_exception_and_clears_a_matching_green(
    monkeypatch, tmp_path
):
    """A rune that does not load stops a bare run before `run_build.full_run` enters its handlers, since it loads the spec ahead of them. `main` still records the exception as a FAILED red naming it and clears the green over the same content before the exception propagates (`run_build_gates._recording_failure`)."""
    store = tmp_path / "build-green.json"
    monkeypatch.setattr(cycle_paths, "BUILD_GREEN", store)
    monkeypatch.setattr(ac, "run_build_skip_fingerprint", lambda root=None: "fp-live")
    ac.record_green(store, "fp-live")
    _stub_full_run(monkeypatch, tmp_path)

    def load_default_spec():
        raise KeyError("stance")

    monkeypatch.setattr(run_build, "load_default_spec", load_default_spec)
    with pytest.raises(KeyError):
        run_build_gates.main([])
    assert [(check["outcome"], check["status"], check["failures"]) for check in _checks()] == [
        ("red", "FAILED", ["KeyError: 'stance'"])
    ]
    assert ac.read_green_record(store) is None


def test_a_bare_run_over_an_allow_list_that_does_not_read_files_the_exception_and_clears_a_matching_green(
    monkeypatch, tmp_path
):
    """A contact allow-list entry with no signature raises KeyError as the build's request is written (`run_build.run_request`), before the build binary runs, and `run_build.full_run` handles no such error. `main` records it as a FAILED red naming it on the `build` check line and clears the green over the same content before it propagates with its traceback."""
    store = tmp_path / "build-green.json"
    monkeypatch.setattr(cycle_paths, "BUILD_GREEN", store)
    monkeypatch.setattr(ac, "run_build_skip_fingerprint", lambda root=None: "fp-live")
    ac.record_green(store, "fp-live")
    request = run_build.run_request
    _stub_full_run(monkeypatch, tmp_path)
    allow = tmp_path / "contact-allow.yaml"
    allow.write_text("- why: no signature\n")
    monkeypatch.setattr(run_build, "CONTACT_ALLOW_YAML", allow)
    monkeypatch.setattr(run_build, "load_default_spec", fixtures.mini_spec)
    monkeypatch.setattr(run_build, "run_request", request)
    monkeypatch.setattr(
        run_build_exec,
        "run",
        lambda request: pytest.fail("the build ran over an allow-list that does not read"),
    )
    with pytest.raises(KeyError):
        run_build_gates.main([])
    assert [
        (check["check"], check["outcome"], check["status"], check["failures"]) for check in _checks()
    ] == [("build", "red", "FAILED", ["KeyError: 'signature'"])]
    assert ac.read_green_record(store) is None


@pytest.mark.parametrize("stop", [None, SystemExit, ValueError])
def test_a_full_run_writes_the_stage_a_record_only_once_its_gates_pass(monkeypatch, tmp_path, stop):
    """A full run deletes the Stage A record immediately before its first write under engine/out/build, and writes it back after the Manual-pin gate, once the build gate passes. A run that stops at a red gate (here the Manual-pin gate) or on an exception from that gate may already have rewritten the tables and Senior-Regular.otf, so it leaves no record: a record from before it would match the sources again once an edit is reverted, and a corpus built by hand or the next cycle's skip would take that run's font for the one the record describes."""
    monkeypatch.setattr(cycle_paths, "BUILD_GREEN", tmp_path / "build-green.json")
    monkeypatch.setattr(ac, "run_build_skip_fingerprint", lambda root=None: "fp-live")
    _stub_full_run(monkeypatch, tmp_path)
    (tmp_path / fingerprint.STAGE_A_FILENAME).write_text(
        json.dumps({"format": fingerprint.FORMAT, **{name: "before" for name in STAGE_A}})
    )
    during_pins = []

    def run_manual_pin_gate(spec):
        during_pins.append(fingerprint.read_stage_a(tmp_path))
        if stop is ValueError:
            raise ValueError("the pin corpus did not parse")
        replayed = 3 if stop is SystemExit else 4
        return {"pass": True, "disagreements": [], "pins_in_scope": 4, "replayed": replayed}

    monkeypatch.setattr(run_build_gates, "run_manual_pin_gate", run_manual_pin_gate)
    if stop is None:
        run_build_gates.main([])
    else:
        with pytest.raises(stop):
            run_build_gates.main([])
    assert during_pins == [None]
    assert fingerprint.read_stage_a(tmp_path) == (STAGE_A if stop is None else None)


def test_an_edit_saved_while_the_runes_load_or_the_binary_compiles_is_not_recorded_as_built(
    monkeypatch, tmp_path
):
    """The spec may hold the rune as it was, and the binary the driver as it was, so the run is asked for under the digests from before either was read, and the key the tables are settled under, taken at the end, is another."""
    request_of = run_build.run_request
    _stub_full_run(monkeypatch, tmp_path)
    monkeypatch.setattr(cycle_paths, "BUILD_GREEN", tmp_path / "build-green.json")
    monkeypatch.setattr(ac, "run_build_skip_fingerprint", lambda root=None: "fp-live")
    monkeypatch.setattr(run_build, "run_request", request_of)
    on_disk = {"rune": "r1", "driver": "d1"}
    monkeypatch.setattr(run_build, "table_build_code_digest", lambda *_args: on_disk["driver"])
    monkeypatch.setattr(run_build.fingerprint, "rune_digests", lambda root: {"qsPea": on_disk["rune"]})
    monkeypatch.setattr(
        run_build, "load_default_spec", lambda: on_disk.update(rune="r2") or fixtures.mini_spec()
    )
    monkeypatch.setattr(table_build_exec, "ensure_built", lambda: on_disk.update(driver="d2"))
    asked, settled = [], []

    def run(request, *, lock):
        asked.append(request)
        return _answered(pending={"files": {}})

    monkeypatch.setattr(run_build_exec, "run", run)
    monkeypatch.setattr(
        table_build_exec, "settle", lambda out_dir, lines, pending: settled.append(lines) or False
    )
    run_build_gates.main([])
    (request,), (lines,) = asked, settled
    assert request["gates"]["runes"] == {"qsPea": "r1"}
    assert request["tables"]["reuse"]["lines"]["driver"] == "d1" and lines["driver"] == "d2"


@pytest.mark.parametrize("moved", [False, True])
def test_a_run_whose_key_moved_settles_no_tables(monkeypatch, tmp_path, moved):
    """The green is declined then, and so is the record the next build would reuse the tables on."""
    _store, sources = _full_run_over(
        monkeypatch, tmp_path, {RUNE: "r1"}, answer=_answered(pending={"files": {}})
    )
    monkeypatch.setattr(run_build, "table_reuse_lines", lambda *_args, **_named: {"spec": "dump"})
    monkeypatch.setattr(run_build, "memo_structure_stamp", lambda spec: "s")
    settled = []
    monkeypatch.setattr(table_build_exec, "settle", lambda *args: settled.append(args) or True)
    stubbed = run_build_exec.run

    def run(*args, **named):
        if moved:
            sources.lines[RUNE] = "r2"
        return stubbed(*args, **named)

    monkeypatch.setattr(run_build_exec, "run", run)
    run_build_gates.main([])
    assert len(settled) == (0 if moved else 1)


def test_the_stage_a_record_is_gone_before_the_run_starts(monkeypatch, tmp_path):
    """The run rewrites the tables and Senior-Regular.otf before it answers and may be killed at any point, so the record that vouches for them is deleted before it starts."""
    _store, stage_a = _vouched(monkeypatch, tmp_path)
    during_run = []

    def run(request, *, lock):
        during_run.append(stage_a.exists())
        raise KeyboardInterrupt

    monkeypatch.setattr(run_build_exec, "run", run)
    with pytest.raises(KeyboardInterrupt):
        run_build_gates.main([])
    assert during_run == [False]
    assert not stage_a.exists()


@pytest.mark.parametrize(
    ("argv", "refusal"),
    [
        ([], "rune that does not load"),
        (["--gates-only"], "stale stamp"),
    ],
)
def test_a_refusal_before_any_write_leaves_the_stage_a_record_byte_identical(
    monkeypatch, tmp_path, argv, refusal
):
    """A full run or a `--gates-only` pass that a check refuses, or that fails, before its first write (tables the runes have outgrown, a rune that does not load) leaves every artifact the Stage A record vouches for as it found them, so it leaves the record as it found it too. Deleting it would make the next cycle run the build and rebuild the corpus once the edit is fixed or reverted, though no artifact changed."""
    monkeypatch.setattr(cycle_paths, "BUILD_GREEN", tmp_path / "build-green.json")
    monkeypatch.setattr(ac, "run_build_skip_fingerprint", lambda root=None: "fp-live")
    _stub_full_run(monkeypatch, tmp_path)
    if refusal == "rune that does not load":

        def load_default_spec():
            raise KeyError("stance")

        monkeypatch.setattr(run_build, "load_default_spec", load_default_spec)
    else:
        monkeypatch.setattr(run_build, "tables_inputs", lambda: "fp")
        monkeypatch.setattr(run_build, "serialized_tables", lambda out_dir, inputs: None)
    record = tmp_path / fingerprint.STAGE_A_FILENAME
    record.write_text(json.dumps({"format": fingerprint.FORMAT, **{name: "before" for name in STAGE_A}}))
    before = record.read_bytes()
    with pytest.raises(KeyError if refusal == "rune that does not load" else SystemExit):
        run_build_gates.main(argv)
    assert record.read_bytes() == before


def test_conform_only_records_its_own_green(monkeypatch, tmp_path):
    store = tmp_path / "conform-green.json"
    monkeypatch.setattr(cycle_paths, "CONFORM_GREEN", store)
    monkeypatch.setattr(ac, "conform_skip_fingerprint", lambda root=None, max_length=4: "fp-conform")
    monkeypatch.setattr(ac, "conform_skip_files", lambda root=None, max_length=4: {})
    held: list[bool] = []

    def writes_now() -> bool:
        with build_lock.lock_path(cycle_paths.BUILD_OUT).open("a") as other:
            try:
                fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return False
        return True

    def swept(max_length, jobs):
        held.append(not writes_now())
        with build_lock.reading(cycle_paths.BUILD_OUT):
            return {"pass": True, "divergences": 0}

    monkeypatch.setattr(run_build_gates, "run_font_conformance", swept)
    run_build_gates.main(["--conform-only"])
    record = ac.read_green_record(store)
    assert record is not None
    assert record["fingerprint"] == "fp-conform"
    assert held == [True] and writes_now()


@pytest.mark.parametrize("passed", [True, False])
def test_a_conform_only_run_without_a_key_records_no_green(monkeypatch, tmp_path, capsys, passed):
    """A hand `--conform-only` over a build whose behavior-class sidecar does not read has no key to record a green under (`artifact_cycle.conform_skip_fingerprint` returns None, before the sweep and after it), so a passing sweep files its check line and records no green, saying why, and a failing one clears the green that is there."""
    store = tmp_path / "conform-green.json"
    monkeypatch.setattr(cycle_paths, "CONFORM_GREEN", store)
    monkeypatch.setattr(ac, "conform_skip_fingerprint", lambda root=None, max_length=4: None)
    monkeypatch.setattr(ac, "conform_skip_files", lambda root=None, max_length=4: None)
    summary = {"pass": passed, "divergences": 0 if passed else 3}
    monkeypatch.setattr(run_build_gates, "run_font_conformance", lambda max_length, jobs: summary)
    if passed:
        run_build_gates.main(["--conform-only"])
        assert not store.exists()
        captured = capsys.readouterr()
        assert "behavior_classes.json is missing or does not read" in captured.out + captured.err
    else:
        ac.record_green(store, "fp-conform")
        with pytest.raises(SystemExit, match="font conformance failed"):
            run_build_gates.main(["--conform-only"])
        assert not store.exists()
    assert [check["status"] for check in _checks()] == ["green" if passed else "FAILED"]


@pytest.mark.parametrize("reported_pass", [True, False])
def test_conform_only_divergences_fail_and_clear_a_matching_green(monkeypatch, tmp_path, reported_pass):
    store = tmp_path / "conform-green.json"
    monkeypatch.setattr(cycle_paths, "CONFORM_GREEN", store)
    monkeypatch.setattr(ac, "conform_skip_fingerprint", lambda root=None, max_length=4: "fp-conform")
    ac.record_green(store, "fp-conform")
    monkeypatch.setattr(
        run_build_gates,
        "run_font_conformance",
        lambda max_length, jobs: {"pass": reported_pass, "divergences": 3},
    )
    with pytest.raises(SystemExit):
        run_build_gates.main(["--conform-only"])
    assert ac.read_green_record(store) is None


@pytest.mark.parametrize("cycle", [False, True])
def test_a_conform_only_refusal_files_why_and_clears_a_matching_green_unless_a_cycle_owns_it(
    monkeypatch, tmp_path, capsys, cycle
):
    """A sweep over tables stamped from other sources than the ones on disk refuses before it sweeps anything. Run by hand, it records the refusal as a `REFUSED` check line and clears the conform green over the same content. A cycle's child prints that line instead, and gate:conform files it in place of the missing summary's reason."""
    store = tmp_path / "conform-green.json"
    monkeypatch.setattr(cycle_paths, "CONFORM_GREEN", store)
    monkeypatch.setattr(ac, "conform_skip_fingerprint", lambda root=None, max_length=4: "fp-conform")
    ac.record_green(store, "fp-conform")
    green = store.read_bytes()
    monkeypatch.setattr(run_build, "tables_inputs", lambda: "fp")
    monkeypatch.setattr(run_build_gates, "load_default_spec", lambda: object())
    monkeypatch.setattr(run_build, "serialized_tables", lambda out_dir, inputs: None)
    if cycle:
        monkeypatch.setenv(ct.CYCLE_RUN_ENV, "cafef00d1234")
    with pytest.raises(SystemExit, match="built from other sources than the ones on disk") as error:
        run_build_gates.main(["--conform-only"])
    reason = str(error.value)
    if not cycle:
        assert [(check["check"], check["status"], check["failures"]) for check in _checks()] == [
            ("conform", ct.REFUSED_STATUS, [reason])
        ]
        assert ac.read_green_record(store) is None
        return
    assert _checks() == []
    assert store.read_bytes() == green
    out = capsys.readouterr().out
    gate = ac._gate_conform_task(
        False,
        None,
        lambda name, argv, **kwargs: ac._StepResult(name, 1, out, reason, 0.0),
        ac._Emitter(),
        ac._ChildRegistry(),
        [],
    )
    assert (gate.outcome, gate.status, gate.failures) == ("red", ct.REFUSED_STATUS, [reason])


@pytest.mark.parametrize("cycle", [False, True])
def test_an_error_outside_the_conform_sweep_is_filed_and_clears_a_matching_green_unless_a_cycle_owns_it(
    monkeypatch, tmp_path, capsys, cycle
):
    """A rune that does not load stops `--conform-only` before its sweep. The exception propagates with its traceback once it is recorded as a FAILED red on the `conform` check line, with the conform green over the same content cleared; a cycle's child prints the line for the cycle to file and leaves the green."""
    store = tmp_path / "conform-green.json"
    monkeypatch.setattr(cycle_paths, "CONFORM_GREEN", store)
    monkeypatch.setattr(ac, "conform_skip_fingerprint", lambda root=None, max_length=4: "fp-conform")
    ac.record_green(store, "fp-conform")
    green = store.read_bytes()
    monkeypatch.setattr(run_build, "tables_inputs", lambda: "fp")

    def load():
        raise ValueError("qsNo.yaml: no such stance")

    monkeypatch.setattr(run_build_gates, "load_default_spec", load)
    if cycle:
        monkeypatch.setenv(ct.CYCLE_RUN_ENV, "cafef00d1234")
    with pytest.raises(ValueError, match="no such stance"):
        run_build_gates.main(["--conform-only"])
    reason = "ValueError: qsNo.yaml: no such stance"
    if not cycle:
        assert [(check["check"], check["status"], check["failures"]) for check in _checks()] == [
            ("conform", "FAILED", [reason])
        ]
        assert ac.read_green_record(store) is None
        return
    assert _checks() == []
    assert store.read_bytes() == green
    reported = ac._reported_red(capsys.readouterr().out, "conform")
    assert reported is not None and (reported.status, reported.failures) == ("FAILED", [reason])


@pytest.mark.parametrize("passed", [True, False])
@pytest.mark.parametrize("prior_key", [None, "fp-conform", "fp-other"])
def test_a_cycle_conform_child_publishes_no_checks_or_greens(monkeypatch, tmp_path, passed, prior_key):
    store = tmp_path / "conform-green.json"
    monkeypatch.setattr(cycle_paths, "CONFORM_GREEN", store)
    monkeypatch.setattr(ac, "conform_skip_fingerprint", lambda root=None, max_length=4: "fp-conform")
    monkeypatch.setattr(ac, "conform_skip_files", lambda root=None, max_length=4: {})
    if prior_key is not None:
        ac.record_green(store, prior_key)
    before = store.read_bytes() if store.exists() else None
    monkeypatch.setenv(ct.CYCLE_RUN_ENV, "cafef00d1234")
    monkeypatch.setattr(
        run_build_gates,
        "run_font_conformance",
        lambda max_length, jobs: {"pass": passed, "divergences": 0 if passed else 3},
    )
    if passed:
        run_build_gates.main(["--conform-only"])
    else:
        with pytest.raises(SystemExit, match="font conformance failed"):
            run_build_gates.main(["--conform-only"])
    assert (store.read_bytes() if store.exists() else None) == before
    assert _checks() == []


def test_conform_only_files_its_own_check(monkeypatch):
    """The sweep records its own check line, named `conform` as the cycle names gate:conform, with the status `evaluate_conform_gate` returns. A divergence records `FAILED`, the status the cycle summary prints."""
    monkeypatch.setattr(ac, "conform_skip_fingerprint", lambda root=None, max_length=4: "fp-conform")
    monkeypatch.setattr(ac, "conform_skip_files", lambda root=None, max_length=4: {})
    monkeypatch.setattr(
        run_build_gates, "run_font_conformance", lambda max_length, jobs: {"pass": True, "divergences": 0}
    )
    run_build_gates.main(["--conform-only"])
    assert [(check["check"], check["status"]) for check in _checks()] == [("conform", "green")]

    monkeypatch.setattr(
        run_build_gates, "run_font_conformance", lambda max_length, jobs: {"pass": False, "divergences": 3}
    )
    with pytest.raises(SystemExit):
        run_build_gates.main(["--conform-only"])
    assert [(check["check"], check["status"]) for check in _checks()][-1] == ("conform", "FAILED")


def test_the_conform_max_length_default_matches_the_cycle_driver(monkeypatch, tmp_path):
    """The maximum length is part of the conform green's key, so if run_build's default differed from the cycle driver's, an interactive sweep would record a green no cycle could match."""
    store = tmp_path / "conform-green.json"
    swept = []
    monkeypatch.setattr(cycle_paths, "CONFORM_GREEN", store)
    monkeypatch.setattr(ac, "conform_skip_fingerprint", lambda root=None, max_length=4: "fp-conform")
    monkeypatch.setattr(ac, "conform_skip_files", lambda root=None, max_length=4: {})

    def fake_sweep(max_length, jobs):
        swept.append(max_length)
        return {"pass": True, "divergences": 0}

    monkeypatch.setattr(run_build_gates, "run_font_conformance", fake_sweep)
    run_build_gates.main(["--conform-only"])
    assert swept == [ac.CONFORM_MAX_LENGTH_DEFAULT]


def test_a_hand_conform_only_run_defaults_to_the_conform_sweeps_budget(monkeypatch, tmp_path):
    """A hand `--conform-only` shares the machine with no corpus build and no make-test pool, so its default is `conform_job_budget(skip_gates=True, skip_corpus=True)`. A stated `--jobs`, including 1, overrides the default."""
    store = tmp_path / "conform-green.json"
    handed = []
    conform_jobs = ac.conform_job_budget(skip_gates=True, skip_corpus=True)
    monkeypatch.setattr(cycle_paths, "CONFORM_GREEN", store)
    monkeypatch.setattr(ac, "conform_skip_fingerprint", lambda root=None, max_length=4: "fp-conform")
    monkeypatch.setattr(ac, "conform_skip_files", lambda root=None, max_length=4: {})

    def fake_sweep(max_length, jobs):
        handed.append(jobs)
        return {"pass": True, "divergences": 0}

    monkeypatch.setattr(run_build_gates, "run_font_conformance", fake_sweep)
    run_build_gates.main(["--conform-only"])
    run_build_gates.main(["--conform-only", "--jobs", "1"])
    run_build_gates.main(["--conform-only", "--jobs", "4"])
    assert handed == [max(1, conform_jobs), 1, 4]


class TestTheConformanceSweep:
    """The per-edit conformance sweep runs in the binaries (`sweep_run_exec.conform_sweep`: the facts in `ams-build sweep-facts`, the units, the merges and the summary in `ams-sweep sweep-run`), which the packages' tests hold to what they find (engine/sweep-blood/sweep_unit_tests.blood and sweep_run_tests.blood). Here the driver is stubbed, so what is held is what crosses the boundary: what the gate hands the driver, the summary it returns, the `conform-sweep` pool record it writes from the driver's answer, its refusals before the driver runs, and how `main` records each way the run can end as a check line."""

    def _answer(self, summary: dict, width: int = 3) -> sweep_run_exec.Answer:
        return sweep_run_exec.Answer(
            summary=summary,
            sequences_by_config={config: 1 for config in conform.ACCEPTANCE_CONFIGS},
            results=[],
            peaks={config: 10 * (rank + 1) for rank, config in enumerate(conform.ACCEPTANCE_CONFIGS)},
            driver_peak={"footprint": 5, "resident": 10**9},
            units=75,
            width=width,
            targeted=None,
        )

    def _sweep(self, monkeypatch, tmp_path, answer=None, raised=None) -> list[tuple]:
        """Stub every build input and the driver: a stamp that matches, no spec, a kern assignment beside the font, and `sweep_run_exec.conform_sweep` recording what it is handed and returning `answer` (a passing one by default) or raising `raised`."""
        monkeypatch.setattr(run_build, "tables_inputs", lambda: "stamp")
        monkeypatch.setattr(run_build_gates, "load_default_spec", lambda: None)
        monkeypatch.setattr(run_build, "serialized_tables", lambda out_dir, inputs: {})
        (tmp_path / "kern-classes.json").write_text("{}")
        handed: list[tuple] = []

        def conform_sweep(spec, out_dir, max_length, jobs, inputs, kern_classes, summary_name, **kwargs):
            handed.append((out_dir, max_length, jobs, inputs, kern_classes, summary_name))
            if raised is not None:
                raise raised
            return answer or self._answer(
                {"sequences": 3, "shaping_runs": 9, "divergences": 0, "pass": True, "notes": []}
            )

        monkeypatch.setattr(run_build_gates.sweep_run_exec, "conform_sweep", conform_sweep)
        return handed

    def test_the_driver_is_handed_the_build_and_its_summary_is_what_the_gate_returns(
        self, monkeypatch, tmp_path
    ):
        """The gate hands the driver the build under `out_dir`, the per-edit maximum length, the width, the tables' stamp the facts must find on every head, and the kern assignment beside the font, and returns the driver's summary as it answered it, `pass` among it."""
        summary = {"sequences": 3, "shaping_runs": 9, "divergences": 2, "pass": False, "notes": ["mode"]}
        handed = self._sweep(monkeypatch, tmp_path, self._answer(summary))
        assert run_build_gates.run_font_conformance(out_dir=tmp_path, jobs=3) == summary
        assert handed == [
            (
                tmp_path,
                conform.SWEEP_MAX_LENGTH,
                3,
                "stamp",
                tmp_path / "kern-classes.json",
                "conform_summary.json",
            )
        ]

    def test_a_sweep_files_one_conform_sweep_pool_record_from_the_drivers_answer(self, monkeypatch, tmp_path):
        """A conformance sweep at the per-edit maximum length writes one record under a unit name `calibrate_budgets.UNITS` lists, at the width the driver ran, with each configuration's highest unit peak as the driver answered it and the driver's own resident peak as the controller's; a deeper sweep's units hold more windows, a different load, so it writes none."""
        self._sweep(
            monkeypatch,
            tmp_path,
            self._answer(
                {"sequences": 1, "shaping_runs": 1, "divergences": 0, "pass": True, "notes": []}, width=4
            ),
        )
        assert "conform-sweep" in {name for entry in cb.UNITS for name in entry.pool_units}
        run_build_gates.run_font_conformance(out_dir=tmp_path, jobs=4)
        (record,) = ct.load_pool_records(ct.JOURNAL)
        assert record["unit"] == "conform-sweep" and record["width"] == 4
        assert record["worker_peak_rss_bytes"] == {
            config: 10 * (rank + 1) for rank, config in enumerate(conform.ACCEPTANCE_CONFIGS)
        }
        assert record["controller_peak_rss_bytes"] == 10**9
        assert record["worker_reading"] == "footprint"
        run_build_gates.run_font_conformance(
            out_dir=tmp_path, max_length=conform.SWEEP_MAX_LENGTH + 1, jobs=4
        )
        assert len(ct.load_pool_records(ct.JOURNAL)) == 1

    def test_a_build_without_its_kern_assignment_is_refused_before_the_driver_runs(
        self, monkeypatch, tmp_path
    ):
        """The gate stops with its own message when the build left no kern assignment beside the font, before the facts are asked for."""
        handed = self._sweep(monkeypatch, tmp_path)
        (tmp_path / "kern-classes.json").unlink()
        with pytest.raises(
            SystemExit,
            match=r"kern-classes.json is missing or does not read \(.*\) — the sweep checks every shaped break",
        ):
            run_build_gates.run_font_conformance(out_dir=tmp_path, jobs=2)
        assert handed == []

    @pytest.mark.parametrize(
        ("raised", "status", "prefix"),
        [
            (
                sweep_facts_exec.SweepFactsRunError("Senior-Regular.otf: it has no glyph qsDay.full"),
                ct.REFUSED_STATUS,
                "the sweep's facts were refused: ",
            ),
            (
                sweep_binary.SweepRunError("unit 3 of 75 (ss06+ss07, swept whole): boom"),
                "FAILED",
                "the conformance sweep failed: ",
            ),
        ],
    )
    def test_a_refused_facts_or_a_failed_driver_records_a_red_check_without_a_traceback(
        self, monkeypatch, tmp_path, raised, status, prefix
    ):
        """A refusal of the facts records a refused red and a failed driver run (a unit that failed, a count that did not add up) a failed one, each a check line named `conform` carrying the binary's message, clearing a conform green over the same content, and each stops with that message as a `SystemExit`, as a refusal does, not a traceback."""
        store = tmp_path / "conform-green.json"
        monkeypatch.setattr(cycle_paths, "CONFORM_GREEN", store)
        monkeypatch.setattr(ac, "conform_skip_fingerprint", lambda root=None, max_length=4: "fp-conform")
        ac.record_green(store, "fp-conform")
        build = tmp_path / "build"
        build.mkdir()
        monkeypatch.setattr(run_build, "OUT_DIR", build)
        monkeypatch.setattr(
            run_build_gates.run_font_conformance, "__defaults__", (build, 4, 1, "conform_summary.json")
        )
        self._sweep(monkeypatch, build, raised=raised)
        with pytest.raises(SystemExit) as stopped:
            run_build_gates.main(["--conform-only"])
        message = f"{prefix}{raised}"
        assert stopped.value.code == message
        assert [(check["check"], check["status"], check["failures"]) for check in _checks()] == [
            ("conform", status, [message])
        ]
        assert ac.read_green_record(store) is None

    @pytest.mark.parametrize(
        ("fails", "status", "message"),
        [
            (
                "build-compile",
                ct.REFUSED_STATUS,
                "the sweep's facts were refused: the build binary did not build",
            ),
            ("build-start", ct.REFUSED_STATUS, "the sweep's facts were refused: no build binary"),
            ("facts-dump", ct.REFUSED_STATUS, "the sweep's facts were refused: disk full"),
            ("facts-scratch", ct.REFUSED_STATUS, "the sweep's facts were refused: disk full"),
            ("facts-request", ct.REFUSED_STATUS, "the sweep's facts were refused: disk full"),
            ("run-scratch", ct.REFUSED_STATUS, "the sweep's facts were refused: disk full"),
            ("sweep-compile", "FAILED", "the conformance sweep failed: the sweep binary did not build"),
            ("sweep-start", "FAILED", "the conformance sweep failed: the sweep binary did not start: denied"),
        ],
    )
    def test_a_binary_that_does_not_build_or_start_records_a_red_check_and_clears_a_matching_green(
        self, monkeypatch, tmp_path, fails, status, message
    ):
        """A program that does not compile, a binary that does not start and input for the facts that cannot be written (the spec's dump, a scratch directory, the request) are each raised by their runner as the error its other failures raise (`SweepFactsRunError`, `SweepRunError`), so the gate records its red check line, clears a green over the same content and stops with the message, not a traceback."""
        from engine.pipeline import build_exec, kernel_exec

        def raising(error):
            def call(*args, **kwargs):
                raise error

            return call

        store = tmp_path / "conform-green.json"
        monkeypatch.setattr(cycle_paths, "CONFORM_GREEN", store)
        monkeypatch.setattr(ac, "conform_skip_fingerprint", lambda root=None, max_length=4: "fp-conform")
        ac.record_green(store, "fp-conform")
        monkeypatch.setattr(run_build, "tables_inputs", lambda: "stamp")
        monkeypatch.setattr(run_build_gates, "load_default_spec", fixtures.mini_spec)
        monkeypatch.setattr(run_build, "serialized_tables", lambda out_dir, inputs: {})
        monkeypatch.setattr(kernel_exec, "_spec_dump", lambda spec: tmp_path / "spec.json")
        (tmp_path / "kern-classes.json").write_text("{}")
        monkeypatch.setattr(
            run_build_gates.run_font_conformance, "__defaults__", (tmp_path, 4, 1, "conform_summary.json")
        )
        monkeypatch.setattr(build_exec, "ensure_built", lambda: None)
        monkeypatch.setattr(sweep_binary, "ensure_built", lambda: None)
        monkeypatch.setattr(sweep_facts_exec, "request_document", lambda *args: {})
        monkeypatch.setattr(sweep_run_exec, "request_document", lambda *args, **fields: {})
        if fails == "build-compile":
            error = build_exec.CompileError("the build binary did not build")
            monkeypatch.setattr(build_exec, "ensure_built", raising(error))
        elif fails == "build-start":
            monkeypatch.setattr(build_exec, "spawn", raising(build_exec.RunError("no build binary")))
        elif fails == "facts-dump":
            monkeypatch.setattr(kernel_exec, "_spec_dump", raising(OSError("disk full")))
        elif fails in ("facts-scratch", "run-scratch"):
            directory = tempfile.TemporaryDirectory

            def scratch(*args, **kwargs):
                if bool(kwargs) == (fails == "run-scratch"):
                    raise OSError("disk full")
                return directory(*args, **kwargs)

            monkeypatch.setattr(tempfile, "TemporaryDirectory", scratch)
        elif fails == "facts-request":
            write_text = Path.write_text

            def written(path, *args, **kwargs):
                if path.name == "request.json":
                    raise OSError("disk full")
                return write_text(path, *args, **kwargs)

            monkeypatch.setattr(Path, "write_text", written)
        else:
            monkeypatch.setattr(sweep_facts_exec, "sweep_facts", lambda path, *rest: path)
            if fails == "sweep-compile":
                error = sweep_binary.SweepBuildError("the sweep binary did not build")
                monkeypatch.setattr(sweep_binary, "ensure_built", raising(error))
            else:
                monkeypatch.setattr(sweep_binary, "spawn", raising(PermissionError("denied")))
        with pytest.raises(SystemExit) as stopped:
            run_build_gates.main(["--conform-only"])
        assert stopped.value.code == message
        assert [(check["check"], check["status"], check["failures"]) for check in _checks()] == [
            ("conform", status, [message])
        ]
        assert ac.read_green_record(store) is None

    @pytest.mark.parametrize("passes", [True, False])
    def test_an_output_pipe_closed_once_the_sweep_has_run_is_a_recorded_red(
        self, monkeypatch, tmp_path, passes
    ):
        """The result is printed, evaluated and settled inside the recording scope, so a print that fails after the sweep leaves a red `conform` check line and clears the green over the same content, whatever the sweep found."""
        store = tmp_path / "conform-green.json"
        monkeypatch.setattr(cycle_paths, "CONFORM_GREEN", store)
        monkeypatch.setattr(ac, "conform_skip_fingerprint", lambda root=None, max_length=4: "fp-conform")
        monkeypatch.setattr(ac, "conform_skip_files", lambda root=None, max_length=4: {})
        ac.record_green(store, "fp-conform")
        build = tmp_path / "build"
        build.mkdir()
        monkeypatch.setattr(
            run_build_gates.run_font_conformance, "__defaults__", (build, 4, 1, "conform_summary.json")
        )
        summary = {"sequences": 1, "shaping_runs": 1, "divergences": 0, "pass": passes, "notes": []}
        self._sweep(monkeypatch, build, self._answer(summary))

        class Closed(io.StringIO):
            def write(self, text):
                if "[t] run_font_conformance" in text:
                    raise BrokenPipeError(32, "Broken pipe")
                return len(text)

        monkeypatch.setattr(run_build_gates.sys, "stdout", Closed())
        with pytest.raises(BrokenPipeError):
            run_build_gates.run_conform_only(4, 1, time.perf_counter())
        assert [(check["check"], check["status"], check["failures"]) for check in _checks()] == [
            ("conform", "FAILED", ["BrokenPipeError: [Errno 32] Broken pipe"])
        ]
        assert ac.read_green_record(store) is None

    def test_a_run_that_ends_cleanly_with_pass_false_is_red(self, monkeypatch, tmp_path):
        """The driver exits 0 for a run whose units diverged, so the gate reads the summary's `pass`, never the exit: a summary that says `pass` false is red even when it counts no divergence."""
        monkeypatch.setattr(ac, "conform_skip_fingerprint", lambda root=None, max_length=4: "fp-conform")
        monkeypatch.setattr(ac, "conform_skip_files", lambda root=None, max_length=4: {})
        build = tmp_path / "build"
        build.mkdir()
        monkeypatch.setattr(
            run_build_gates.run_font_conformance, "__defaults__", (build, 4, 1, "conform_summary.json")
        )
        self._sweep(
            monkeypatch,
            build,
            self._answer({"sequences": 1, "shaping_runs": 1, "divergences": 0, "pass": False, "notes": []}),
        )
        with pytest.raises(SystemExit, match="font conformance failed"):
            run_build_gates.main(["--conform-only"])
        assert [(check["check"], check["status"]) for check in _checks()] == [("conform", "FAILED")]


class TestGatesOnly:
    """`--gates-only` re-runs the defect gate and the Manual-pin replay over the build already on disk, without the stages that make the artifacts. It exits with an error on a stamp that no longer matches the runes and on a build that left no summary to rewrite the defect fields into. It records a green only when every input that moved since the last green build is gate-side, so a bless of the contact allow-list leaves the next cycle nothing to do, while a toolchain bump does not."""

    def _reuse(self, monkeypatch, tables):
        """Stubs the Stage A capture and the stamp check, which read live files under engine/out that a contracts-lane test may not read. Returns the stage log the ordering test reads."""
        ran: list[str] = []
        monkeypatch.setattr(
            run_build.fingerprint, "stage_a", lambda repo_root: ran.append("stage_a") or dict(STAGE_A)
        )
        monkeypatch.setattr(run_build, "tables_inputs", lambda: "fp")
        monkeypatch.setattr(run_build, "serialized_tables", lambda out_dir, inputs: tables)
        return ran

    def _summary(self, out_dir, **fields):
        """Writes the summary a completed build leaves, whose defect fields this pass rewrites."""
        (out_dir / "pipeline_summary.json").write_text(
            json.dumps({"gsub_rule_count": 7, "font": "Senior-Regular.otf", **fields}, indent=2) + "\n"
        )

    def _build(self, monkeypatch, tmp_path, ran, *, fields=None):
        """Stubs the build this pass reuses: the font and its glyph-facts sidecar beside the stamped tables, the join tables the defect gate reads beside the enumeration, and the build binary's glyph chain, whose summary carries the defect fields `fields` (none found when None), as the binary formats them. The chain is handed the tables under the pass's directory and their stamp."""
        (tmp_path / "Senior-Regular.otf").write_bytes(b"font")
        (tmp_path / glyph_facts.FILE_NAME).write_text("{}")
        monkeypatch.setattr(run_build, "OUT_DIR", tmp_path)
        monkeypatch.setattr(run_build_gates, "load_default_spec", lambda: object())
        monkeypatch.setattr(run_build.table_module, "read_join_tsv", lambda path: f"joins {path.name}")
        monkeypatch.setattr(run_build.build_exec, "ensure_built", lambda: ran.append("built"))

        def chain(spec, tables_dir, configs, inputs, **_rest):
            assert (tables_dir, inputs) == (tmp_path, "fp")
            ran.append("defects")
            return SimpleNamespace(
                chain=SimpleNamespace(summary={**CLEAN_DEFECTS, **(fields or {})}, resolution=RESOLUTION)
            )

        monkeypatch.setattr(run_build, "glyph_chain_alone", chain)

    def _green(self, monkeypatch, tmp_path, *, files=None, prior=None, prior_key="fp-prior"):
        """Stubs run_build's green record under tmp_path, the key this pass computes over its inputs, and the per-file map it compares with the one the last green build stored. Every path past `gates_only_base` computes that key, and outside a cycle so does a refusal before it, so a test that omits this hashes inputs under engine/out and fails on the lane guard instead of its own assertion."""
        store = tmp_path / "build-green.json"
        monkeypatch.setattr(cycle_paths, "BUILD_GREEN", store)
        monkeypatch.setattr(ac, "run_build_skip_fingerprint", lambda root=None: "fp-now")
        monkeypatch.setattr(ac, "run_build_skip_files", lambda root=None: dict(files or {}))
        if prior is not None:
            ac.record_green(store, prior_key, files=prior)
        return store

    def _gates(self, monkeypatch, ran, *, replayed=4, inventory=None):
        monkeypatch.setattr(
            run_build_gates,
            "run_manual_pin_gate",
            lambda out_dir, spec: ran.append("pins")
            or {"pass": True, "disagreements": [], "pins_in_scope": 4, "replayed": replayed},
        )
        monkeypatch.setattr(
            run_build_gates,
            "kern_inventory_check_failure",
            lambda out_dir, inputs, spec, facing: ran.append("inventory") or inventory,
        )

    def test_it_refuses_tables_the_runes_have_outgrown(self, monkeypatch, tmp_path):
        self._reuse(monkeypatch, None)
        self._green(monkeypatch, tmp_path)
        with pytest.raises(SystemExit) as error:
            run_build_gates.run_gates_only(out_dir=tmp_path)
        assert "it does not make one" in str(error.value)

    def test_it_refuses_a_missing_font(self, monkeypatch, tmp_path):
        self._reuse(monkeypatch, {})
        self._green(monkeypatch, tmp_path)
        with pytest.raises(SystemExit) as error:
            run_build_gates.run_gates_only(out_dir=tmp_path)
        assert "no compiled font" in str(error.value)

    @pytest.mark.parametrize("left_behind", [None, "{ not a summary", "[]"])
    def test_it_refuses_a_build_that_left_no_summary_to_rewrite(self, monkeypatch, tmp_path, left_behind):
        """The defect fields are rewritten into the build's own summary, so the pass exits with an error when the build left none or left something that is not a summary, and records the refusal. Otherwise it would write a summary no build produced and evaluate itself against it."""
        self._reuse(monkeypatch, {})
        self._green(monkeypatch, tmp_path)
        (tmp_path / "Senior-Regular.otf").write_bytes(b"font")
        (tmp_path / glyph_facts.FILE_NAME).write_text("{}")
        if left_behind is not None:
            (tmp_path / "pipeline_summary.json").write_text(left_behind)
        with pytest.raises(SystemExit) as error:
            run_build_gates.run_gates_only(out_dir=tmp_path)
        assert "no readable" in str(error.value)
        assert [(check["outcome"], check["status"]) for check in _checks()] == [("red", ct.REFUSED_STATUS)]

    def test_it_refuses_a_join_table_the_defect_gate_cannot_read(self, monkeypatch, tmp_path):
        """The defect gate reads the join tables beside the enumeration, so a matching stamp over a join table that will not parse means the build is only partly on disk. The pass exits with an error naming the file instead of a traceback from the gate."""
        ran = self._reuse(monkeypatch, {"ss06": "decision"})
        self._build(monkeypatch, tmp_path, ran)
        self._summary(tmp_path)
        self._green(monkeypatch, tmp_path)

        def refuse(path):
            raise OSError("truncated")

        monkeypatch.setattr(run_build.table_module, "read_join_tsv", refuse)
        with pytest.raises(SystemExit) as error:
            run_build_gates.run_gates_only(out_dir=tmp_path)
        assert "joins-ss06.tsv is missing or unreadable" in str(error.value)

    @pytest.mark.parametrize("asked", [False, True])
    def test_it_needs_the_join_table_of_every_set_from_a_build_that_makes_it(
        self, monkeypatch, tmp_path, asked
    ):
        """The defect gates of a build that makes the table `every-set` read its join table with the configurations', so such a build without it is only partly on disk. A build that makes no such table has none, and the pass runs over it."""
        monkeypatch.setattr(every_set, "ASKED", asked)
        ran = self._reuse(monkeypatch, {"default": "decision"})
        self._build(monkeypatch, tmp_path, ran)
        self._summary(tmp_path)

        def read(path):
            if path.name == "joins-every-set.tsv":
                raise OSError("absent")
            return f"joins {path.name}"

        monkeypatch.setattr(run_build.table_module, "read_join_tsv", read)
        base = run_build_gates.gates_only_base(tmp_path, "fp")
        if asked:
            assert isinstance(base, str) and "joins-every-set.tsv is missing or unreadable" in base
        else:
            assert isinstance(base, run_build_gates.GatesOnlyBase)
            assert base.tables == {"default": ("decision", "joins joins-default.tsv")}

    @pytest.mark.parametrize("missing", [None, "stamp", "font", "glyph-facts", "summary", "joins"])
    def test_the_cycle_plans_a_rerun_over_exactly_the_builds_this_pass_accepts(
        self, monkeypatch, tmp_path, missing
    ):
        """The cycle's plan and this pass share one check over the build on disk (`run_build_gates.gates_only_base`), so the cycle never plans a rerun this pass refuses over that build and then plans it again on every pass. The build here has no manual_pins_summary.json or Stage A record, because this pass writes those, so a rerun that went red before writing them is planned again instead of a table build."""
        ran = self._reuse(monkeypatch, None if missing == "stamp" else {"ss06": "decision"})
        self._build(monkeypatch, tmp_path, ran)
        self._summary(tmp_path)
        if missing == "font":
            (tmp_path / "Senior-Regular.otf").unlink()
        elif missing == "glyph-facts":
            (tmp_path / glyph_facts.FILE_NAME).unlink()
        elif missing == "summary":
            (tmp_path / "pipeline_summary.json").unlink()
        elif missing == "joins":

            def refuse(path):
                raise OSError("truncated")

            monkeypatch.setattr(run_build.table_module, "read_join_tsv", refuse)
        assert ac.gates_only_base_present() is (missing is None)
        self._green(monkeypatch, tmp_path)
        if missing is None:
            self._gates(monkeypatch, ran)
            run_build_gates.run_gates_only(out_dir=tmp_path)
        else:
            with pytest.raises(SystemExit):
                run_build_gates.run_gates_only(out_dir=tmp_path)

    def test_it_runs_the_defect_gate_then_the_pins(self, monkeypatch, tmp_path, capsys):
        """The defect gate runs first because its errors stop the pass before any pin is replayed, and the build binary it runs in is built before it (`build_exec.ensure_built`). The Stage A values are captured before anything else and checked again after the pin gate, where the record they go into is written."""
        ran = self._reuse(monkeypatch, {})
        self._build(monkeypatch, tmp_path, ran)
        self._summary(tmp_path)
        self._green(
            monkeypatch,
            tmp_path,
            files={"engine/contact-allow.yaml": "after"},
            prior={"engine/contact-allow.yaml": "before"},
        )
        self._gates(monkeypatch, ran)
        run_build_gates.main(["--gates-only"])
        assert ran == ["stage_a", "built", "defects", "pins", "inventory", "stage_a"]
        assert fingerprint.read_stage_a(tmp_path) == STAGE_A
        opened, closed = _phases(capsys.readouterr().out)
        assert opened == ["defect_gates", "run_manual_pin_gate", "kern_inventory_check"]
        assert set(opened) <= set(closed)

    def test_the_position_check_is_handed_the_facing_pairs_of_the_pass_s_own_chain(
        self, monkeypatch, tmp_path
    ):
        """The pass writes no inventory, so it holds the one on disk to the pairs its own glyph chain finds, named as the inventory names its sides."""
        ran = self._reuse(monkeypatch, {})
        self._build(monkeypatch, tmp_path, ran)
        self._summary(tmp_path)
        self._green(monkeypatch, tmp_path)
        self._gates(monkeypatch, ran)
        handed: list = []
        monkeypatch.setattr(
            run_build_gates,
            "kern_inventory_check_failure",
            lambda out_dir, inputs, spec, facing=None: handed.append(facing),
        )
        run_build_gates.run_gates_only(out_dir=tmp_path)
        assert handed == [[("qsNo[loop entry=none]", "qsTea")]]

    def test_a_gate_side_edit_saved_as_the_runes_load_earns_no_green(self, monkeypatch, tmp_path):
        """The key is taken before the pass reads anything it covers, so an edit saved while the runes load is a key that moved, and no green is recorded for it."""
        ran = self._reuse(monkeypatch, {})
        self._build(monkeypatch, tmp_path, ran)
        self._summary(tmp_path)
        store = self._green(monkeypatch, tmp_path)
        sources = _Sources(monkeypatch, **{ALLOW: "a1"})
        sources.record(store)
        green = store.read_bytes()
        sources.lines[ALLOW] = "a2"
        self._gates(monkeypatch, ran)
        monkeypatch.setattr(run_build_gates, "load_default_spec", lambda: sources.lines.update({ALLOW: "a3"}))
        run_build_gates.run_gates_only(out_dir=tmp_path)
        assert store.read_bytes() == green

    @pytest.mark.parametrize("stop", ["defects", "pins", "inventory"])
    def test_a_red_pass_whose_inputs_moved_leaves_the_green_it_began_over(self, monkeypatch, tmp_path, stop):
        ran = self._reuse(monkeypatch, {})
        self._build(monkeypatch, tmp_path, ran, fields=CONTACT_ERROR if stop == "defects" else None)
        self._summary(tmp_path)
        store = self._green(monkeypatch, tmp_path)
        sources = _Sources(monkeypatch, **{ALLOW: "a1"})
        sources.record(store)
        green = store.read_bytes()
        self._gates(
            monkeypatch,
            ran,
            replayed=0 if stop == "pins" else 4,
            inventory="1 kern inventory text(s) disagree" if stop == "inventory" else None,
        )
        monkeypatch.setattr(run_build_gates, "load_default_spec", lambda: sources.lines.update({ALLOW: "a2"}))
        with pytest.raises(SystemExit):
            run_build_gates.run_gates_only(out_dir=tmp_path)
        assert store.read_bytes() == green

    def test_a_marked_green_earns_no_green_and_no_stage_a_record(self, monkeypatch, tmp_path, capsys):
        """A run since the last green replaced that build's files, so the pass's gates pass over files no green vouches for: it says so and records neither."""
        ran = self._reuse(monkeypatch, {})
        self._build(monkeypatch, tmp_path, ran)
        self._summary(tmp_path)
        store = self._green(monkeypatch, tmp_path, files={ALLOW: "after"}, prior={ALLOW: "before"})
        green_record.mark_artifacts_replaced(store)
        marked = store.read_bytes()
        self._gates(monkeypatch, ran)
        run_build_gates.run_gates_only(out_dir=tmp_path)
        assert store.read_bytes() == marked
        assert fingerprint.read_stage_a(tmp_path) is None
        assert "replaced that build's files" in capsys.readouterr().out

    @pytest.mark.parametrize("cycle", [False, True])
    def test_a_refused_pass_files_why_and_clears_a_matching_green_unless_a_cycle_owns_it(
        self, monkeypatch, tmp_path, capsys, cycle
    ):
        """A refusal before any gate (here tables the runes have outgrown) exits with a message that names the problem, not a traceback. Run by hand, the pass records that message as a `REFUSED` red check line and clears the green over the same content, as the cycle does for a red child, so no later `--gates-only` pass stands on it. A cycle's child prints the same red on the `[check]` line the cycle files (`artifact_cycle._reported_red`) and leaves the journal and the green to the cycle."""
        ran = self._reuse(monkeypatch, None)
        self._build(monkeypatch, tmp_path, ran)
        self._summary(tmp_path)
        store = self._green(monkeypatch, tmp_path, prior={}, prior_key="fp-now")
        green = store.read_bytes()
        self._gates(monkeypatch, ran)
        if cycle:
            monkeypatch.setenv(ct.CYCLE_RUN_ENV, "cafef00d1234")
        with pytest.raises(SystemExit) as error:
            run_build_gates.main(["--gates-only"])
        reason = str(error.value)
        assert "--gates-only re-runs the gates over a build, it does not make one" in reason
        status = ct.REFUSED_STATUS
        if not cycle:
            assert [(check["outcome"], check["status"], check["failures"]) for check in _checks()] == [
                ("red", status, [reason])
            ]
            assert ac.read_green_record(store) is None
            return
        assert _checks() == []
        assert store.read_bytes() == green
        reported = ac._reported_red(capsys.readouterr().out, "build")
        assert reported is not None
        assert (reported.status, reported.failures) == (status, [reason])

    def test_a_binary_refusal_is_filed_with_its_message_and_writes_nothing(self, monkeypatch, tmp_path):
        """The build binary's refusal of a stage (`glyph_chain_exec.GlyphChainError`) stops the pass before its first write with the refusal's class and message, not a traceback, records it as a FAILED red and clears the green over the same content; the build's summary and Stage A record stay as they were."""
        ran = self._reuse(monkeypatch, {})
        self._build(monkeypatch, tmp_path, ran)

        def refuse(spec, tables_dir, configs, inputs, **_rest):
            raise run_build.glyph_chain_exec.GlyphChainError("cell label 'qsTea.x' exceeds 63 bytes")

        monkeypatch.setattr(run_build, "glyph_chain_alone", refuse)
        self._summary(tmp_path)
        summary = (tmp_path / "pipeline_summary.json").read_bytes()
        store = self._green(monkeypatch, tmp_path, prior={}, prior_key="fp-now")
        self._gates(monkeypatch, ran)
        with pytest.raises(SystemExit) as error:
            run_build_gates.main(["--gates-only"])
        reason = "GlyphChainError: cell label 'qsTea.x' exceeds 63 bytes"
        assert str(error.value) == reason
        assert [(check["outcome"], check["status"], check["failures"]) for check in _checks()] == [
            ("red", "FAILED", [reason])
        ]
        assert ac.read_green_record(store) is None
        assert (tmp_path / "pipeline_summary.json").read_bytes() == summary
        assert "pins" not in ran

    @pytest.mark.parametrize("cycle", [False, True])
    def test_an_exception_past_the_passs_handlers_is_filed_and_clears_a_matching_green_unless_a_cycle_owns_it(
        self, monkeypatch, tmp_path, capsys, cycle
    ):
        """A contact allow-list entry with no signature makes the defect gate raise KeyError as it reads the list (`defects.read_allow`, before the build binary runs), which no handler in the pass catches. `main` records it as a FAILED red naming the exception (`run_build_gates._recording_failure`) before it propagates with its traceback: by hand in the journal, clearing the green over the same content, and under a cycle on the `[check]` line the cycle files."""
        allow = tmp_path / "contact-allow.yaml"
        allow.write_text("- why: no signature\n")
        monkeypatch.setattr(run_build, "CONTACT_ALLOW_YAML", allow)
        glyph_chain_alone = run_build.glyph_chain_alone
        ran = self._reuse(monkeypatch, {})
        self._build(monkeypatch, tmp_path, ran)
        monkeypatch.setattr(run_build, "glyph_chain_alone", glyph_chain_alone)
        monkeypatch.setattr(
            run_build.glyph_chain_exec,
            "run",
            lambda spec, request: pytest.fail("the build binary ran over an allow-list that does not read"),
        )
        self._summary(tmp_path)
        store = self._green(monkeypatch, tmp_path, prior={}, prior_key="fp-now")
        green = store.read_bytes()
        if cycle:
            monkeypatch.setenv(ct.CYCLE_RUN_ENV, "cafef00d1234")
        with pytest.raises(KeyError):
            run_build_gates.main(["--gates-only"])
        red = ("FAILED", ["KeyError: 'signature'"])
        if not cycle:
            assert [(check["outcome"], check["status"], check["failures"]) for check in _checks()] == [
                ("red", *red)
            ]
            assert ac.read_green_record(store) is None
            return
        assert _checks() == []
        assert store.read_bytes() == green
        reported = ac._reported_red(capsys.readouterr().out, "build")
        assert reported is not None
        assert (reported.status, reported.failures) == red

    def test_it_rewrites_only_the_defect_fields_of_the_builds_summary(self, monkeypatch, tmp_path):
        """The defect gate writes its result into the summary the build left, so the evaluator reads this pass's defect result, not the one from before the bless. The rest of the summary belongs to the build and is left as it was, since this pass compiles no font and counts no GSUB rule. A second pass whose defect fields come out the same leaves the file in place, keeping its inode and its modification time, here set long ago so that any write would move it."""
        fields = {
            **CLEAN_DEFECTS,
            "defect_flags": ["W-CONTACT qsAh~qsBay: grazes"],
            "unused_records": ["qsAh", "qsZoo"],
            "waiting_on_absent_family": ["qsNo"],
            "unmatched_allows": ["contact:qsAh:qsBay:y1"],
            "notes": ["blessed one signature"],
        }
        ran = self._reuse(monkeypatch, {})
        self._build(monkeypatch, tmp_path, ran, fields=fields)
        self._summary(
            tmp_path,
            settled_cell_glyphs=12,
            defect_errors=["E-CONTACT qsAh~qsBay: ink collision"],
            notes=["what the build said"],
        )
        self._green(monkeypatch, tmp_path)
        self._gates(monkeypatch, ran)
        run_build_gates.run_gates_only(out_dir=tmp_path)
        assert json.loads((tmp_path / "pipeline_summary.json").read_text()) == {
            "gsub_rule_count": 7,
            "font": "Senior-Regular.otf",
            "settled_cell_glyphs": 12,
            "defect_errors": [],
            "notes": ["blessed one signature"],
            "defect_flags": ["W-CONTACT qsAh~qsBay: grazes"],
            "unused_records": ["qsAh", "qsZoo"],
            "waiting_on_absent_family": ["qsNo"],
            "unmatched_allows": ["contact:qsAh:qsBay:y1"],
        }
        summary = tmp_path / "pipeline_summary.json"
        os.utime(summary, ns=(LONG_AGO_NS, LONG_AGO_NS))
        inode = summary.stat().st_ino
        run_build_gates.run_gates_only(out_dir=tmp_path)
        assert (summary.stat().st_ino, summary.stat().st_mtime_ns) == (inode, LONG_AGO_NS)

    def test_a_kern_inventory_that_fails_its_check_exits_red_after_the_pins(self, monkeypatch, tmp_path):
        """The pass runs the kern inventory's position check after the Manual-pin gate, over the build on disk and the stamp its tables carry; a failure is a red `build` check line in the check's own words, clears the green its key matches and writes no Stage A record."""
        ran = self._reuse(monkeypatch, {})
        self._build(monkeypatch, tmp_path, ran)
        self._summary(tmp_path)
        store = self._green(monkeypatch, tmp_path, prior={}, prior_key="fp-now")
        failure = "no kern inventory at kern-inventory.json to check against the font"
        self._gates(monkeypatch, ran, inventory=failure)
        with pytest.raises(SystemExit) as error:
            run_build_gates.run_gates_only(out_dir=tmp_path)
        assert str(error.value) == failure
        assert ran[-2:] == ["pins", "inventory"]
        assert [(check["outcome"], check["failures"]) for check in _checks()] == [("red", [failure])]
        assert ac.read_green_record(store) is None
        assert fingerprint.read_stage_a(tmp_path) is None

    def test_a_defect_error_exits_red_before_the_pin_gate_and_clears_the_green(self, monkeypatch, tmp_path):
        """A bless that does not cover a contact fails here under the defect gate with the failure the cycle files for a full build that stopped there (`artifact_cycle._defect_gate_failure`), which names the first error, and stops the pass before any pin is replayed. The pass clears the green its key matches, because the failure contradicts it."""
        ran = self._reuse(monkeypatch, {})
        self._build(monkeypatch, tmp_path, ran, fields=CONTACT_ERROR)
        self._summary(tmp_path)
        store = self._green(monkeypatch, tmp_path, prior={}, prior_key="fp-now")
        monkeypatch.setattr(
            run_build_gates,
            "run_manual_pin_gate",
            lambda **kwargs: pytest.fail("the pin gate ran behind a defect error"),
        )
        with pytest.raises(SystemExit) as error:
            run_build_gates.run_gates_only(out_dir=tmp_path)
        failure = "1 defect-gate error(s): E-CONTACT qsAh~qsBay: ink collision"
        assert str(error.value) == f"{failure}; see pipeline_summary.json"
        assert ac.read_green_record(store) is None
        checks = _checks()
        assert len(checks) == 1
        assert checks[0]["outcome"] == "red"
        assert checks[0]["failures"] == [failure]
        assert json.loads((tmp_path / "pipeline_summary.json").read_text())["defect_errors"] == [
            "E-CONTACT qsAh~qsBay: ink collision"
        ]

    def test_a_gate_side_diff_records_the_green_the_next_cycle_skips_on(self, monkeypatch, tmp_path):
        """The prior green shows that a completed build over every build-side input its key names passed, the stamp shows the tables on disk were stamped from the current sources, and this pass re-runs the gates the changed inputs feed. Together these let the pass record a green over the new inputs, so the cycle after a contact allow-list bless skips run_build. The two checks are necessary conditions for the tables and Senior-Regular.otf on disk to be the green build's, not sufficient ones (`run_build_gates.run_gates_only` names the gaps). Of the runs behind the pass, only the prior green vouches for the build it stands on: a failed run never vouches for the artifacts it left."""
        ran = self._reuse(monkeypatch, {})
        self._build(monkeypatch, tmp_path, ran)
        self._summary(tmp_path)
        current = {"engine/contact-allow.yaml": "after", "uv.lock": "pinned"}
        store = self._green(
            monkeypatch,
            tmp_path,
            files=current,
            prior={"engine/contact-allow.yaml": "before", "uv.lock": "pinned"},
        )
        self._gates(monkeypatch, ran)
        run_build_gates.run_gates_only(out_dir=tmp_path)
        record = ac.read_green_record(store)
        assert record is not None
        assert record["fingerprint"] == "fp-now"
        assert record["files"] == current

    @pytest.mark.parametrize("replayed", [4, 3])
    @pytest.mark.parametrize("prior_key", ["fp-now", "fp-other"])
    def test_a_cycle_gates_only_child_publishes_no_checks_or_greens(
        self, monkeypatch, tmp_path, replayed, prior_key
    ):
        """The child still checks the reused build and gate-side eligibility, while the cycle owns publication and invalidation. Even an eligible green leaves the prior record byte-identical, and a red leaves a matching record for the parent to clear."""
        ran = self._reuse(monkeypatch, {})
        self._build(monkeypatch, tmp_path, ran)
        self._summary(tmp_path)
        store = self._green(
            monkeypatch,
            tmp_path,
            files={"engine/contact-allow.yaml": "after", "uv.lock": "pinned"},
            prior={"engine/contact-allow.yaml": "before", "uv.lock": "pinned"},
            prior_key=prior_key,
        )
        before = store.read_bytes()
        self._gates(monkeypatch, ran, replayed=replayed)
        monkeypatch.setenv(ct.CYCLE_RUN_ENV, "cafef00d1234")
        if replayed < 4:
            with pytest.raises(SystemExit, match="replayed 3 of 4 pins"):
                run_build_gates.main(["--gates-only"])
        else:
            run_build_gates.main(["--gates-only"])
        assert store.read_bytes() == before
        assert _checks() == []

    def test_no_prior_green_records_nothing_and_says_why(self, monkeypatch, tmp_path, capsys):
        """A green here is a claim about artifacts this pass did not build, and without a prior green nothing shows that a completed build over every build-side input passed, and a failed run never vouches for the artifacts it left. The pass still runs and records its check line, which reports only how this invocation came out and does not let a later pass skip work. For the same reason it writes no Stage A record, which a corpus build would copy as the inputs of artifacts nothing green vouches for."""
        ran = self._reuse(monkeypatch, {})
        self._build(monkeypatch, tmp_path, ran)
        self._summary(tmp_path)
        store = self._green(monkeypatch, tmp_path, files={"uv.lock": "pinned"})
        self._gates(monkeypatch, ran)
        run_build_gates.run_gates_only(out_dir=tmp_path)
        assert not store.exists()
        assert "there is no prior green build for this pass to stand on" in capsys.readouterr().out
        assert [check["outcome"] for check in _checks()] == ["green"]
        assert fingerprint.read_stage_a(tmp_path) is None

    @pytest.mark.parametrize("build_side", ["uv.lock", "glyph_data/runes/qsWay.yaml"])
    def test_a_build_side_input_among_the_moved_records_nothing_and_names_it(
        self, monkeypatch, tmp_path, capsys, build_side
    ):
        """A build-side input that moved since the last green keeps the pass from recording one, and from writing the Stage A record. uv.lock is outside the tables' stamp and pins fontTools and uharfbuzz, so a bump there can change the compiled font's bytes and how HarfBuzz shapes them, and a font built by another toolchain must not be reused. A rune is inside the stamp, so tables stamped with the moved rune come from a build over it that left no green, such as one that went red at a gate, and a failed run never vouches for the artifacts it left. The printed line names the input and holds in both cases, so it is clear without a diff that a full build is needed."""
        ran = self._reuse(monkeypatch, {})
        self._build(monkeypatch, tmp_path, ran)
        self._summary(tmp_path)
        store = self._green(
            monkeypatch,
            tmp_path,
            files={build_side: "after", "engine/contact-allow.yaml": "after"},
            prior={build_side: "before", "engine/contact-allow.yaml": "before"},
        )
        self._gates(monkeypatch, ran)
        run_build_gates.run_gates_only(out_dir=tmp_path)
        assert (
            "run_build: green, but this pass recorded no green — these build-side inputs moved since the last green build, and a failed run never vouches for the artifacts it left, so only a full build can record a green over them: "
            + build_side
            in capsys.readouterr().out
        )
        record = ac.read_green_record(store)
        assert record is not None
        assert record["fingerprint"] == "fp-prior"
        assert fingerprint.read_stage_a(tmp_path) is None

    def test_inputs_that_never_moved_leave_the_standing_green_where_it_is(
        self, monkeypatch, tmp_path, capsys
    ):
        """When nothing has changed, the existing green already covers these inputs, so the pass leaves it alone instead of rewriting it with a later time, and writes the Stage A record back over it."""
        ran = self._reuse(monkeypatch, {})
        self._build(monkeypatch, tmp_path, ran)
        self._summary(tmp_path)
        standing = {"engine/contact-allow.yaml": "unchanged"}
        store = self._green(monkeypatch, tmp_path, files=standing, prior=standing)
        self._gates(monkeypatch, ran)
        run_build_gates.run_gates_only(out_dir=tmp_path)
        assert "nothing has moved since the last green build" in capsys.readouterr().out
        record = ac.read_green_record(store)
        assert record is not None
        assert record["fingerprint"] == "fp-prior"
        assert fingerprint.read_stage_a(tmp_path) == STAGE_A

    def test_it_files_the_gates_only_reruns_result(self, monkeypatch, tmp_path):
        """The pass takes its result from the same evaluator the cycle uses, records that result as a check line with no `run` field, and exits accordingly."""
        ran = self._reuse(monkeypatch, {})
        self._build(monkeypatch, tmp_path, ran)
        self._summary(tmp_path)
        self._green(monkeypatch, tmp_path)
        self._gates(monkeypatch, ran)
        run_build_gates.main(["--gates-only"])
        checks = _checks()
        assert len(checks) == 1
        assert checks[0]["check"] == "build"
        assert checks[0]["outcome"] == "green"
        assert "run" not in checks[0]

    def test_a_pin_gate_that_refuses_the_build_files_a_red_and_clears_the_green(self, monkeypatch, tmp_path):
        """A Manual-pin gate that replays only 3 of the 4 pins in scope fails the pass, which records a red check line carrying its message and clears the green its key matches. Leaving that green would let the next cycle skip run_build on a build the pin gate failed."""
        ran = self._reuse(monkeypatch, {})
        self._build(monkeypatch, tmp_path, ran)
        self._summary(tmp_path)
        store = self._green(monkeypatch, tmp_path, prior={}, prior_key="fp-now")
        self._gates(monkeypatch, ran, replayed=3)
        with pytest.raises(SystemExit):
            run_build_gates.main(["--gates-only"])
        assert ac.read_green_record(store) is None
        checks = _checks()
        assert len(checks) == 1
        assert checks[0]["outcome"] == "red"
        assert "replayed 3 of 4 pins" in checks[0]["failures"][0]

    def test_a_vacuous_pin_gate_exits_with_its_message(self, monkeypatch, tmp_path):
        ran = self._reuse(monkeypatch, {})
        self._build(monkeypatch, tmp_path, ran)
        self._summary(tmp_path)
        self._green(monkeypatch, tmp_path)
        self._gates(monkeypatch, ran, replayed=3)
        with pytest.raises(SystemExit) as error:
            run_build_gates.run_gates_only(out_dir=tmp_path)
        assert "replayed 3 of 4 pins" in str(error.value)

    @pytest.mark.parametrize(
        ("stop", "raised"),
        [
            ("defect", SystemExit),
            ("pins", SystemExit),
            ("error", ValueError),
            ("interrupt", KeyboardInterrupt),
        ],
    )
    def test_a_pass_that_stops_before_its_gates_pass_leaves_no_stage_a_record(
        self, monkeypatch, tmp_path, stop, raised
    ):
        """After a contact allow-list edit, a pass that stops at a red defect or Manual-pin gate, on an exception from the pin gate, or at Ctrl-C in it leaves the previous green, which is for other inputs. It leaves no Stage A record beside the summaries it rewrote, neither the previous pass's nor one for the edited sources, so the next cycle does not skip over them (`artifact_cycle.stage_a_current`) until a pass whose gates pass writes the record."""
        out = tmp_path / "engine" / "out" / "build"
        out.mkdir(parents=True)
        (out / fingerprint.STAGE_A_FILENAME).write_text(
            json.dumps({"format": fingerprint.FORMAT, **{name: "before" for name in STAGE_A}})
        )
        ran = self._reuse(monkeypatch, {})
        self._build(monkeypatch, out, ran, fields=CONTACT_ERROR if stop == "defect" else None)
        self._summary(out)
        store = self._green(
            monkeypatch,
            tmp_path,
            files={"engine/contact-allow.yaml": "after"},
            prior={"engine/contact-allow.yaml": "before"},
        )
        green = store.read_bytes()
        self._gates(monkeypatch, ran, replayed=3 if stop == "pins" else 4)
        if raised is not SystemExit:

            def run_manual_pin_gate(out_dir, spec):
                raise raised("the pin gate stopped")

            monkeypatch.setattr(run_build_gates, "run_manual_pin_gate", run_manual_pin_gate)
        with pytest.raises(raised):
            run_build_gates.run_gates_only(out_dir=out)
        assert fingerprint.read_stage_a(out) is None
        assert store.read_bytes() == green

    def test_the_stage_a_record_is_gone_when_the_pass_first_writes_its_summary(self, monkeypatch, tmp_path):
        """The pass's first write under engine/out/build is the defect fields of pipeline_summary.json, so the Stage A record is already gone when that write starts, and a pass stopped in it or just after it (a Ctrl-C, a full disk) leaves no record to vouch for what it rewrote."""
        ran = self._reuse(monkeypatch, {})
        self._build(monkeypatch, tmp_path, ran)
        self._summary(tmp_path)
        self._green(monkeypatch, tmp_path)
        self._gates(monkeypatch, ran)
        (tmp_path / fingerprint.STAGE_A_FILENAME).write_text(
            json.dumps({"format": fingerprint.FORMAT, **{name: "before" for name in STAGE_A}})
        )
        summary = tmp_path / "pipeline_summary.json"
        write_bytes = Path.write_bytes
        at_summary_write = []

        def watched(path, *args, **kwargs):
            if path == summary:
                at_summary_write.append(fingerprint.read_stage_a(tmp_path))
            return write_bytes(path, *args, **kwargs)

        monkeypatch.setattr(Path, "write_bytes", watched)
        run_build_gates.run_gates_only(out_dir=tmp_path)
        assert at_summary_write == [None]

    def test_a_stage_a_input_edited_while_the_pass_ran_leaves_no_stage_a_record(
        self, monkeypatch, tmp_path, capsys
    ):
        """An edit to a Stage A input after the pass captured its values may have reached the gate summaries, so a record of the captured values could match the sources again once the edit is reverted, beside summaries of the edit. The pass warns and writes no record, though its gates passed."""
        ran = self._reuse(monkeypatch, {})
        self._build(monkeypatch, tmp_path, ran)
        self._summary(tmp_path)
        self._green(
            monkeypatch,
            tmp_path,
            files={"engine/contact-allow.yaml": "after"},
            prior={"engine/contact-allow.yaml": "before"},
        )
        self._gates(monkeypatch, ran)
        values = iter([STAGE_A, {**STAGE_A, "data": "edited"}])
        monkeypatch.setattr(run_build.fingerprint, "stage_a", lambda repo_root: dict(next(values)))
        run_build_gates.run_gates_only(out_dir=tmp_path)
        assert fingerprint.read_stage_a(tmp_path) is None
        assert "Stage A record not written" in capsys.readouterr().out


class TestKernOnly:
    """`--kern-only` recompiles the font over the build on disk after an edit that moved only kern blocks. It stands on a Stage A record that matches the sources, which it carries forward and never writes, and it runs the glyph chain beside engine/out/build, replacing the build's files only once read-back and the kern inventory's position check have passed."""

    def _world(self, monkeypatch, tmp_path, *, stage_a=True):
        """A build under `tmp_path / "build"`: a font, the two summaries, and a Stage A record matching the sources when `stage_a` is set. The green before the kern edit is recorded, and the sources now differ from it in one kern line."""
        out = tmp_path / "build"
        out.mkdir()
        monkeypatch.setattr(run_build, "OUT_DIR", out)
        monkeypatch.setattr(run_build.fingerprint, "stage_a", lambda repo_root: dict(STAGE_A))
        if stage_a:
            fingerprint.write_stage_a(out, STAGE_A)
        files = {name: out / f"{name}_summary.json" for name in cycle_paths.BUILD_SUMMARY_FILES}
        monkeypatch.setattr(cycle_paths, "BUILD_SUMMARY_FILES", files)
        (out / "Senior-Regular.otf").write_bytes(b"old font")
        (out / "kern-classes.json").write_text("old classes\n")
        files["pipeline"].write_text(
            json.dumps({"defect_errors": [], "font": str(out / "Senior-Regular.otf")}) + "\n"
        )
        files["manual_pins"].write_text(json.dumps({"pass": True, "pins_in_scope": 4, "replayed": 4}))
        monkeypatch.setattr(run_build, "tables_inputs", lambda: "fp")
        monkeypatch.setattr(
            run_build_gates,
            "gates_only_base",
            lambda out_dir, inputs: run_build_gates.GatesOnlyBase(tables={}, pipeline_summary={}),
        )
        monkeypatch.setattr(run_build, "load_default_spec", lambda: object())
        monkeypatch.setattr(run_build, "head_commit", lambda: None)
        monkeypatch.setattr(
            run_build_gates, "kern_inventory_check_failure", lambda out_dir, inputs, spec: None
        )
        monkeypatch.setattr(run_build.build_exec, "ensure_built", lambda: None)
        store = tmp_path / "build-green.json"
        monkeypatch.setattr(cycle_paths, "BUILD_GREEN", store)
        monkeypatch.setattr(ac, "run_build_skip_fingerprint", lambda root=None: "fp-now")
        monkeypatch.setattr(
            ac, "run_build_skip_files", lambda root=None: {"glyph_data/runes/qsNo.yaml#kern": "k2"}
        )
        ac.record_green(store, "fp-prior", files={"glyph_data/runes/qsNo.yaml#kern": "k1"})
        return out, files, store

    def _chain(self, monkeypatch, ran, *, error=None):
        """Stubs the glyph chain: it writes a new font, kern assignment and summary into the directory it is handed, then raises `error` when one is given, as a kern error or a read-back divergence would after the compile. The pass hands it the tables' stamp and the build's directory as the one the build binary reads the tables from, and asks for the kern inventory and no shipped order."""

        def chain(spec, tables, out_dir, commit, inputs, *, tables_dir=None, inventory=False, ship=None):
            ran.append(out_dir)
            assert (inputs, tables_dir, inventory, ship) == ("fp", run_build.OUT_DIR, True, None)
            (out_dir / "Senior-Regular.otf").write_bytes(b"new font")
            (out_dir / "kern-classes.json").write_text("new classes\n")
            if error is not None:
                raise error
            summary = {
                "defect_errors": [],
                "unmatched_allows": ["contact:qsAh:qsBay:y1"],
                "notes": ["1 of 1 allow-list signatures match no finding"],
                "font": str(out_dir / "Senior-Regular.otf"),
                "bold_font": str(out_dir / run_build.BOLD_FONT),
            }
            (out_dir / "pipeline_summary.json").write_text(json.dumps(summary))
            (out_dir / run_build.after_tables_exec.READBACK_SUMMARY).write_text(
                self._report(out_dir / "Senior-Regular.otf")
            )
            return SimpleNamespace(summary=summary)

        monkeypatch.setattr(run_build, "_run_glyph_chain", chain)

    def _report(self, font):
        """The read-back report the build binary writes for a passing read-back of `font`."""
        report = {"pass": True, "font": str(font), "checked": 3, "divergences": [], "divergence_count": 0}
        return json.dumps(report, indent=2) + "\n"

    def _snapshot(self, out):
        return {path.name: path.read_bytes() for path in sorted(out.iterdir())}

    @pytest.mark.parametrize("why", ["absent", "other-sources"])
    def test_it_refuses_a_build_whose_stage_a_record_does_not_stand_and_writes_none(
        self, monkeypatch, tmp_path, why
    ):
        """After a gates-only pass whose green and record were declined (`absent`), or a record written over sources since edited (`other-sources`), the summaries beside it are not known to be a passing run's over these inputs. The pass refuses before it reads anything else, writes no record, and runs no chain."""
        out, _files, store = self._world(monkeypatch, tmp_path, stage_a=why == "other-sources")
        if why == "other-sources":
            fingerprint.write_stage_a(out, {**STAGE_A, "data": "before the edit"})
        ran: list = []
        self._chain(monkeypatch, ran)
        before = self._snapshot(out)
        with pytest.raises(SystemExit, match="Stage A record"):
            run_build.kern_only_run(started=time.perf_counter())
        assert ran == []
        assert self._snapshot(out) == before
        record = ac.read_green_record(store)
        assert record is not None and record["fingerprint"] == "fp-prior"

    @pytest.mark.parametrize(
        "error",
        [
            run_build.after_tables_exec.kern.KernError(
                [("E-KERN-UNMATCHED", "qsNo.yaml:kern[0] matches no break")]
            ),
            run_build.after_tables_exec.readback.ReadbackError("1 read-back divergence(s)"),
            run_build.after_tables_exec.glyph_facts.GlyphFactsError(
                "the glyph-facts sidecar does not cover the font"
            ),
            run_build.readback_exec.ReadbackRunError(
                "Senior-Regular.otf: its GSUB table holds FeatureVariations"
            ),
            run_build.after_tables_exec.kern.KernPlanError("qsTea.half has an entry anchor"),
            run_build.after_tables_exec.EmitError("feature fold conflict at ('qsTea',)"),
            run_build.glyph_chain_exec.GlyphChainError("cell label 'qsTea.x' exceeds 63 bytes"),
            run_build.kern_inventory.KernInventoryRefusal("site/index.html:4: &T is no whole reference"),
            run_build.kern_inventory.KernInventoryError("the kern glyph period has no code point"),
        ],
        ids=[
            "kern-error",
            "readback",
            "coverage",
            "readback-refusal",
            "kern-plan",
            "emit",
            "chain-refusal",
            "inventory-refusal",
            "inventory",
        ],
    )
    def test_a_failed_chain_changes_nothing_under_the_build_and_leaves_the_next_pass_a_kern_only_rebuild(
        self, monkeypatch, tmp_path, error
    ):
        """The chain runs beside the build, so a failure after the compile leaves the prior font beside the summaries that describe it and the Stage A record still matching: the next cycle plans a kern-only rebuild again once the record is fixed. The red keeps the prior green, which is over other content."""
        out, _files, store = self._world(monkeypatch, tmp_path)
        ran: list = []
        self._chain(monkeypatch, ran, error=error)
        before = self._snapshot(out)
        with pytest.raises(SystemExit):
            run_build.kern_only_run(started=time.perf_counter())
        assert ran == [run_build.kern_only_staging()]
        assert self._snapshot(out) == before
        assert fingerprint.read_stage_a(out) == STAGE_A
        record = ac.read_green_record(store)
        assert record is not None and record["fingerprint"] == "fp-prior"

    def test_a_binary_failure_in_the_chain_propagates_and_changes_nothing_under_the_build(
        self, monkeypatch, tmp_path
    ):
        """A binary that cannot answer, as a missing or broken one cannot (`after_tables_exec.AfterTablesRunError`), is no error of the sources: the pass does not report it red itself but lets it propagate with its traceback, as a full build does, for `run_build_gates.main` to record (`_recording_failure`). The chain ran beside the build, so nothing under it changes."""
        failure = run_build.after_tables_exec.AfterTablesRunError(
            "the build binary exited -9 on after-tables: "
        )
        out, _files, store = self._world(monkeypatch, tmp_path)
        ran: list = []
        self._chain(monkeypatch, ran, error=failure)
        before = self._snapshot(out)
        with pytest.raises(type(failure), match="exited"):
            run_build.kern_only_run(started=time.perf_counter())
        assert ran == [run_build.kern_only_staging()]
        assert self._snapshot(out) == before
        assert fingerprint.read_stage_a(out) == STAGE_A
        record = ac.read_green_record(store)
        assert record is not None and record["fingerprint"] == "fp-prior"

    def test_a_passing_chain_replaces_the_build_s_files_and_carries_the_record_forward(
        self, monkeypatch, tmp_path, capsys
    ):
        """The published summary lists the allow-list signatures no finding matched and passes; what the run prints of it holds their count and not the list."""
        out, files, store = self._world(monkeypatch, tmp_path)
        record_bytes = (out / fingerprint.STAGE_A_FILENAME).read_bytes()
        ran: list = []
        self._chain(monkeypatch, ran)
        monkeypatch.setattr(run_build.build_exec, "ensure_built", lambda: ran.append("built"))
        run_build.kern_only_run(started=time.perf_counter())
        assert ran == ["built", run_build.kern_only_staging()]
        assert (out / "Senior-Regular.otf").read_bytes() == b"new font"
        assert (out / "kern-classes.json").read_text() == "new classes\n"
        published = json.loads(files["pipeline"].read_text())
        assert published["font"] == str(out / "Senior-Regular.otf")
        assert published["bold_font"] == str(out / run_build.BOLD_FONT)
        assert published["unmatched_allows"] == ["contact:qsAh:qsBay:y1"]
        printed = capsys.readouterr().out
        assert "1 of 1 allow-list signatures match no finding" in printed
        assert "contact:qsAh:qsBay:y1" not in printed
        report = (out / run_build.after_tables_exec.READBACK_SUMMARY).read_text()
        assert report == self._report(out / "Senior-Regular.otf")
        assert (out / fingerprint.STAGE_A_FILENAME).read_bytes() == record_bytes
        assert not run_build.kern_only_staging().exists()
        record = ac.read_green_record(store)
        assert record is not None and record["fingerprint"] == "fp-now"

    @pytest.mark.parametrize("rewritten", [False, True])
    def test_the_staged_run_keeps_or_replaces_the_build_s_inventory(self, monkeypatch, tmp_path, rewritten):
        """The run is handed the build's `kern-inventory.json` beside its staged files, so its keep check can leave it. One it keeps is left as it was under the build, the same file, and one it writes anew, as after an edit to the glyph-name map, replaces the build's."""
        out, _files, _store = self._world(monkeypatch, tmp_path)
        name = run_build.kern_inventory.KERN_INVENTORY_JSON
        inventory = out / name
        inventory.write_text('{"format": "ams-kern-inventory/1"}\n')
        before = inventory.stat()
        ran: list = []
        self._chain(monkeypatch, ran)
        chain = run_build._run_glyph_chain

        def staged(spec, tables, out_dir, *rest, **named):
            assert (out_dir / name).read_text() == '{"format": "ams-kern-inventory/1"}\n'
            if rewritten:
                (out_dir / name).write_text("anew\n")
            return chain(spec, tables, out_dir, *rest, **named)

        monkeypatch.setattr(run_build, "_run_glyph_chain", staged)
        run_build.kern_only_run(started=time.perf_counter())
        assert (out / "Senior-Regular.otf").read_bytes() == b"new font"
        after = inventory.stat()
        same = (after.st_ino, after.st_mtime_ns) == (before.st_ino, before.st_mtime_ns)
        assert same is not rewritten
        assert (inventory.read_text() == "anew\n") is rewritten

    def test_an_inventory_the_position_check_refuses_publishes_nothing(self, monkeypatch, tmp_path):
        """The position check runs over the staged font and inventory before the publish (`run_build_gates.kern_inventory_check_failure`), so a text HarfBuzz sets otherwise is a red with the check's words and leaves the build as it was."""
        out, _files, store = self._world(monkeypatch, tmp_path)
        ran: list = []
        self._chain(monkeypatch, ran)
        asked: list = []
        monkeypatch.setattr(
            run_build_gates,
            "kern_inventory_check_failure",
            lambda out_dir, inputs, spec: asked.append((out_dir, inputs))
            or "1 kern inventory text(s) disagree",
        )
        before = self._snapshot(out)
        with pytest.raises(SystemExit, match=r"^1 kern inventory text\(s\) disagree \(nothing under "):
            run_build.kern_only_run(started=time.perf_counter())
        assert asked == [(run_build.kern_only_staging(), "fp")]
        assert self._snapshot(out) == before
        assert [check["status"] for check in _checks()] == ["FAILED"]
        record = ac.read_green_record(store)
        assert record is not None and record["fingerprint"] == "fp-prior"

    def test_a_stage_a_input_edited_while_it_ran_publishes_nothing(self, monkeypatch, tmp_path):
        out, _files, _store = self._world(monkeypatch, tmp_path)
        ran: list = []
        self._chain(monkeypatch, ran)
        keys = iter(["fp-now", "fp-edited"])
        monkeypatch.setattr(ac, "run_build_skip_fingerprint", lambda root=None: next(keys))
        before = self._snapshot(out)
        with pytest.raises(SystemExit, match="changed while --kern-only ran"):
            run_build.kern_only_run(started=time.perf_counter())
        assert self._snapshot(out) == before

    def _edited(self, monkeypatch, tmp_path):
        """The world of `_world` over sources a test edits: the green covers the kern line `k1`, and the line on disk is `k2`."""
        out, files, store = self._world(monkeypatch, tmp_path)
        sources = _Sources(monkeypatch, **{KERN: "k1"})
        sources.record(store)
        sources.lines[KERN] = "k2"
        return out, files, store, sources

    def test_a_kern_edit_saved_as_the_runes_load_publishes_nothing(self, monkeypatch, tmp_path):
        """The key is taken before the runes are loaded, so an edit saved while they load, which the font may lack, stops the pass: it names the edit, publishes nothing and records no green for it."""
        out, _files, store, sources = self._edited(monkeypatch, tmp_path)
        self._chain(monkeypatch, [])
        monkeypatch.setattr(run_build, "load_default_spec", lambda: sources.lines.update({KERN: "k3"}))
        before = self._snapshot(out), store.read_bytes()
        with pytest.raises(SystemExit, match=f"changed while --kern-only ran \\({KERN}\\)"):
            run_build.kern_only_run(started=time.perf_counter())
        assert (self._snapshot(out), store.read_bytes()) == before
        assert [check["status"] for check in _checks()] == [ct.OVERTAKEN_STATUS]

    def test_a_kern_edit_put_back_during_the_position_check_publishes_nothing(self, monkeypatch, tmp_path):
        """With the edit put back, the sources are the green's again, and the build on disk is the green's: publishing the edit's font would leave it under a green that matches."""
        out, _files, store, sources = self._edited(monkeypatch, tmp_path)
        self._chain(monkeypatch, [])
        monkeypatch.setattr(
            run_build_gates,
            "kern_inventory_check_failure",
            lambda out_dir, inputs, spec: sources.lines.update({KERN: "k1"}),
        )
        before = self._snapshot(out), store.read_bytes()
        with pytest.raises(SystemExit, match="changed while --kern-only ran"):
            run_build.kern_only_run(started=time.perf_counter())
        assert (self._snapshot(out), store.read_bytes()) == before
        record = ac.read_green_record(store)
        assert record is not None and record["fingerprint"] == sources.key()

    def test_a_kern_edit_put_back_after_the_publish_leaves_no_green_over_its_font(
        self, monkeypatch, tmp_path
    ):
        out, _files, store, sources = self._edited(monkeypatch, tmp_path)
        self._chain(monkeypatch, [])
        publish = run_build._publish_kern_only

        def published(staging, summary):
            after = publish(staging, summary)
            sources.lines[KERN] = "k1"
            return after

        monkeypatch.setattr(run_build, "_publish_kern_only", published)
        run_build.kern_only_run(started=time.perf_counter())
        assert (out / "Senior-Regular.otf").read_bytes() == b"new font"
        record = ac.read_green_record(store)
        assert record is not None and record["fingerprint"] != sources.key()
        assert ac.kern_only_rebuild(record, dict(sources.lines)) == []

    @pytest.mark.parametrize("killed", [False, True])
    def test_a_pass_that_replaces_files_has_no_stage_a_record_until_it_is_done(
        self, monkeypatch, tmp_path, killed
    ):
        """The record vouches for the font of one build beside the summaries of another nowhere: a pass killed between two files leaves none, and one that ends puts it back as it was, after the summary."""
        out, _files, _store, _sources = self._edited(monkeypatch, tmp_path)
        self._chain(monkeypatch, [])
        stage_a = out / fingerprint.STAGE_A_FILENAME
        before = stage_a.read_bytes()
        replace = run_build.output_sink.replace_output
        replaced: list[tuple[str, bool]] = []

        def replacing(path, *args, **named):
            replaced.append((Path(path).name, stage_a.exists()))
            if killed and len(replaced) == 2:
                raise KeyboardInterrupt
            return replace(path, *args, **named)

        monkeypatch.setattr(run_build.output_sink, "replace_output", replacing)
        with pytest.raises(KeyboardInterrupt) if killed else contextlib.nullcontext():
            run_build.kern_only_run(started=time.perf_counter())
        assert len(replaced) >= 2 and not any(there for _name, there in replaced)
        if killed:
            assert not stage_a.exists() and not (out / "pipeline_summary.json").exists()
        else:
            assert [name for name, _there in replaced][-2:] == ["pipeline_summary.json", stage_a.name]
            assert stage_a.read_bytes() == before

    def _rejected(self, monkeypatch):
        """Has the stubbed chain's summary name a contact the defect gate found."""
        chain = run_build._run_glyph_chain

        def rejected(*args, **named):
            ran = chain(*args, **named)
            ran.summary.update(CONTACT_ERROR)
            return ran

        monkeypatch.setattr(run_build, "_run_glyph_chain", rejected)

    @pytest.mark.parametrize("cycle", [False, True])
    def test_a_kern_edit_the_defect_gate_rejects_is_published_with_the_old_green_unusable(
        self, monkeypatch, tmp_path, cycle
    ):
        """The rejected font is on disk to look at, as a full build leaves one, and the green the last passing build earned no longer matches once the edit is put back, by hand or in a cycle's child: the next pass is a kern-only rebuild, which writes that build's font back and records the green again."""
        out, files, store, sources = self._edited(monkeypatch, tmp_path)
        self._chain(monkeypatch, [])
        passing = run_build._run_glyph_chain
        self._rejected(monkeypatch)
        if cycle:
            monkeypatch.setenv(ct.CYCLE_RUN_ENV, "cafef00d1234")
        with pytest.raises(SystemExit, match="E-CONTACT"):
            run_build.kern_only_run(started=time.perf_counter())
        assert (out / "Senior-Regular.otf").read_bytes() == b"new font"
        assert json.loads(files["pipeline"].read_text())["defect_errors"] == CONTACT_ERROR["defect_errors"]
        assert fingerprint.read_stage_a(out) == STAGE_A
        record = ac.read_green_record(store)
        assert ac.kern_only_rebuild(record, dict(sources.lines)) == [KERN]
        sources.lines[KERN] = "k1"
        assert record is not None and record["fingerprint"] != sources.key()
        assert ac.kern_only_rebuild(record, dict(sources.lines)) == []
        monkeypatch.delenv(ct.CYCLE_RUN_ENV, raising=False)
        monkeypatch.setattr(run_build, "_run_glyph_chain", passing)
        run_build.kern_only_run(started=time.perf_counter())
        record = ac.read_green_record(store)
        assert record is not None and record["fingerprint"] == sources.key()

    def test_a_pass_that_changes_no_file_leaves_the_green_as_it_was(self, monkeypatch, tmp_path):
        """A second pass over the sources of a kern-only green writes the same bytes, so the green still describes them and the next cycle still skips."""
        _out, _files, store, sources = self._edited(monkeypatch, tmp_path)
        self._chain(monkeypatch, [])
        run_build.kern_only_run(started=time.perf_counter())
        green = store.read_bytes()
        monkeypatch.setattr(
            green_record,
            "mark_artifacts_replaced",
            lambda path: pytest.fail("marked a green that still holds"),
        )
        run_build.kern_only_run(started=time.perf_counter())
        assert store.read_bytes() == green
        record = ac.read_green_record(store)
        assert record is not None and record["fingerprint"] == sources.key()

    @pytest.mark.parametrize("why", ["edited", "overtaken"])
    def test_a_stopped_pass_leaves_the_marked_green_it_was_restoring(self, monkeypatch, tmp_path, why):
        """With a rejected edit put back, the pass's key is the marked green's own. Kerning edited again while the pass runs, or a full build that has begun, stops it before it publishes, and neither says anything against that green: the record stays, so the next pass over a kern edit is a kern-only rebuild again."""
        out, _files, store, sources = self._edited(monkeypatch, tmp_path)
        green_record.mark_artifacts_replaced(store)
        marked = store.read_bytes()
        sources.lines[KERN] = "k1"
        self._chain(monkeypatch, [])

        def moved(out_dir, inputs, spec):
            if why == "edited":
                sources.lines[KERN] = "k3"
            else:
                (out / fingerprint.STAGE_A_FILENAME).unlink()

        monkeypatch.setattr(run_build_gates, "kern_inventory_check_failure", moved)
        with pytest.raises(SystemExit, match="while --kern-only ran"):
            run_build.kern_only_run(started=time.perf_counter())
        assert store.read_bytes() == marked
        assert [check["status"] for check in _checks()] == [ct.OVERTAKEN_STATUS]
        expected = [KERN] if why == "edited" else []
        assert ac.kern_only_rebuild(ac.read_green_record(store), dict(sources.lines)) == expected

    def test_the_green_is_marked_before_the_first_file_is_replaced(self, monkeypatch, tmp_path):
        """A pass killed between two of its files leaves a green that no longer matches, whichever file it had reached."""
        _out, _files, store, _sources = self._edited(monkeypatch, tmp_path)
        self._chain(monkeypatch, [])

        def killed(*args, **named):
            raise KeyboardInterrupt

        monkeypatch.setattr(run_build.output_sink, "replace_output", killed)
        with pytest.raises(KeyboardInterrupt):
            run_build.kern_only_run(started=time.perf_counter())
        assert green_record.artifacts_replaced(ac.read_green_record(store))

    def test_a_pass_whose_only_change_is_the_summary_marks_the_green(self, monkeypatch, tmp_path):
        """The skip evaluates the gate from the summary on disk, so a green over the same font with another summary is not the one that build earned."""
        out, _files, store, sources = self._edited(monkeypatch, tmp_path)
        self._chain(monkeypatch, [])
        run_build.kern_only_run(started=time.perf_counter())
        font = (out / "Senior-Regular.otf").stat().st_ino
        green = sources.key()
        sources.lines[KERN] = "k3"
        self._rejected(monkeypatch)
        with pytest.raises(SystemExit, match="E-CONTACT"):
            run_build.kern_only_run(started=time.perf_counter())
        assert (out / "Senior-Regular.otf").stat().st_ino == font
        record = ac.read_green_record(store)
        assert record is not None and record.get(green_record.REPLACED_KEY) == green

    @pytest.mark.parametrize("contended", [False, True])
    def test_a_pass_says_so_in_one_line_when_it_waits_for_another(
        self, monkeypatch, tmp_path, capsys, contended
    ):
        out, _files, _store, _sources = self._edited(monkeypatch, tmp_path)
        self._chain(monkeypatch, [])
        lock = build_lock.lock_path(run_build.OUT_DIR)
        flock = fcntl.flock
        with lock.open("a") as other:
            if contended:
                flock(other, fcntl.LOCK_EX)

            def released_once_it_waits(held, operation):
                if operation == fcntl.LOCK_EX:
                    flock(other, fcntl.LOCK_UN)
                flock(held, operation)

            monkeypatch.setattr(build_lock.fcntl, "flock", released_once_it_waits)
            run_build.kern_only_run(started=time.perf_counter())
        assert capsys.readouterr().out.count("waiting for another run") == int(contended)
        assert (out / "Senior-Regular.otf").read_bytes() == b"new font"

    def test_a_pass_a_full_build_and_a_copy_that_overlap_all_end(self, monkeypatch, tmp_path):
        """A full build begins while the pass runs its chain, the pass waits for it to publish, and a copy of the fonts waits beside the pass. The build passes over the same sources, so the pass publishes after it."""
        out, _files, _store, sources = self._edited(monkeypatch, tmp_path)
        self._chain(monkeypatch, [])
        _stub_full_run(monkeypatch, out)
        monkeypatch.setattr(ac, "run_build_skip_files", lambda root=None: dict(sources.lines))
        monkeypatch.setattr(build_fonts, "BUILD_OUT", out.name)
        monkeypatch.setattr(build_fonts, "require_current_senior", lambda root: None)
        (out / run_build.BOLD_FONT).write_bytes(b"old bold")
        runs = _Runs(monkeypatch, out)
        chain = run_build._run_glyph_chain
        building = threading.Event()

        def overlapped(*args, **named):
            runs.start("build")
            assert building.wait(60)
            return chain(*args, **named)

        def between():
            building.set()
            runs.waited_on()
            runs.start("copy", lambda: build_fonts._copy_senior(tmp_path / "site", tmp_path))
            runs.waited_on()

        monkeypatch.setattr(run_build, "_run_glyph_chain", overlapped)
        runs.between["build"] = between
        runs.start("pass", lambda: run_build_gates.main(["--kern-only"]))
        runs.join()
        assert runs.ended == {"build": None, "pass": None, "copy": None}
        assert len(runs.said) == 2
        assert (out / "Senior-Regular.otf").read_bytes() == b"new font"

    def test_two_passes_that_overlap_stage_apart(self, monkeypatch, tmp_path):
        """A pass that starts while another's chain has written its files leaves them alone, so each publishes only what its own chain wrote and its own checks passed; what a pass whose process has ended left is deleted."""
        out, _files, _store, _sources = self._edited(monkeypatch, tmp_path)
        ran: list = []
        self._chain(monkeypatch, ran)
        chain = run_build._run_glyph_chain
        pid = os.getpid()
        ended = subprocess.Popen(["true"])
        ended.wait()
        left = run_build.kern_only_staging().with_name(str(ended.pid))
        left.mkdir(parents=True)

        def overlapped(*args, **named):
            answer = chain(*args, **named)
            if len(ran) == 1:
                staged = self._snapshot(ran[0])
                monkeypatch.setattr(os, "getpid", os.getppid)
                run_build.kern_only_run(started=time.perf_counter())
                monkeypatch.setattr(os, "getpid", lambda: pid)
                assert self._snapshot(ran[0]) == staged
            return answer

        monkeypatch.setattr(run_build, "_run_glyph_chain", overlapped)
        run_build.kern_only_run(started=time.perf_counter())
        assert len(ran) == 2 and ran[0] != ran[1]
        assert not left.exists()
        assert (out / "Senior-Regular.otf").read_bytes() == b"new font"

    def test_a_pass_looks_at_the_sources_and_publishes_under_one_lock(self, monkeypatch, tmp_path):
        """From its last look at the key until its green is settled, a pass holds the lock on the build directory, so no other run writes there in between."""
        _out, _files, _store, sources = self._edited(monkeypatch, tmp_path)
        self._chain(monkeypatch, [])
        lock = build_lock.lock_path(run_build.OUT_DIR)

        def held():
            if not lock.exists():
                return False
            with lock.open("a") as other:
                try:
                    fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    return True
            return False

        seen: list[tuple[str, bool]] = []
        publish, settle = run_build._publish_kern_only, run_build_gates._settle_green
        monkeypatch.setattr(
            ac, "run_build_skip_fingerprint", lambda root=None: seen.append(("key", held())) or sources.key()
        )
        monkeypatch.setattr(
            run_build, "_publish_kern_only", lambda *args: seen.append(("publish", held())) or publish(*args)
        )
        monkeypatch.setattr(
            run_build_gates,
            "_settle_green",
            lambda *args, **named: seen.append(("settle", held())) or settle(*args, **named),
        )
        run_build.kern_only_run(started=time.perf_counter())
        assert seen == [("key", False), ("key", True), ("publish", True), ("settle", True), ("key", True)]
        assert not held()

    def test_a_pass_that_finds_the_stage_a_record_gone_publishes_nothing(self, monkeypatch, tmp_path):
        """A full build deletes the Stage A record before its first write, so a kern-only pass that finds it gone after its chain has run was overtaken by one, and leaves the build directory to it."""
        out, _files, _store, _sources = self._edited(monkeypatch, tmp_path)
        self._chain(monkeypatch, [])
        monkeypatch.setattr(
            run_build_gates,
            "kern_inventory_check_failure",
            lambda out_dir, inputs, spec: (out / fingerprint.STAGE_A_FILENAME).unlink(),
        )
        with pytest.raises(SystemExit, match="another run_build has written there"):
            run_build.kern_only_run(started=time.perf_counter())
        assert (out / "Senior-Regular.otf").read_bytes() == b"old font"
