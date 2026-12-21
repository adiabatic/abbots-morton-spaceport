"""Tests for the green records and check lines run_build writes, plus its exit handling and the conformance sweep's units. An interactive run_build, `--conform-only`, and `--gates-only` record the same green files the artifact cycle skips on, so a fix verified by hand is not verified again by the next cycle, and each records its result as a check line in the timings journal. The results come from artifact_cycle's evaluators (`evaluate_run_build_gate`, `evaluate_conform_gate`). `--gates-only` records run_build's green only when a prior green exists and every input that moved since it is gate-side (`artifact_cycle.gates_only_rerun`), so the next cycle can skip run_build after a contact allow-list bless."""

import json
import multiprocessing.process
import os
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.pipeline import (
    conform,
    fingerprint,
    fixtures,
    glyph_chain_exec,
    glyph_facts,
    run_build,
    run_build_gates,
)
from engine.tools import artifact_cycle as ac
from engine.tools import calibrate_budgets as cb
from engine.tools import console
from engine.tools import cycle_paths, green_record, sweep_runner
from engine.tools import cycle_timings as ct

LONG_AGO_NS = 1_000_000_000

STAGE_A = {"data": "d", "pipeline_code": "p"}
# The defect fields of a chain that found nothing, as the build crate's glyph chain answers them in its summary.
CLEAN_DEFECTS = {key: [] for key in glyph_chain_exec.DEFECT_SUMMARY_KEYS}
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


class _JoinedGates:
    """A `TableGates` whose branch has already passed, returned by a stubbed `run` beside its summary, so the join and the close return at once."""

    def join(self):
        return None

    def first_red(self):
        return None

    def close(self):
        return None


def _stub_full_run(monkeypatch, out_dir, *, defect_errors=(), pins=True, pins_in_scope=143):
    """Stubs everything `run_build.full_run` calls, the Stage A capture included, and points `run_build.OUT_DIR`, where the Stage A record is deleted and written, at `out_dir`."""
    monkeypatch.setattr(run_build, "OUT_DIR", out_dir)
    monkeypatch.setattr(run_build.fingerprint, "stage_a", lambda root: dict(STAGE_A))
    monkeypatch.setattr(run_build, "load_default_spec", lambda: object())
    monkeypatch.setattr(run_build, "run_ligature_outgoing", lambda spec: {})
    monkeypatch.setattr(run_build.build_exec, "ensure_built", lambda: None)
    monkeypatch.setattr(ac, "run_build_skip_files", lambda root=None: {})
    monkeypatch.setattr(
        run_build,
        "run",
        lambda spec, inputs, kernel_threads=None, replay_threads=None, scratch_beside_default=None, reuse=None: (
            {"defect_errors": list(defect_errors), "notes": []},
            _JoinedGates(),
        ),
    )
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


def test_main_runs_the_outgoing_check_then_the_build_then_the_pin_gate(monkeypatch, tmp_path, capsys):
    """A bare run builds the build crate's binary before anything it fans out to starts, checks the ligatures' outgoing strokes before the build and replays the Manual pins after it, and each phase it opens on the console closes with a timing line. The fingerprint is taken before the build, so the green records the key the run started under."""
    store = tmp_path / "build-green.json"
    monkeypatch.setattr(cycle_paths, "BUILD_GREEN", store)
    monkeypatch.setattr(ac, "run_build_skip_fingerprint", lambda root=None: "fp-live")
    _stub_full_run(monkeypatch, tmp_path)
    events = []
    monkeypatch.setattr(run_build.build_exec, "ensure_built", lambda: events.append("built"))
    monkeypatch.setattr(run_build, "run_ligature_outgoing", lambda spec: events.append("outgoing") or {})
    monkeypatch.setattr(
        run_build,
        "run",
        lambda spec, inputs, kernel_threads=None, replay_threads=None, scratch_beside_default=None, reuse=None: events.append(
            "run"
        )
        or ({"defect_errors": [], "notes": []}, _JoinedGates()),
    )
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
    assert events == ["built", "outgoing", "run", "pins", ("inventory", tmp_path)]
    opened, closed = _phases(capsys.readouterr().out)
    assert opened == ["run_total", "run_manual_pin_gate", "kern_inventory_check"]
    assert set(opened) <= set(closed)
    record = ac.read_green_record(store)
    assert record is not None
    assert record["fingerprint"] == "fp-live"


def test_a_passing_run_records_a_green_and_exits_zero(monkeypatch, tmp_path):
    store = tmp_path / "build-green.json"
    monkeypatch.setattr(cycle_paths, "BUILD_GREEN", store)
    monkeypatch.setattr(ac, "run_build_skip_fingerprint", lambda root=None: "fp-live")
    _stub_full_run(monkeypatch, tmp_path)
    run_build_gates.main([])
    record = ac.read_green_record(store)
    assert record is not None
    assert record["fingerprint"] == "fp-live"


def test_a_bare_run_records_its_own_peak_footprint_once_its_gates_and_branch_have_finished(
    monkeypatch, tmp_path
):
    """A bare run whose gates passed and whose table-only branch joined records run_build's own process's peak footprint as the one reading of a `build-parent` pool record, the row `make job-costs` reads it under."""
    monkeypatch.setattr(ac, "run_build_skip_fingerprint", lambda root=None: "fp-live")
    _stub_full_run(monkeypatch, tmp_path)
    monkeypatch.setattr(run_build, "peak_footprint_self_bytes", lambda: 1_540_000_000)
    run_build_gates.main([])
    records = ct.load_pool_records(ct.JOURNAL)
    assert [(r["unit"], r["width"], r["worker_peak_rss_bytes"]) for r in records] == [
        (run_build.PARENT_POOL_UNIT, 1, {"parent": 1_540_000_000})
    ]
    assert records[0]["worker_reading"] == "footprint"
    assert any(run_build.PARENT_POOL_UNIT in unit.pool_units for unit in cb.UNITS)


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


def test_an_interactive_run_files_its_table_builds_phases_and_a_run_that_builds_nothing_files_none(
    monkeypatch, tmp_path
):
    """A standalone run's check line carries its table build's phase lines as `inner`: the crate's own and the `kernel_build_tables` line with the build's record, which names the alphabet's rune count. An invocation that builds nothing carries none, even in the process that ran the earlier build."""
    monkeypatch.setattr(ac, "run_build_skip_fingerprint", lambda root=None: "fp-live")
    _stub_full_run(monkeypatch, tmp_path)
    mini = fixtures.mini_spec()

    def building_run(spec, inputs, **rest):
        run_build.build_tables(mini, tmp_path, inputs="green-test", kernel_threads=1)
        return {"defect_errors": [], "notes": []}, _JoinedGates()

    monkeypatch.setattr(run_build, "run", building_run)
    run_build_gates.main([])
    _stub_full_run(monkeypatch, tmp_path)
    run_build_gates.main([])
    built, bare = _checks()
    labels = [phase["label"] for phase in built["inner"]]
    assert "enumerate[default]" in labels and labels[-1] == "kernel_build_tables"
    assert built["inner"][-1]["runes"] == len(mini.runes)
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
    """The cycle owns a launched child's check line and green record. A passing child cannot publish or refresh a record, and a failed child leaves matching and unrelated prior records for the parent to settle."""
    store = tmp_path / "build-green.json"
    monkeypatch.setattr(cycle_paths, "BUILD_GREEN", store)
    if prior_key is not None:
        ac.record_green(store, prior_key)
    before = store.read_bytes() if store.exists() else None
    monkeypatch.setenv(ct.CYCLE_RUN_ENV, "cafef00d1234")
    monkeypatch.setattr(ac, "run_build_skip_fingerprint", lambda root=None: "fp-live")
    _stub_full_run(monkeypatch, tmp_path, pins=pins)
    if pins:
        run_build_gates.main([])
    else:
        with pytest.raises(SystemExit):
            run_build_gates.main([])
    assert (store.read_bytes() if store.exists() else None) == before
    assert _checks() == []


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


@pytest.mark.parametrize(
    ("raised", "said"),
    [
        (
            run_build.kern_inventory.KernInventoryRefusal,
            "KernInventoryRefusal: site/index.html:486: &T is no whole character reference",
        ),
        (
            run_build.kern_inventory.KernInventoryError,
            "KernInventoryError: E666:E652 breaks between qsNo.loop and qsTea.half",
        ),
    ],
)
def test_the_kern_inventory_s_refusal_is_a_red_build_with_its_class_and_message(
    monkeypatch, tmp_path, raised, said
):
    """The build binary's refusal of the kern inventory's input (its exit 1, here a Manual page's reference) or of a witness is an error of the sources: the run records it red on the `build` check line with its class and message and exits with them, with no traceback."""
    monkeypatch.setattr(cycle_paths, "BUILD_GREEN", tmp_path / "build-green.json")
    monkeypatch.setattr(ac, "run_build_skip_fingerprint", lambda root=None: "fp-live")
    _stub_full_run(monkeypatch, tmp_path)

    def run(spec, inputs, **rest):
        raise raised(said.split(": ", 1)[1])

    monkeypatch.setattr(run_build, "run", run)
    with pytest.raises(SystemExit) as error:
        run_build_gates.main([])
    assert str(error.value) == said
    assert [(check["outcome"], check["failures"]) for check in _checks()] == [("red", [said])]


def test_a_kern_inventory_binary_that_cannot_answer_propagates(monkeypatch, tmp_path):
    """A build binary killed by a signal, or one that answers outside its specification, is no error of the sources: `KernInventoryRunError` propagates with its traceback, recorded red by `run_build_gates._recording_failure`."""
    monkeypatch.setattr(cycle_paths, "BUILD_GREEN", tmp_path / "build-green.json")
    monkeypatch.setattr(ac, "run_build_skip_fingerprint", lambda root=None: "fp-live")
    _stub_full_run(monkeypatch, tmp_path)

    def run(spec, inputs, **rest):
        raise run_build.kern_inventory.KernInventoryRunError("the build binary exited -9 on kern-inventory: ")

    monkeypatch.setattr(run_build, "run", run)
    with pytest.raises(run_build.kern_inventory.KernInventoryRunError):
        run_build_gates.main([])
    assert [check["outcome"] for check in _checks()] == ["red"]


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


@pytest.mark.parametrize(
    "refusal",
    [
        run_build.glyph_chain_exec.GlyphChainError("cell label 'qsTea.x' exceeds 63 bytes"),
        run_build.readback_exec.ReadbackRunError(
            "Senior-Regular.otf: its GSUB table holds FeatureVariations"
        ),
    ],
    ids=["glyph-chain", "readback"],
)
def test_a_crate_refusal_stops_a_full_run_with_its_message_and_clears_a_matching_green(
    monkeypatch, tmp_path, refusal
):
    """The build crate's refusal of a stage (`glyph_chain_exec.GlyphChainError`, a cell label past 63 bytes here) or of the compiled font read-back reads (`readback_exec.ReadbackRunError`) stops a bare run with the refusal's class and message, not a traceback, records it as a FAILED red and clears the green over the same content."""
    store = tmp_path / "build-green.json"
    monkeypatch.setattr(cycle_paths, "BUILD_GREEN", store)
    monkeypatch.setattr(ac, "run_build_skip_fingerprint", lambda root=None: "fp-live")
    ac.record_green(store, "fp-live")
    _stub_full_run(monkeypatch, tmp_path)

    def run(spec, inputs, **rest):
        raise refusal

    monkeypatch.setattr(run_build, "run", run)
    with pytest.raises(SystemExit) as error:
        run_build_gates.main([])
    reason = f"{type(refusal).__name__}: {refusal}"
    assert str(error.value) == reason
    assert [(check["outcome"], check["status"], check["failures"]) for check in _checks()] == [
        ("red", "FAILED", [reason])
    ]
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


@pytest.mark.parametrize("raised", [KeyboardInterrupt, run_build.readback.ReadbackError])
def test_a_full_run_stopped_inside_the_build_leaves_no_stage_a_record(monkeypatch, tmp_path, raised):
    """The build rewrites the tables and Senior-Regular.otf before `run` returns, so a Ctrl-C, or an error the run's handlers catch (here a read-back divergence), can stop it over half-rewritten artifacts. The Stage A record is already gone when the build starts, so neither stop leaves one to vouch for what the build left."""
    monkeypatch.setattr(cycle_paths, "BUILD_GREEN", tmp_path / "build-green.json")
    monkeypatch.setattr(ac, "run_build_skip_fingerprint", lambda root=None: "fp-live")
    _stub_full_run(monkeypatch, tmp_path)
    (tmp_path / fingerprint.STAGE_A_FILENAME).write_text(
        json.dumps({"format": fingerprint.FORMAT, **{name: "before" for name in STAGE_A}})
    )
    during_run = []

    def run(spec, inputs, **rest):
        during_run.append(fingerprint.read_stage_a(tmp_path))
        raise raised("the build stopped")

    monkeypatch.setattr(run_build, "run", run)
    with pytest.raises(KeyboardInterrupt if raised is KeyboardInterrupt else SystemExit):
        run_build_gates.main([])
    assert during_run == [None]
    assert fingerprint.read_stage_a(tmp_path) is None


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
    monkeypatch.setattr(
        run_build_gates, "run_font_conformance", lambda max_length, jobs: {"pass": True, "divergences": 0}
    )
    run_build_gates.main(["--conform-only"])
    record = ac.read_green_record(store)
    assert record is not None
    assert record["fingerprint"] == "fp-conform"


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
    """The per-edit conformance sweep runs every unit (the ss10 overlay and each cosmetic configuration whole, and each settlement configuration once per final symbol) as one `ams-sweep` process on a thread of its own through the runner the deep sweep shares (`sweep_runner.run_units`), writes its units' peaks as a `conform-sweep` pool record, writes none for a deeper sweep, and writes the same report at any width and whatever order its units finish in. The unit's process is stubbed (`sweep_runner.exhaustive_unit`), over a three-symbol alphabet, with no binary, spec, tables or facts, so the real runner and both merges run."""

    ALPHABET = ("a", "b", "c")

    def _swept(self, unit, max_length) -> conform.ConformanceConfigResult:
        """A deterministic unit that shapes nothing: every text of its configuration's lengths that ends in its symbol (every text of a configuration swept whole) is a sequence costing the configuration's own count of shaping runs, and every such text ending in the configuration's own symbol diverges, so a merge that misordered the units or the configurations would write a different report. The per-edit sweep shapes every text in every configuration, so no unit gets trigger letters."""
        assert not unit.triggers
        config = unit.config
        index = conform.ACCEPTANCE_CONFIGS.index(config)
        top = (
            conform.OVERLAY_MAX_LENGTH
            if config in conform.OVERLAY_CONFIGS
            else conform.COSMETIC_MAX_LENGTH if config in conform.COSMETIC_CONFIGS else max_length
        )
        result = conform.ConformanceConfigResult(config=config)
        rank = {symbol: position for position, symbol in enumerate(self.ALPHABET)}
        for length in range(1, top + 1):
            for text in conform.sweep_texts(self.ALPHABET, length, unit.last):
                result.sequences += 1
                result.shaping_runs += 1 + index
                if text[-1] != self.ALPHABET[index % len(self.ALPHABET)]:
                    continue
                kind = f"kind-{config}"
                result.divergences_by_kind[kind] = result.divergences_by_kind.get(kind, 0) + 1
                order = 0
                for symbol in text:
                    order = order * len(self.ALPHABET) + rank[symbol]
                result.first_seen.setdefault(kind, (length, order, 0))
                if len(result.exemplars) < conform.EXEMPLAR_LIMIT:
                    divergence = conform.Divergence(text, config, index, "qsPea", "qsPea.alt", kind)
                    result.exemplars.append(conform.DivergenceExemplar(divergence, length, order))
        result.modes = [f"mode-{index % 2}"]
        return result

    def _sweep(self, monkeypatch, tmp_path, unit=None) -> tuple[list[tuple], list[str]]:
        """Stub out the binary and every build input: no spec, no tables, no kern assignment, a three-symbol alphabet, a spec dump and facts file never written, and each unit's process replaced by `unit(spec, facts, font_path, sweep_unit, max_length, memo_windows, child)`, `_swept`'s result and a peak of 7 by default. No Python worker process may start. Return the list each unit's arguments are appended to and the list each build of the binary is."""
        monkeypatch.setattr(run_build, "tables_inputs", lambda: None)
        monkeypatch.setattr(run_build_gates, "load_default_spec", lambda: None)
        monkeypatch.setattr(run_build, "serialized_tables", lambda out_dir, inputs: {})
        monkeypatch.setattr(run_build, "mint_cell_glyphs", lambda spec, decisions: {})
        monkeypatch.setattr(run_build_gates, "load_build_kern_sides", lambda out_dir: None)
        monkeypatch.setattr(conform, "spec_alphabet", lambda spec: self.ALPHABET)
        built: list[str] = []
        monkeypatch.setattr(run_build_gates.sweep_binary, "ensure_built", lambda: built.append("built"))
        monkeypatch.setattr(run_build_gates.kernel_exec, "_spec_dump", lambda spec: tmp_path / "spec.json")
        monkeypatch.setattr(
            run_build_gates.sweep_exec, "sweep_facts", lambda path, font_path, spec, glyphs, kern_sides: path
        )
        handed: list[tuple] = []

        def stand_in(spec, facts, font_path, sweep_unit, max_length, memo_windows, child):
            handed.append((facts, font_path, sweep_unit, max_length, memo_windows))
            if unit is not None:
                return unit(spec, facts, font_path, sweep_unit, max_length, memo_windows, child)
            return self._swept(sweep_unit, max_length), 7

        def no_worker(_process):
            raise AssertionError("the conformance sweep started a Python worker process")

        monkeypatch.setattr(sweep_runner, "exhaustive_unit", stand_in)
        monkeypatch.setattr(multiprocessing.process.BaseProcess, "start", no_worker)
        return handed, built

    def test_every_unit_is_an_ams_sweep_process_of_the_per_edit_length(self, monkeypatch, tmp_path):
        """Every unit is handed the facts file written for the run, the font beside the tables, the unit, the maximum length and no window ceiling, since its walk keeps every window its texts reach but the pinned ones until its last text; the binary is built once, and the sweep's summary is written beside the font."""
        handed, built = self._sweep(monkeypatch, tmp_path)
        summary = run_build_gates.run_font_conformance(out_dir=tmp_path, jobs=3)
        units = run_build_gates.sweep_units(self.ALPHABET, conform.SWEEP_MAX_LENGTH)
        assert len(handed) == len(units) and {
            sweep_unit for _facts, _font, sweep_unit, _length, _windows in handed
        } == set(units)
        assert built == ["built"]
        assert {(facts.name, font, length, windows) for facts, font, _unit, length, windows in handed} == {
            ("facts.json", tmp_path / "Senior-Regular.otf", conform.SWEEP_MAX_LENGTH, None)
        }
        assert not summary["pass"] and (tmp_path / "conform_summary.json").is_file()

    def test_a_sweep_files_one_conform_sweep_pool_record_at_any_width(self, monkeypatch, tmp_path):
        """A conformance sweep at the per-edit maximum length writes one record, at its width capped at the unit count, with one observation per acceptance configuration, its units' highest peak, under a unit name listed in `calibrate_budgets.UNITS`; a record under an unlisted name would be ignored. Each configuration's highest reading belongs to its middle unit, and the units finish in no fixed order, so a fan-in that recorded a unit's peak under another configuration, or kept its first or last reading rather than its highest, would fail. A unit whose peak could not be read records none. The controller's own reading goes in its own field. Width 1 runs the same units one at a time and writes a record too."""
        units = run_build_gates.sweep_units(self.ALPHABET, conform.SWEEP_MAX_LENGTH)
        readings: dict[int, int | None] = {}
        for rank, config in enumerate(conform.ACCEPTANCE_CONFIGS, start=1):
            slots = [slot for slot, unit in enumerate(units) if unit.config == config]
            for index, slot in enumerate(slots):
                readings[slot] = 10 * rank + (2 if index == len(slots) // 2 else 1)
        unread = next(slot for slot, unit in enumerate(units) if unit.config == "default")
        readings[unread] = None

        def unit(spec, facts, font_path, sweep_unit, max_length, memo_windows, child):
            slot = units.index(sweep_unit)
            time.sleep(0.001 * (len(units) - slot))
            return self._swept(sweep_unit, max_length), readings[slot]

        self._sweep(monkeypatch, tmp_path, unit)
        assert "conform-sweep" in {name for entry in cb.UNITS for name in entry.pool_units}
        monkeypatch.setattr(run_build_gates, "peak_rss_self_bytes", lambda: 10**9)
        for jobs in (1, 6, len(units) + 5):
            before = len(ct.load_pool_records(ct.JOURNAL))
            run_build_gates.run_font_conformance(out_dir=tmp_path, jobs=jobs)
            (record,) = ct.load_pool_records(ct.JOURNAL)[before:]
            assert record["unit"] == "conform-sweep"
            assert record["width"] == min(jobs, len(units))
            assert record["worker_peak_rss_bytes"] == {
                config: 10 * rank + 2 for rank, config in enumerate(conform.ACCEPTANCE_CONFIGS, start=1)
            }
            assert record["controller_peak_rss_bytes"] == 10**9
            assert record["worker_reading"] == "footprint"

    def test_a_deeper_sweep_files_no_pool_record(self, monkeypatch, tmp_path):
        """A deeper sweep's unit holds more windows than a per-edit unit's, a different load, so it must not be recorded as a conformance-sweep unit."""
        self._sweep(monkeypatch, tmp_path)
        run_build_gates.run_font_conformance(
            out_dir=tmp_path, max_length=conform.SWEEP_MAX_LENGTH + 1, jobs=6
        )
        assert ct.load_pool_records(ct.JOURNAL) == []

    def test_the_sweep_writes_the_same_summary_at_every_width_and_in_any_finishing_order(
        self, monkeypatch, tmp_path
    ):
        """The units finish in reverse slot order where the width lets them, and the report is byte-identical at every width, one at a time included, up to one process per unit, since each configuration's units merge in slot order and the configurations in `conform.ACCEPTANCE_CONFIGS` order."""
        units = run_build_gates.sweep_units(self.ALPHABET, conform.SWEEP_MAX_LENGTH)

        def unit(spec, facts, font_path, sweep_unit, max_length, memo_windows, child):
            time.sleep(0.002 * (len(units) - units.index(sweep_unit)))
            return self._swept(sweep_unit, max_length), 7

        self._sweep(monkeypatch, tmp_path, unit)
        written = {}
        for jobs in (1, 2, 6, len(units)):
            run_build_gates.run_font_conformance(out_dir=tmp_path, jobs=jobs)
            written[jobs] = (tmp_path / "conform_summary.json").read_bytes()
        assert len(set(written.values())) == 1
        summary = json.loads(written[1])
        assert list(summary["divergences_by_kind"]) == [
            f"kind-{config}" for config in conform.ACCEPTANCE_CONFIGS
        ]
        assert summary["notes"] == ["mode-0", "mode-1"]

    def test_a_unit_that_raises_starts_no_more_and_writes_nothing(self, monkeypatch, tmp_path):
        """At width 2, when the first unit raises, the sweep re-raises its error having started no more than the width's units, and writes no summary."""
        ran: list[str] = []

        def unit(spec, facts, font_path, sweep_unit, max_length, memo_windows, child):
            ran.append(sweep_unit.config)
            if sweep_unit.config in conform.OVERLAY_CONFIGS:
                raise ValueError("the overlay failed")
            time.sleep(0.2)
            return conform.ConformanceConfigResult(config=sweep_unit.config), 1

        self._sweep(monkeypatch, tmp_path, unit)
        with pytest.raises(ValueError, match="the overlay failed"):
            run_build_gates.run_font_conformance(out_dir=tmp_path, jobs=2)
        assert ran[0] in conform.OVERLAY_CONFIGS
        assert len(ran) <= 2 < len(run_build_gates.sweep_units(self.ALPHABET, conform.SWEEP_MAX_LENGTH))
        assert not (tmp_path / "conform_summary.json").exists()

    def test_a_short_count_raises_before_the_summary_is_written(self, monkeypatch, tmp_path):
        """A configuration whose units shaped fewer texts than every text of its lengths raises, naming it, before the summary is written, so no green can follow from it."""

        def unit(spec, facts, font_path, sweep_unit, max_length, memo_windows, child):
            result = self._swept(sweep_unit, max_length)
            if (sweep_unit.config, sweep_unit.last) == ("ss04", "c"):
                result.sequences -= 1
            return result, 1

        self._sweep(monkeypatch, tmp_path, unit)
        expected = sum(len(self.ALPHABET) ** length for length in range(1, conform.SWEEP_MAX_LENGTH + 1))
        with pytest.raises(
            RuntimeError,
            match=rf"conformance sweep\[ss04\]: its units shaped {expected - 1} texts, not the {expected}",
        ):
            run_build_gates.run_font_conformance(out_dir=tmp_path, jobs=6)
        assert not (tmp_path / "conform_summary.json").exists()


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
        """Stubs the build this pass reuses: the font and its glyph-facts sidecar beside the stamped tables, the join tables the defect gate reads beside the enumeration, and the build crate's glyph chain, whose summary carries the defect fields `fields` (none found when None), as the crate formats them. The chain is handed the tables under the pass's directory and their stamp."""
        (tmp_path / "Senior-Regular.otf").write_bytes(b"font")
        (tmp_path / glyph_facts.FILE_NAME).write_text("{}")
        monkeypatch.setattr(run_build, "OUT_DIR", tmp_path)
        monkeypatch.setattr(run_build_gates, "load_default_spec", lambda: object())
        monkeypatch.setattr(run_build, "run_ligature_outgoing", lambda spec: {})
        monkeypatch.setattr(run_build.table_module, "read_join_tsv", lambda path: f"joins {path.name}")
        monkeypatch.setattr(run_build.build_exec, "ensure_built", lambda: ran.append("built"))

        def chain(spec, tables_dir, configs, inputs, **_rest):
            assert (tables_dir, inputs) == (tmp_path, "fp")
            ran.append("defects")
            return SimpleNamespace(chain=SimpleNamespace(summary={**CLEAN_DEFECTS, **(fields or {})}))

        monkeypatch.setattr(run_build, "crate_glyph_chain", chain)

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
            lambda out_dir, inputs, spec: ran.append("inventory") or inventory,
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
        """The defect gate runs first because its errors stop the pass before any pin is replayed, and the build crate it runs in is built before it (`build_exec.ensure_built`). The Stage A values are captured before anything else and checked again after the pin gate, where the record they go into is written."""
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

    def test_a_crate_refusal_is_filed_with_its_message_and_writes_nothing(self, monkeypatch, tmp_path):
        """The build crate's refusal of a stage (`glyph_chain_exec.GlyphChainError`) stops the pass before its first write with the refusal's class and message, not a traceback, records it as a FAILED red and clears the green over the same content; the build's summary and Stage A record stay as they were."""
        ran = self._reuse(monkeypatch, {})
        self._build(monkeypatch, tmp_path, ran)

        def refuse(spec, tables_dir, configs, inputs, **_rest):
            raise run_build.glyph_chain_exec.GlyphChainError("cell label 'qsTea.x' exceeds 63 bytes")

        monkeypatch.setattr(run_build, "crate_glyph_chain", refuse)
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
        """A contact allow-list entry with no signature makes the defect gate raise KeyError as it reads the list (`defects.read_allow`, before the build crate runs), which no handler in the pass catches. `main` records it as a FAILED red naming the exception (`run_build_gates._recording_failure`) before it propagates with its traceback: by hand in the journal, clearing the green over the same content, and under a cycle on the `[check]` line the cycle files."""
        allow = tmp_path / "contact-allow.yaml"
        allow.write_text("- why: no signature\n")
        monkeypatch.setattr(run_build, "CONTACT_ALLOW_YAML", allow)
        crate_glyph_chain = run_build.crate_glyph_chain
        ran = self._reuse(monkeypatch, {})
        self._build(monkeypatch, tmp_path, ran)
        monkeypatch.setattr(run_build, "crate_glyph_chain", crate_glyph_chain)
        monkeypatch.setattr(
            run_build.glyph_chain_exec,
            "run",
            lambda spec, request, timings=False: pytest.fail(
                "the build crate ran over an allow-list that does not read"
            ),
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
    """`--kern-only` recompiles the font over the build on disk after an edit that moved only kern blocks. It stands on a Stage A record that matches the sources, which it carries forward and never writes, and it runs the glyph chain beside engine/out/build, replacing the build's files only once read-back has passed."""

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
        monkeypatch.setattr(run_build, "_collect_glyph_chain", lambda: None)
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
        """Stubs the glyph chain: it writes a new font, kern assignment and summary into the directory it is handed, then raises `error` when one is given, as a kern error or a read-back divergence would after the compile. The pass hands it the tables' stamp and the build's directory as the one the build crate reads the tables from, and the chain compiles the font whole."""

        def chain(spec, tables, out_dir, commit, inputs, *, tables_dir=None):
            ran.append(out_dir)
            assert (inputs, tables_dir) == ("fp", run_build.OUT_DIR)
            (out_dir / "Senior-Regular.otf").write_bytes(b"new font")
            (out_dir / "kern-classes.json").write_text("new classes\n")
            if error is not None:
                raise error
            summary = {
                "defect_errors": [],
                "font": str(out_dir / "Senior-Regular.otf"),
                "bold_font": str(out_dir / run_build.BOLD_FONT),
            }
            (out_dir / "pipeline_summary.json").write_text(json.dumps(summary))
            return summary

        monkeypatch.setattr(run_build, "_run_glyph_chain", chain)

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
            run_build.kern.KernError([("E-KERN-UNMATCHED", "qsNo.yaml:kern[0] matches no break")]),
            run_build.readback.ReadbackError("1 read-back divergence(s)"),
            run_build.glyph_facts.GlyphFactsError("the glyph-facts sidecar does not cover the font"),
            run_build.readback_exec.ReadbackRunError(
                "Senior-Regular.otf: its GSUB table holds FeatureVariations"
            ),
            run_build.emit_gpos.KernPlanError("qsTea.half has an entry anchor"),
            run_build.emit_gsub.EmitError("feature fold conflict at ('qsTea',)"),
            run_build.glyph_chain_exec.GlyphChainError("cell label 'qsTea.x' exceeds 63 bytes"),
        ],
        ids=["kern-error", "readback", "coverage", "readback-refusal", "kern-plan", "emit", "crate-refusal"],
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
        """A binary that cannot answer, as a missing or broken one cannot (`glyph_chain_exec.GlyphChainAnswerError`), is no error of the sources: the pass does not report it red itself but lets it propagate with its traceback, as a full build does, for `run_build_gates.main` to record (`_recording_failure`). The chain ran beside the build, so nothing under it changes."""
        failure = run_build.glyph_chain_exec.GlyphChainAnswerError(
            "the build binary exited -9 on glyph-chain: "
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
        self, monkeypatch, tmp_path
    ):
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
        assert (out / fingerprint.STAGE_A_FILENAME).read_bytes() == record_bytes
        assert not run_build.kern_only_staging().exists()
        record = ac.read_green_record(store)
        assert record is not None and record["fingerprint"] == "fp-now"

    def test_a_passing_chain_leaves_the_kern_inventory_in_place(self, monkeypatch, tmp_path):
        """A kern-only pass hands the glyph chain no stamp for the kern inventory, which depends on no kern block (engine/pipeline/kern_inventory.py), so the chain writes none into the staging directory, and the publish, which moves only what the chain wrote, leaves the build's `kern-inventory.json` as it was: the same bytes and the same file."""
        out, _files, _store = self._world(monkeypatch, tmp_path)
        inventory = out / run_build.kern_inventory.KERN_INVENTORY_JSON
        inventory.write_text('{"format": "ams-kern-inventory/1"}\n')
        before = inventory.stat()
        ran: list = []
        self._chain(monkeypatch, ran)
        run_build.kern_only_run(started=time.perf_counter())
        assert (out / "Senior-Regular.otf").read_bytes() == b"new font"
        after = inventory.stat()
        assert inventory.read_text() == '{"format": "ams-kern-inventory/1"}\n'
        assert (after.st_ino, after.st_mtime_ns) == (before.st_ino, before.st_mtime_ns)

    def test_a_stage_a_input_edited_while_it_ran_publishes_nothing(self, monkeypatch, tmp_path):
        out, _files, _store = self._world(monkeypatch, tmp_path)
        ran: list = []
        self._chain(monkeypatch, ran)
        calls = iter([dict(STAGE_A), {**STAGE_A, "data": "edited mid-run"}])
        monkeypatch.setattr(run_build.fingerprint, "stage_a", lambda repo_root: next(calls))
        before = self._snapshot(out)
        with pytest.raises(SystemExit, match="changed while --kern-only ran"):
            run_build.kern_only_run(started=time.perf_counter())
        assert self._snapshot(out) == before
