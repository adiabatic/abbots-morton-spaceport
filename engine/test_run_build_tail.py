"""Tests for the end of `run_build.run`: the table-only branch (the string replay, the witness stage, the shipped-order walks) running beside the glyph chain, the window packing, which reads each payload through a pipe while the crate writes it, writes its part, and commits its windows head after the crate's clean exit, and the join that decides the gate. The build reports the first failure in serial order, whatever the glyph chain made of the tables. The witness stage runs after the replay. The Manual-pin gate runs on the calling thread while the branch is still running, and the branch's first failure decides the build even when every summary on disk passes. Every stage that runs the crate, spawns a process or compiles a font is stubbed with a barrier or a recorder; the packing tests build the mini fixture's real tables, because the packer is what they test."""

import dataclasses
import functools
import gzip
import itertools
import json
import os
import shutil
import stat
import subprocess
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.pipeline import (
    compile_exec,
    conform,
    emit_exec,
    fixtures,
    glyph_chain_exec,
    kernel_exec,
    output_sink,
    readback_exec,
    row_delta,
    run_build,
    run_build_gates,
    spec_load,
)
from engine.pipeline import table as table_module
from engine.tools import artifact_cycle as ac
from engine.tools import cycle_paths
from engine.tools import cycle_timings as ct

SPEC = fixtures.mini_spec()
STAMP = "tail-test"
CONFIGS = conform.SETTLEMENT_CONFIGS
MACHINE_48_GIB = 51_539_607_552
TABLES = {config: (SimpleNamespace(rules=()), SimpleNamespace(rows=())) for config in CONFIGS}
GREEN_REPLAY = {"pass": True, "error": None, "max_length": run_build.REPLAY_MAX_LENGTH, "families": None}
GREEN_WITNESSES = {"pass": True, "failures": [], "configs": {}}
GREEN_EMITTED = {"pass": True, "error": None, "configs": {}}
RED_REPLAY = {**GREEN_REPLAY, "pass": False, "error": "(qsPea, …) settlement says one thing"}
RED_WITNESSES = {**GREEN_WITNESSES, "pass": False, "failures": ["default rule 0: never fires"]}
RED_EMITTED = {**GREEN_EMITTED, "pass": False, "error": "default: row (qsPea, …) answered by rule 3"}


def _crate_answer(
    configs, emit=None, piped=(), refused=None, compile=None, compile_refused=None, **summary
) -> SimpleNamespace:
    """What the build crate's glyph chain answers over `configs` when it mints nothing (`emit_exec.Ran`): no glyph in any group, empty texts, a summary whose fields `summary` replaces, with `emit` an emission of empty texts, one through each pipe `piped` names, with the contexts `emit` asks for, or the refusal `refused`, and with `compile` the compile's answer: no font when the emission refused, the refusal `compile_refused`, or the fonts written."""
    decided = {
        "configs": list(configs),
        "rules_per_config": {config: 0 for config in configs},
        "settled_cell_glyphs": 0,
        "total_glyphs": 0,
        "kern_facing_pairs": 0,
        **{key: [] for key in glyph_chain_exec.DEFECT_SUMMARY_KEYS},
        "variation_sequences": [],
        **summary,
    }
    chain = SimpleNamespace(
        glyphs={group: {} for group in glyph_chain_exec.GLYPH_GROUPS},
        ss10_copies={},
        cosmetic_substitutions={},
        variation_sequences={},
        texts={file: "" for file in glyph_chain_exec.ANSWERABLE},
        summary=decided,
    )
    emission = None
    if refused is not None:
        emission = emit_exec.Emission(refused=refused)
    elif emit is not None:
        emission = emit_exec.Emission(
            texts={name: "" for name in emit["answered"]},
            contexts={config: "" for config in configs} if emit["contexts"] else {},
            piped={name: b"" for name in piped},
        )
    compiled = None
    if compile is not None:
        if refused is not None:
            compiled = compile_exec.ChainCompile(skipped=True)
        elif compile_refused is not None:
            compiled = compile_exec.ChainCompile(refused=compile_refused)
        else:
            compiled = compile_exec.ChainCompile(compiled=compile_exec.Compiled(()))
    return SimpleNamespace(
        chain=chain,
        emission=emission,
        stderr="",
        peaks=run_build.ReapedPeaks(None, None),
        compiled=compiled,
    )


def _answer(report: dict, coverage: str | None = None, resident: int | None = None) -> readback_exec.Answer:
    """The answer the build crate's read-back gives for `report`, with the coverage message `coverage` and the process's resident peak `resident`."""
    return readback_exec.Answer(
        json.dumps(report, indent=2) + "\n", report, coverage, run_build.ReapedPeaks(resident, None)
    )


# The intent the stubbed `font_intent.senior` answers, which the chain must hand read-back as it is.
INTENT = run_build.font_intent.FontIntent({".notdef": 350}, {0x20: "space"}, {})


@dataclasses.dataclass(frozen=True)
class IntentCall:
    """What the stubbed `font_intent.senior` was handed."""

    runes: list
    sources: object
    codepoints: dict


def _stub_readback(
    monkeypatch,
    events,
    report: dict,
    message: str | None = None,
    refusal: str | None = None,
    failure: Exception | None = None,
    on_call=None,
):
    """Stubs the build crate's read-back to answer `report` and the coverage message `message`, to refuse with `refusal`, or to fail with `failure`, recording what it was handed in `events` and calling `on_call` first."""

    def verify(font, plan, *, bold=None, variation_sequences=None, coverage=None, intent=None):
        if on_call is not None:
            on_call()
        events.append(SimpleNamespace(font=font, plan=plan, bold=bold, coverage=coverage, intent=intent))
        if refusal is not None:
            raise readback_exec.ReadbackRunError(refusal)
        if failure is not None:
            raise failure
        return _answer(report, message, 120_000_000)

    monkeypatch.setattr(run_build.readback_exec, "verify", verify)


def _stub_chain(
    monkeypatch,
    events,
    *,
    on_readback=None,
    readback_pass=True,
    refused=None,
    compile_refused=None,
    **summary,
):
    """Stubs the glyph chain: the build crate mints nothing and answers a summary whose fields `summary` replaces and an emission of empty texts, or the emission's refusal `refused`, having waited for each configuration's pack, and its compile, unless the emission or the compile (`compile_refused`) refuses, writes a placeholder file at Regular's path; every other stage returns an empty value, and the read-back calls `on_readback` and passes or fails according to `readback_pass`."""

    def crate(
        spec,
        tables_dir,
        configs,
        inputs,
        *,
        answered=(),
        ready=None,
        timings=False,
        emit=None,
        compile=None,
        piped=(),
    ):
        for config in configs:
            if ready is not None:
                ready(config)
        if compile is not None and refused is None and compile_refused is None:
            events.append("compile")
            Path(compile["outputs"]["regular"]).write_bytes(b"not a font")
        return _crate_answer(configs, emit, piped, refused, compile, compile_refused, **summary)

    monkeypatch.setattr(run_build, "crate_glyph_chain", crate)
    sources = run_build.font_intent.FontSources({}, {}, {})
    monkeypatch.setattr(run_build.font_intent, "load_sources", lambda: sources)

    def senior(runes, font_sources, codepoints):
        events.append(IntentCall(list(runes), font_sources, dict(codepoints)))
        return INTENT

    monkeypatch.setattr(run_build.font_intent, "senior", senior)
    monkeypatch.setattr(
        run_build.glyph_facts,
        "publish",
        lambda out_dir, text: events.append("glyph_facts") or out_dir / "facts",
    )
    monkeypatch.setattr(
        run_build.kern_inventory,
        "write_inventory",
        lambda *_args, **_kwargs: run_build.kern_inventory.InventoryOutcome(kept=True),
    )
    _stub_readback(
        monkeypatch,
        events,
        {
            "pass": readback_pass,
            "divergences": [] if readback_pass else ["a divergence"],
            "divergence_count": 0 if readback_pass else 1,
        },
        on_call=on_readback,
    )


def _stub_gates(
    monkeypatch,
    events,
    *,
    replay=GREEN_REPLAY,
    witnesses=GREEN_WITNESSES,
    emitted=GREEN_EMITTED,
    on_replay=None,
    on_witnesses=None,
    on_emitted=None,
):
    """Stubs the three table-only stages as recorders: each appends its start and end to `events`, calls its hook in between, and returns the summary it was given. The witness stage is stubbed where the branch runs it (`run_rule_witnesses`), so no crate process starts, and its stub reports a peak of zero. The table build is stubbed too, so no crate runs."""
    monkeypatch.setattr(
        run_build,
        "build_tables",
        lambda spec, out_dir=None, inputs=None, kernel_threads=None, packing=None, scratch_beside_default=None, reuse=None: (
            TABLES,
            {},
        ),
    )

    def run_replay_strings(spec, out_dir, inputs, replay_threads=None, imports=None):
        events.append("replay:start")
        if on_replay is not None:
            on_replay()
        events.append("replay:done")
        return dict(replay)

    def run_rule_witnesses(spec, tables, out_dir):
        events.append("witnesses:start")
        if on_witnesses is not None:
            on_witnesses()
        events.append("witnesses:done")
        return dict(witnesses), 0

    def run_emitted_order(shipped, out_dir, ready=None):
        for config in shipped.contexts:
            if ready is not None:
                ready(config)
        events.append("emitted:start")
        if on_emitted is not None:
            on_emitted()
        events.append("emitted:done")
        return dict(emitted)

    monkeypatch.setattr(run_build, "run_replay_strings", run_replay_strings)
    monkeypatch.setattr(run_build, "run_rule_witnesses", run_rule_witnesses)
    monkeypatch.setattr(run_build, "run_emitted_order", run_emitted_order)


def _run(tmp_path, **rest):
    return run_build.run(out_dir=tmp_path, spec=SPEC, inputs=STAMP, **rest)


def _shipped(tables) -> run_build.ShippedOrder:
    """The shipped order and every configuration's context over the mini fixture's `tables`, as the build hands them to the walks."""
    return run_build.ShippedOrder(
        fixtures.emitted_order_tsv(SPEC, tables).encode(),
        {config: fixtures.emitted_context_tsv(SPEC, config, tables[config][0]).encode() for config in tables},
    )


class TestTheBranches:
    def test_the_replay_the_walk_and_the_read_back_are_in_flight_at_once(self, monkeypatch, tmp_path):
        """The replay, the shipped-order walk, and the read-back of the fonts the chain compiled wait on one three-party barrier, so if any two ran one after the other the barrier would time out and the test would fail instead of hanging."""
        events: list = []
        barrier = threading.Barrier(3, timeout=20)
        _stub_chain(monkeypatch, events, on_readback=barrier.wait)
        _stub_gates(monkeypatch, events, on_replay=barrier.wait, on_emitted=barrier.wait)
        summary, gates = _run(tmp_path)
        try:
            gates.join()
        finally:
            gates.close()
        assert summary["configs"] == list(CONFIGS)
        assert not barrier.broken

    def test_a_build_whose_summaries_come_out_the_same_leaves_the_glyph_chains_summaries_in_place(
        self, monkeypatch, tmp_path
    ):
        """A second build over the same tables writes the same `pipeline_summary.json` and `readback_summary.json`, so both stay in place, each keeping its inode and its modification time, here set long ago so that any write would move it."""
        events: list = []
        _stub_chain(monkeypatch, events)
        _stub_gates(monkeypatch, events)
        summaries = [tmp_path / "pipeline_summary.json", tmp_path / "readback_summary.json"]

        def build() -> None:
            _summary, gates = _run(tmp_path)
            try:
                gates.join()
            finally:
                gates.close()

        build()
        for path in summaries:
            os.utime(path, ns=(1_000_000_000, 1_000_000_000))
        kept = [(path.stat().st_ino, 1_000_000_000) for path in summaries]
        build()
        assert [(path.stat().st_ino, path.stat().st_mtime_ns) for path in summaries] == kept

    def test_the_witness_stage_starts_after_the_replay_has_returned(self, monkeypatch, tmp_path):
        """The witness stage waits for the replay, so a table the replay finds incomplete fails on that finding, even though the walk runs beside both."""
        events: list = []
        _stub_chain(monkeypatch, events)
        _stub_gates(monkeypatch, events, on_replay=lambda: time.sleep(0.2))
        _summary, gates = _run(tmp_path)
        try:
            gates.join()
        finally:
            gates.close()
        assert events.index("replay:done") < events.index("witnesses:start")

    def test_a_red_replay_runs_no_witness_stage(self, monkeypatch, tmp_path):
        events: list = []
        _stub_chain(monkeypatch, events)
        _stub_gates(monkeypatch, events, replay=RED_REPLAY)
        _summary, gates = _run(tmp_path)
        try:
            with pytest.raises(SystemExit, match="tables incomplete"):
                gates.join()
        finally:
            gates.close()
        assert "witnesses:start" not in events
        assert "emitted:done" in events

    def test_run_returns_its_summary_and_a_handle_without_joining(self, monkeypatch, tmp_path):
        """`run` returns after the glyph chain finishes while the branch is still blocked, and the caller joins the branch through the returned handle."""
        events: list = []
        parked = threading.Event()
        _stub_chain(monkeypatch, events)
        _stub_gates(monkeypatch, events, on_emitted=parked.wait)
        summary, gates = _run(tmp_path)
        assert "compile" in events and "emitted:done" not in events
        assert (tmp_path / "pipeline_summary.json").is_file()
        assert summary["font"] == str(tmp_path / "Senior-Regular.otf")
        parked.set()
        gates.join()
        gates.close()
        assert "emitted:done" in events

    def test_a_build_writes_the_kern_inventory_once_read_back_has_passed_for_the_tables_it_built(
        self, monkeypatch, tmp_path
    ):
        """The build hands the kern inventory its tables, their stamp and the namer dot's drawings after read-back (`kern_inventory.write_inventory`, which keeps a file already stamped for them, and otherwise has the build binary put the document in place), and a build whose read-back fails writes none. The position check is the gates' (`run_build_gates.kern_inventory_check_failure`), so the build runs no sweep binary."""
        events: list = []
        written: list = []
        _stub_chain(monkeypatch, events)

        def write_inventory(spec, tables_dir, configs, inputs, out_dir, *, namer_dots):
            written.append((tables_dir, tuple(configs), inputs, out_dir, namer_dots, list(events)))
            return run_build.kern_inventory.InventoryOutcome(kept=True)

        monkeypatch.setattr(run_build.kern_inventory, "write_inventory", write_inventory)
        _stub_gates(monkeypatch, events)
        _summary, gates = _run(tmp_path)
        gates.join()
        gates.close()
        assert written == [
            (tmp_path, tuple(CONFIGS), STAMP, tmp_path, run_build.namer_dot_glyphs(), written[0][5])
        ]
        assert "compile" in written[0][5]
        written.clear()
        _stub_chain(monkeypatch, events, readback_pass=False)
        monkeypatch.setattr(
            run_build.kern_inventory, "write_inventory", lambda *args, **kwargs: written.append(args)
        )
        with pytest.raises(run_build.readback.ReadbackError):
            _run(tmp_path)
        assert written == []


class TestTheReadbackRecord:
    @pytest.mark.parametrize("passed", [True, False])
    def test_the_readback_line_carries_the_commit_and_the_figures_even_when_read_back_fails(
        self, monkeypatch, tmp_path, capsys, passed
    ):
        """The `[t] readback` line ends with the commit `run` took before the build, the settlement lookup's figures from the read-back report and the read-back process's resident peak, and is kept for run_build's check line. A failed read-back prints the line before it raises, so a build that falls through the headroom floor still records its figures."""
        events: list = []
        _stub_chain(monkeypatch, events)
        report = {
            "pass": passed,
            "checked": {
                "gsub_budget": {
                    "lookups": 549,
                    "subtable_offset_headroom": 27_997,
                    "largest_group_rule_bytes": 33_542,
                },
                "settle_rules": 29_214,
                "settle_subtable_formats": {"format2": 2_298, "format3": 927},
            },
            "divergences": [] if passed else ["gsub budget: under the floor"],
            "divergence_count": 0 if passed else 1,
        }
        _stub_readback(monkeypatch, events, report)
        monkeypatch.setattr(run_build, "head_commit", lambda root=run_build.REPO_ROOT: "95521363")
        _stub_gates(monkeypatch, events)
        if passed:
            _summary, gates = _run(tmp_path)
            gates.join()
            gates.close()
        else:
            with pytest.raises(run_build.readback.ReadbackError):
                _run(tmp_path)
        (line,) = [
            phase for phase in ct.parse_inner_timings(capsys.readouterr().out) if phase["label"] == "readback"
        ]
        del line["elapsed_s"]
        assert line == {
            "label": "readback",
            "commit": "95521363",
            "settle_format2": 2_298,
            "settle_format3": 927,
            "subtable_offset_headroom": 27_997,
            "gsub_lookups": 549,
            "settle_rules": 29_214,
            "largest_group_rule_bytes": 33_542,
            "rss_gb": 0.12,
        }
        assert ct.parse_inner_timings(run_build._build_phase_lines[-1])[0]["commit"] == "95521363"


class TestWhatARedChainLeaves:
    """The build crate reads the font data before its stages run, so a font-data error it refuses stops the chain with nothing written, as a kern error stops it; the chain writes `kern.tsv` before it raises the emission's refusal, so a refused emission leaves `kern.tsv` written and nothing else, the crate having written no emitted text and compiled nothing; and a refused compile leaves `kern.tsv` written and no font, once the shipped order is handed on. A chain that stops before its emission hands over the shipped order runs no shipped-order walk, and the build does not wait on one."""

    def _chain(self, tmp_path):
        return run_build._run_glyph_chain(SPEC, TABLES, tmp_path, None, STAMP)

    def test_a_font_data_error_writes_nothing(self, monkeypatch, tmp_path):
        events: list = []
        _stub_chain(monkeypatch, events)

        def crate(spec, tables_dir, configs, inputs, **rest):
            assert rest["compile"]["glyph_files"] and rest["emit"]["midword"] is None
            raise glyph_chain_exec.GlyphChainError("glyph_data/latin.yaml:3: a glyph file that does not read")

        monkeypatch.setattr(run_build, "crate_glyph_chain", crate)
        with pytest.raises(glyph_chain_exec.GlyphChainError, match="a glyph file that does not read"):
            self._chain(tmp_path)
        assert list(tmp_path.iterdir()) == []

    def test_a_refused_compile_leaves_kern_tsv_written_and_no_font(self, monkeypatch, tmp_path):
        events: list = []
        _stub_chain(monkeypatch, events, compile_refused="the feature text: 3:7: unknown glyph qsMissing")
        with pytest.raises(compile_exec.FontCompileError, match="unknown glyph qsMissing"):
            self._chain(tmp_path)
        assert [path.name for path in tmp_path.iterdir()] == ["kern.tsv"]
        assert "compile" not in events
        assert run_build.failure_text(compile_exec.FontCompileError("x")) == "FontCompileError: x"

    @pytest.mark.parametrize(
        ("refused", "raised"),
        [
            (("KernPlanError", "qsTea.half has an entry anchor"), run_build.emit_gpos.KernPlanError),
            (("EmitError", "feature fold conflict at ('qsTea',)"), run_build.emit_gsub.EmitError),
        ],
    )
    def test_a_refused_emission_leaves_kern_tsv_written(self, monkeypatch, tmp_path, refused, raised):
        events: list = []
        _stub_chain(monkeypatch, events, refused=refused)
        with pytest.raises(raised, match=refused[1][:20]):
            self._chain(tmp_path)
        assert [path.name for path in tmp_path.iterdir()] == ["kern.tsv"]

    @pytest.mark.parametrize("stop", ["refusal", "crate"])
    def test_a_chain_that_stops_before_its_emission_hands_over_the_order_runs_no_walk(
        self, monkeypatch, tmp_path, stop
    ):
        """A refused emission, or a crate that fails before it answers, leaves the walks no order: the branch's walk stage ends without walking, and `run` raises the chain's failure once the branch is done instead of waiting on a handoff that never comes."""
        events: list = []
        _stub_chain(monkeypatch, events, refused=("KernPlanError", "qsTea.half has an entry anchor"))
        _stub_gates(monkeypatch, events)
        raised: type[BaseException] = run_build.emit_gpos.KernPlanError
        if stop == "crate":

            def crate(spec, tables_dir, configs, inputs, **rest):
                raise glyph_chain_exec.GlyphChainError("cell label 'qsTea.x' exceeds 63 bytes")

            monkeypatch.setattr(run_build, "crate_glyph_chain", crate)
            raised = glyph_chain_exec.GlyphChainError
        with pytest.raises(raised):
            _run(tmp_path)
        assert "replay:done" in events and "witnesses:done" in events
        assert "emitted:start" not in events


class TestTheReadBack:
    """After the compile the chain reads the fonts back in the build crate (`readback_exec.verify`), handing it the plan's bytes as the emission piped them, Regular, Bold, the variation sequences, the sidecar with the runes, and the build's intent, which it computes after the compile from the glyphs the chain minted, the glyph files as `font_intent.load_sources` reads them and the runes' code points (`font_intent.senior`), never from the font, then writes `readback_summary.json`, raises `ReadbackError` on a report that does not pass, writes `kern-classes.json`, raises `GlyphFactsError` from the coverage message, and writes the sidecar, in that order. A font the crate refuses, or a binary that gives no answer, stops the chain with a summary that does not pass in place of any earlier one, and nothing else after the compile written."""

    def _chain(self, tmp_path):
        return run_build._run_glyph_chain(SPEC, TABLES, tmp_path, None, STAMP)

    def _written(self, tmp_path) -> list[str]:
        return sorted(path.name for path in tmp_path.iterdir() if path.is_file())

    def test_a_passing_report_writes_the_summary_the_classes_and_the_sidecar(self, monkeypatch, tmp_path):
        events: list = []
        _stub_chain(monkeypatch, events)
        self._chain(tmp_path)
        (call,) = [event for event in events if isinstance(event, SimpleNamespace)]
        assert (call.font, call.plan, call.bold, call.coverage, call.intent) == (
            tmp_path / "Senior-Regular.otf",
            b"",
            tmp_path / run_build.BOLD_FONT,
            ("", SPEC.runes),
            INTENT,
        )
        (computed,) = [event for event in events if isinstance(event, IntentCall)]
        assert computed.runes == [] and computed.sources == run_build.font_intent.FontSources({}, {}, {})
        assert computed.codepoints == {name: rune.codepoint for name, rune in SPEC.runes.items()}
        assert events.index("compile") < events.index(computed) < events.index(call)
        assert events.index(call) < events.index("glyph_facts")
        report = json.loads((tmp_path / "readback_summary.json").read_text())
        assert report["pass"] is True
        assert {"readback_summary.json", "kern-classes.json", "pipeline_summary.json"} <= set(
            self._written(tmp_path)
        )

    def test_the_chain_removes_a_layout_base_a_checkout_still_holds(self, monkeypatch, tmp_path):
        """A `Senior-Regular.layout-base.json` beside the fonts is a file nothing writes or reads, so the chain removes it once it has compiled the fonts, and a chain whose compile refuses leaves it."""
        events: list = []
        leftover = tmp_path / run_build.LAYOUT_BASE_LEFTOVER
        leftover.write_text("{}\n")
        _stub_chain(monkeypatch, events, compile_refused="the feature text: 3:7: unknown glyph qsMissing")
        with pytest.raises(compile_exec.FontCompileError):
            self._chain(tmp_path)
        assert leftover.is_file()
        _stub_chain(monkeypatch, events)
        self._chain(tmp_path)
        assert not leftover.exists()

    def test_a_failing_report_writes_the_summary_and_nothing_after_it(self, monkeypatch, tmp_path):
        events: list = []
        _stub_chain(monkeypatch, events, readback_pass=False)
        with pytest.raises(
            run_build.readback.ReadbackError,
            match=r"^1 read-back divergence\(s\) between the compiled font and the plan; see ",
        ):
            self._chain(tmp_path)
        assert "readback_summary.json" in self._written(tmp_path)
        assert "kern-classes.json" not in self._written(tmp_path)
        assert "glyph_facts" not in events

    def test_a_sidecar_that_does_not_cover_the_font_is_raised_after_the_classes_are_written(
        self, monkeypatch, tmp_path
    ):
        events: list = []
        _stub_chain(monkeypatch, events)
        message = (
            "the glyph-facts sidecar does not cover the font: facts for 1 glyph(s) the font lacks, ['qsGone']"
        )
        _stub_readback(monkeypatch, events, {"pass": True, "divergences": [], "divergence_count": 0}, message)
        with pytest.raises(run_build.glyph_facts.GlyphFactsError) as raised:
            self._chain(tmp_path)
        assert str(raised.value) == message
        assert isinstance(raised.value, run_build.readback.ReadbackError)
        assert {"readback_summary.json", "kern-classes.json"} <= set(self._written(tmp_path))
        assert "glyph_facts" not in events and "pipeline_summary.json" not in self._written(tmp_path)

    def test_a_font_the_crate_refuses_leaves_a_summary_that_says_so(self, monkeypatch, tmp_path):
        events: list = []
        _stub_chain(monkeypatch, events)
        refusal = "Senior-Regular.otf: its GSUB table holds FeatureVariations"
        _stub_readback(monkeypatch, events, {}, refusal=refusal)
        (tmp_path / "readback_summary.json").write_text('{\n  "pass": true\n}\n')
        with pytest.raises(readback_exec.ReadbackRunError, match="FeatureVariations"):
            self._chain(tmp_path)
        report = json.loads((tmp_path / "readback_summary.json").read_text())
        assert report == {
            "pass": False,
            "font": str(tmp_path / "Senior-Regular.otf"),
            "refused": refusal,
            "checked": {},
            "divergences": [],
            "divergence_count": 0,
        }
        assert "kern-classes.json" not in self._written(tmp_path)
        assert "glyph_facts" not in events
        assert (
            run_build.failure_text(readback_exec.ReadbackRunError("a refusal"))
            == "ReadbackRunError: a refusal"
        )

    def test_a_binary_that_gives_no_answer_leaves_a_summary_that_says_so(self, monkeypatch, tmp_path):
        events: list = []
        _stub_chain(monkeypatch, events)
        failure = run_build.build_exec.RunError("the build binary exited -11 on readback: ")
        _stub_readback(monkeypatch, events, {}, failure=failure)
        with pytest.raises(run_build.build_exec.RunError, match="exited -11"):
            self._chain(tmp_path)
        report = json.loads((tmp_path / "readback_summary.json").read_text())
        assert (report["pass"], report["error"], "refused" in report) == (False, str(failure), False)
        assert "kern-classes.json" not in self._written(tmp_path)


class TestTheGlyphChainCollect:
    def test_one_collect_follows_the_glyph_chain_and_records_the_level_it_leaves(
        self, monkeypatch, tmp_path, capsys
    ):
        """`run` collects the glyph chain's cyclic garbage once, on the calling thread, after the chain has returned and before `run` returns, and its `[t] glyph_chain_collect` line carries the resident set the collect leaves, the level the process carries for the rest of the run."""
        events: list = []
        _stub_chain(monkeypatch, events)
        _stub_gates(monkeypatch, events)
        caller = threading.current_thread()
        monkeypatch.setattr(
            run_build.gc,
            "collect",
            lambda *_: events.append(("collect", threading.current_thread() is caller)) or 0,
        )
        monkeypatch.setattr(run_build, "current_rss_bytes", lambda: 451_000_000)
        _summary, gates = _run(tmp_path)
        collected = [event for event in events if isinstance(event, tuple)]
        try:
            gates.join()
        finally:
            gates.close()
        assert collected == [("collect", True)] and events.index("compile") < events.index(collected[0])
        (line,) = [
            phase
            for phase in ct.parse_inner_timings(capsys.readouterr().out)
            if phase["label"] == "glyph_chain_collect"
        ]
        assert line["rss_now_gb"] == 0.45


class TestTheReplayScope:
    @pytest.mark.parametrize(
        ("families", "scope"), [(None, "full"), (["qsTea"], "narrowed"), ([], "narrowed")]
    )
    def test_the_replay_line_names_whether_every_text_was_walked(
        self, monkeypatch, tmp_path, capsys, families, scope
    ):
        """The `[t] replay_strings` line says `scope=full` when the replay walked every text and `scope=narrowed` when it walked the texts of some runes or of none, beside its peak."""
        events: list = []
        _stub_chain(monkeypatch, events)
        _stub_gates(monkeypatch, events, replay={**GREEN_REPLAY, "families": families})
        _summary, gates = _run(tmp_path)
        try:
            gates.join()
        finally:
            gates.close()
        (line,) = [
            phase
            for phase in ct.parse_inner_timings(capsys.readouterr().out)
            if phase["label"] == "replay_strings"
        ]
        assert line["scope"] == scope
        assert "rss_gb" in line


class TestTheFirstRed:
    def test_a_red_replay_beats_a_red_readback(self, monkeypatch, tmp_path):
        events: list = []
        _stub_chain(monkeypatch, events, readback_pass=False)
        _stub_gates(monkeypatch, events, replay=RED_REPLAY)
        with pytest.raises(SystemExit, match="tables incomplete"):
            _run(tmp_path)

    def test_a_red_witness_stage_beats_a_red_readback(self, monkeypatch, tmp_path):
        events: list = []
        _stub_chain(monkeypatch, events, readback_pass=False)
        _stub_gates(monkeypatch, events, witnesses=RED_WITNESSES)
        with pytest.raises(conform.WitnessError, match="certificate does not fire"):
            _run(tmp_path)

    def test_a_red_walk_beats_a_red_readback(self, monkeypatch, tmp_path):
        events: list = []
        _stub_chain(monkeypatch, events, readback_pass=False)
        _stub_gates(monkeypatch, events, emitted=RED_EMITTED)
        with pytest.raises(SystemExit, match="shipped settlement order"):
            _run(tmp_path)

    def test_a_green_branch_lets_the_chain_report_its_own_red(self, monkeypatch, tmp_path):
        events: list = []
        _stub_chain(monkeypatch, events, readback_pass=False)
        _stub_gates(monkeypatch, events)
        with pytest.raises(run_build.readback.ReadbackError):
            _run(tmp_path)

    def test_a_red_readback_names_the_total_count_rather_than_the_trimmed_list_length(
        self, monkeypatch, tmp_path
    ):
        events: list = []
        _stub_chain(monkeypatch, events, readback_pass=False)
        _stub_readback(
            monkeypatch,
            events,
            {"pass": False, "divergences": ["a divergence", "… and 199 more"], "divergence_count": 200},
        )
        _stub_gates(monkeypatch, events)
        with pytest.raises(run_build.readback.ReadbackError, match=r"^200 read-back divergence\(s\)"):
            _run(tmp_path)

    def test_a_red_replay_beats_a_red_walk_at_the_join(self, monkeypatch, tmp_path):
        events: list = []
        _stub_chain(monkeypatch, events)
        _stub_gates(monkeypatch, events, replay=RED_REPLAY, emitted=RED_EMITTED)
        _summary, gates = _run(tmp_path)
        try:
            with pytest.raises(SystemExit, match="tables incomplete"):
                gates.join()
        finally:
            gates.close()

    def test_a_red_witness_stage_is_raised_at_the_join(self, monkeypatch, tmp_path):
        events: list = []
        _stub_chain(monkeypatch, events)
        _stub_gates(monkeypatch, events, witnesses=RED_WITNESSES)
        _summary, gates = _run(tmp_path)
        try:
            with pytest.raises(conform.WitnessError):
                gates.join()
        finally:
            gates.close()

    def test_a_red_walk_is_raised_at_the_join(self, monkeypatch, tmp_path):
        """A shipped-order failure is the branch's first red once the replay and the witness stage pass, and `join` raises it."""
        events: list = []
        _stub_chain(monkeypatch, events)
        _stub_gates(monkeypatch, events, emitted=RED_EMITTED)
        _summary, gates = _run(tmp_path)
        try:
            assert gates.first_red() is not None
            with pytest.raises(SystemExit, match="shipped settlement order"):
                gates.join()
        finally:
            gates.close()

    def test_a_branch_that_dies_before_its_stages_raises_its_error_at_the_join(self, monkeypatch, tmp_path):
        """If the branch raises before any stage, for example because its pool cannot start a walker thread, `join` raises the branch's error instead of blocking forever."""
        events: list = []
        _stub_chain(monkeypatch, events)
        _stub_gates(monkeypatch, events)

        def dying_branch(*args, **rest):
            raise RuntimeError("can't start new thread")

        monkeypatch.setattr(run_build, "_run_table_gates", dying_branch)
        _summary, gates = _run(tmp_path)
        try:
            with pytest.raises(RuntimeError, match="can't start new thread"):
                gates.join()
        finally:
            gates.close()


def _stub_main(monkeypatch, tmp_path, events, **gates):
    """Stubs what `run_build.full_run` calls around `run` (the Stage A capture, which reads files under engine/out, the keys, the spec, and the pin gate), points `run_build.OUT_DIR`, where the Stage A record is deleted and written, at `tmp_path`, and leaves `run` real, writing under `tmp_path`."""
    real_run = run_build.run
    monkeypatch.setattr(run_build, "OUT_DIR", tmp_path)
    monkeypatch.setattr(run_build.fingerprint, "stage_a", lambda root: {"data": "d", "pipeline_code": "p"})
    monkeypatch.setattr(run_build, "tables_inputs", lambda: STAMP)
    monkeypatch.setattr(run_build, "load_default_spec", lambda: SPEC)
    monkeypatch.setattr(run_build, "run_ligature_outgoing", lambda spec: {})
    monkeypatch.setattr(run_build.build_exec, "ensure_built", lambda: None)
    monkeypatch.setattr(ac, "run_build_skip_fingerprint", lambda root=None: "fp-tail")
    monkeypatch.setattr(ac, "run_build_skip_files", lambda root=None: {})
    monkeypatch.setattr(run_build, "run", functools.partial(real_run, tmp_path))
    monkeypatch.setattr(
        run_build_gates,
        "run_manual_pin_gate",
        lambda spec: {"pass": True, "disagreements": [], "pins_in_scope": 3, "replayed": 3},
    )
    monkeypatch.setattr(run_build_gates, "kern_inventory_check_failure", lambda out_dir, inputs, spec: None)
    _stub_chain(monkeypatch, events)
    _stub_gates(monkeypatch, events, **gates)


class TestMain:
    def test_a_red_witness_stage_is_the_builds_error(self, monkeypatch, tmp_path):
        events: list = []
        _stub_main(monkeypatch, tmp_path, events, witnesses=RED_WITNESSES)
        with pytest.raises(SystemExit, match="certificate does not fire"):
            run_build_gates.main([])

    def test_a_red_walk_under_a_green_chain_and_pin_gate_is_the_builds_error(self, monkeypatch, tmp_path):
        events: list = []
        _stub_main(monkeypatch, tmp_path, events, emitted=RED_EMITTED)
        with pytest.raises(SystemExit, match="shipped settlement order"):
            run_build_gates.main([])

    @pytest.mark.parametrize("cycle_owned", [True, False])
    def test_a_late_red_walk_cannot_leave_a_standalone_green(self, monkeypatch, tmp_path, cycle_owned):
        """The emitted-order stage waits until the Manual-pin gate writes a passing summary. Its failure then decides the CLI result even though both summaries pass; a standalone run invalidates its green, while a cycle child leaves the same record for its parent to invalidate."""
        events: list = []
        pins_written = threading.Event()
        store = tmp_path / "build-green.json"
        monkeypatch.setattr(cycle_paths, "BUILD_GREEN", store)
        ac.record_green(store, "fp-tail")
        before = store.read_bytes()
        if cycle_owned:
            monkeypatch.setenv(ct.CYCLE_RUN_ENV, "cafef00d1234")

        def emitted():
            assert pins_written.wait(timeout=20), "the emitted-order stage did not reach the pin gate"

        _stub_main(monkeypatch, tmp_path, events, emitted=RED_EMITTED, on_emitted=emitted)

        def pin_gate(spec):
            summary = {"pass": True, "disagreements": [], "pins_in_scope": 3, "replayed": 3}
            (tmp_path / "manual_pins_summary.json").write_text(json.dumps(summary))
            pins_written.set()
            return summary

        monkeypatch.setattr(run_build_gates, "run_manual_pin_gate", pin_gate)
        try:
            with pytest.raises(SystemExit, match="shipped settlement order"):
                run_build_gates.main([])
        finally:
            pins_written.set()
        summaries = [
            json.loads((tmp_path / name).read_text())
            for name in ("pipeline_summary.json", "manual_pins_summary.json")
        ]
        assert ac.evaluate_run_build_gate(*summaries).ok
        if cycle_owned:
            assert store.read_bytes() == before
            assert ct.load_checks(ct.JOURNAL) == []
        else:
            assert ac.read_green_record(store) is None
            checks = ct.load_checks(ct.JOURNAL)
            assert len(checks) == 1 and checks[0]["outcome"] == "red"
            assert "shipped settlement order" in checks[0]["failures"][0]

    @pytest.mark.parametrize("green", [True, False])
    def test_only_a_green_run_records_its_tables_for_reuse(self, monkeypatch, tmp_path, green):
        """A bare run writes the table-reuse record (`run_build.settle_table_reuse`) once the build gate passes, after the table-only branch and its packing are joined, and a run red at a later stage, here the shipped-order walk, writes none, so the next run builds its tables with the crate."""
        events: list = []
        settled: list = []
        _stub_main(monkeypatch, tmp_path, events, **({} if green else {"emitted": RED_EMITTED}))
        monkeypatch.setattr(
            run_build,
            "settle_table_reuse",
            lambda out_dir, reuse, spec: settled.append((out_dir, reuse, spec)),
        )
        if green:
            run_build_gates.main([])
        else:
            with pytest.raises(SystemExit, match="shipped settlement order"):
                run_build_gates.main([])
        if green:
            ((out_dir, reuse, spec),) = settled
            assert out_dir == tmp_path and isinstance(reuse, run_build.TableReuse) and spec is SPEC
            assert not reuse.force
        else:
            assert settled == []

    def test_a_red_replay_is_the_builds_error(self, monkeypatch, tmp_path):
        events: list = []
        _stub_main(monkeypatch, tmp_path, events, replay=RED_REPLAY)
        with pytest.raises(SystemExit, match="tables incomplete"):
            run_build_gates.main([])

    def test_a_red_replay_beats_a_defect_error(self, monkeypatch, tmp_path):
        events: list = []
        _stub_main(monkeypatch, tmp_path, events, replay=RED_REPLAY, on_replay=lambda: time.sleep(0.2))
        _stub_chain(monkeypatch, events, defect_errors=["D1 qsPea: a contact"])
        with pytest.raises(SystemExit, match="tables incomplete"):
            run_build_gates.main([])


def _gated_pack(monkeypatch, release):
    """Wraps `_pack_config` so each configuration's pack after the crate's exit, the staged head file's rename and its windows head's commit, waits on `release[config]` and then runs for real."""
    real = run_build._pack_config

    def pack(tables_dir, config, route, inputs, digest):
        assert release[config].wait(timeout=120)
        real(tables_dir, config, route, inputs, digest)

    monkeypatch.setattr(run_build, "_pack_config", pack)


def _windows_bytes(out_dir) -> dict[str, bytes]:
    """Every file under `out_dir` named for a configuration's windows rows, by name, with its bytes."""
    return {path.name: path.read_bytes() for path in sorted(out_dir.glob("windows-*"))}


def _committed_names(out_dir) -> list[str]:
    """The names a committed build leaves for every configuration's windows rows: its head, its head file and every part its head lists."""
    names = []
    for config in CONFIGS:
        head = table_module.windows_head(out_dir, config)
        names += [
            table_module.windows_head_path(out_dir, config).name,
            table_module.windows_head_file(out_dir, config).name,
            *(part.name for part in head.parts),
        ]
    return sorted(names)


def _outcome_within(seconds, call):
    """Run `call` on a thread and return what it raised, or None when it returned, failing instead of hanging when it has not finished within `seconds`."""
    raised: list[BaseException] = []

    def target():
        try:
            call()
        except BaseException as error:
            raised.append(error)

    thread = threading.Thread(target=target, daemon=True)
    thread.start()
    thread.join(seconds)
    assert not thread.is_alive(), f"no answer within {seconds} seconds"
    return raised[0] if raised else None


def _reference_pack(payload: bytes, path) -> bytes:
    """Pack `payload` from a plain file in one stream with the artifact's gzip settings (no file name, mtime 0, level 1), the reference a pipe reader's artifact must match, and return its bytes."""
    plain = path.with_name(path.name + ".plain")
    plain.write_bytes(payload)
    with (
        plain.open("rb") as source,
        path.open("wb") as raw,
        gzip.GzipFile(filename="", fileobj=raw, mode="wb", mtime=0, compresslevel=1) as packed,
    ):
        shutil.copyfileobj(source, packed, length=1 << 20)
    plain.unlink()
    return path.read_bytes()


class TestThePacking:
    def test_build_tables_returns_before_the_packing_and_the_deferred_bytes_match_the_blocking_ones(
        self, monkeypatch, tmp_path
    ):
        """With a `Packing` passed, `build_tables` returns while every configuration's pack is still blocked, so no head file has been renamed into place and no windows head committed, `close` waits until each is, and the files are byte-identical to what the blocking form writes."""
        blocking = tmp_path / "blocking"
        run_build.build_tables(SPEC, blocking, inputs=STAMP)
        release = {config: threading.Event() for config in CONFIGS}
        _gated_pack(monkeypatch, release)
        deferred = tmp_path / "deferred"
        packing = run_build.Packing(len(CONFIGS))
        answer: dict = {}
        builder = threading.Thread(
            target=lambda: answer.update(
                zip(
                    ("tables", "digests"),
                    run_build.build_tables(SPEC, deferred, inputs=STAMP, packing=packing),
                )
            )
        )
        builder.start()
        builder.join(timeout=300)
        assert not builder.is_alive(), "build_tables waited for a pack nothing had released"
        assert list(answer["tables"]) == list(CONFIGS)
        assert not list(deferred.glob("*.tsv.gz.head")) and not list(deferred.glob("*.head.json.gz"))
        for config in CONFIGS:
            release[config].set()
        packing.close()
        assert _windows_bytes(deferred) == _windows_bytes(blocking)
        assert sorted(_windows_bytes(deferred)) == _committed_names(deferred)
        assert not list(deferred.glob("*.tmp"))

    def test_close_raises_a_pack_failure_rather_than_swallowing_it(self, monkeypatch, tmp_path):
        """`close` raises the failure of a pack that raised, and a second `close` returns. Every pack refuses once its rename is done, and the build runs on the mini fixture narrowed to ·Tea, ·May and ·It (`spec_load.narrowed`), whose files are a small fraction of the whole fixture's."""
        real = run_build._pack_config

        def refuse(tables_dir, config, route, inputs, digest):
            real(tables_dir, config, route, inputs, digest)
            raise OSError(f"no room for {config}")

        monkeypatch.setattr(run_build, "_pack_config", refuse)
        packing = run_build.Packing(2)
        spec = spec_load.narrowed(SPEC, ("qsTea", "qsMay", "qsIt"))
        run_build.build_tables(spec, tmp_path, inputs=STAMP, packing=packing)
        with pytest.raises(OSError, match="no room"):
            packing.close()
        packing.close()

    def test_each_payload_reaches_its_artifact_through_a_pipe_that_stands_at_no_path(
        self, monkeypatch, tmp_path
    ):
        """While the crate writes each configuration's payload, nothing stands at the payload's path or anywhere in the build's directory for another process to open, neither a FIFO nor a plain payload, so a `cat` over `windows-*.tsv` run there then has nothing to open and takes no byte (#627: a FIFO at the payload's path lets such a reader take whole reads, and the build commit what is left). Each payload's reader runs the check once it has the head line, while the crate, whose payload is megabytes and so cannot all wait in the pipe, still runs, which a wait that reaps nothing (`WNOWAIT`) confirms, so the build still reaps it itself. Once the build returns, each configuration's head file and windows head are in place under the build's stamp over its base, and nothing else is left under a `windows-` name: no plain payload and no staged file."""
        spawned: list = []
        spawn = kernel_exec._spawn_kernel

        def spawn_kernel(arguments, **rest):
            process = spawn(arguments, **rest)
            spawned.append(process)
            return process

        checks: dict[str, tuple] = {}

        def check(config: str) -> None:
            standing = sorted(
                entry.name
                for entry in tmp_path.iterdir()
                if stat.S_ISFIFO(entry.lstat().st_mode)
                or (entry.name.startswith("windows-") and entry.name.endswith(".tsv"))
            )
            outsider = subprocess.run(
                ["/bin/sh", "-c", "cat windows-*.tsv"], cwd=tmp_path, capture_output=True, timeout=60
            )
            running = os.waitid(os.P_PID, spawned[-1].pid, os.WEXITED | os.WNOHANG | os.WNOWAIT) is None
            checks[config] = (
                running,
                standing,
                outsider.returncode != 0 and outsider.stdout == b"",
            )

        class Checked:
            """A payload's stream that runs the check once its head line has been read."""

            def __init__(self, stream, config: str) -> None:
                self._stream, self._config = stream, config

            def readline(self) -> bytes:
                line = self._stream.readline()
                if self._config not in checks:
                    check(self._config)
                return line

            def read(self, size: int, /) -> bytes:
                return self._stream.read(size)

        take = run_build._take_windows
        monkeypatch.setattr(kernel_exec, "_spawn_kernel", spawn_kernel)
        monkeypatch.setattr(
            run_build, "_take_windows", lambda stream, route: take(Checked(stream, route.config), route)
        )
        run_build.build_tables(SPEC, tmp_path, inputs=STAMP)
        assert checks == dict.fromkeys(CONFIGS, (True, [], True))
        for config in CONFIGS:
            assert table_module.read_windows_head(tmp_path, config)[0] == STAMP, config
        assert sorted(path.name for path in tmp_path.glob("windows-*")) == _committed_names(tmp_path)

    @pytest.mark.parametrize("failure", ["a reader fails", "the crate dies mid-write", "an interrupt"])
    def test_a_failed_or_interrupted_build_leaves_the_previous_head_file_head_and_parts(
        self, monkeypatch, tmp_path, failure
    ):
        """A build that fails, or is interrupted before the crate's clean exit, commits nothing: each configuration's head file, windows head, base and segment are the previous build's, byte for byte, and nothing it staged or wrote is left, no staged head file and no part. The previous build wrote a segment over a base, and the pass's fold is held by another output, so the failing build is on the segment route for every configuration and feeds both to the crate. The failures are a reader that raises once it has the head of `ss04`'s payload, megabytes of rows that differ, more than its pipe holds, so the reader's close breaks the real crate's pipe and the crate's failure names the reader's as its cause; a crate that writes half of `default`'s payload into its pipe, writes no other payload and fails; and an interrupt before the crate writes any payload. A reader left waiting on a pipe would hang the build, so the build runs on a thread that must finish in time."""
        narrow = spec_load.narrowed(SPEC, ("qsTea", "qsMay", "qsIt"))
        run_build.build_tables(narrow, tmp_path, inputs=STAMP)
        run_build.build_tables(SPEC, tmp_path, inputs=STAMP)
        assert all(len(table_module.windows_head(tmp_path, config).segments) == 1 for config in CONFIGS)
        assert row_delta.claim_fold("another-output.tsv.gz")
        before = _windows_bytes(tmp_path)
        if failure == "a reader fails":
            real = run_build._stage_head_file

            def stage(tables_dir, config, head):
                if config == "ss04":
                    raise OSError("no room for the pack")
                return real(tables_dir, config, head)

            monkeypatch.setattr(run_build, "_stage_head_file", stage)
        else:
            payload = b"".join(table_module.materialized_windows(tmp_path, "default"))

            def build_table_files(spec_bytes, out_dir, configs, *, payloads, **_rest):
                if failure == "an interrupt":
                    raise KeyboardInterrupt
                with open(payloads.path("default"), "wb") as sink:
                    sink.write(payload[: len(payload) // 2])
                raise kernel_exec.KernelRunError("the kernel exited 1 on build-tables: killed")

            monkeypatch.setattr(kernel_exec, "build_table_files", build_table_files)
        error = _outcome_within(120, lambda: run_build.build_tables(narrow, tmp_path, inputs=STAMP))
        if failure == "an interrupt":
            assert isinstance(error, KeyboardInterrupt)
        else:
            assert isinstance(error, kernel_exec.KernelRunError), error
        if failure == "a reader fails":
            assert isinstance(error.__cause__, OSError) and "no room" in str(error.__cause__), error
        assert _windows_bytes(tmp_path) == before
        assert not list(tmp_path.glob("*.tmp"))

    @pytest.mark.parametrize("route", ["segment", "base"])
    def test_a_payload_that_lost_bytes_on_its_way_commits_nothing(self, monkeypatch, tmp_path, route):
        """A reader that receives fewer bytes of its payload than the crate wrote, as one does when another process takes reads from its payload (#627), fails the build once the crate has exited cleanly, with a `KernelRunError` naming both counts, and commits nothing: each configuration's head file, windows head and parts are the previous build's, byte for byte, and nothing the build staged or wrote is left, no staged head file and no part. A stream that takes bytes out of `default`'s rows stands between its pipe and its reader. The previous build wrote a segment over a base, and the pass's fold is held by another output. On the `segment` route `default`'s reader writes the rows that differ as a segment; on the `base` route, which a flipped byte in `default`'s base forces (`unusable`), it writes a whole new base. Every other configuration is on the segment route."""
        narrow = spec_load.narrowed(SPEC, ("qsTea", "qsMay", "qsIt"))
        run_build.build_tables(narrow, tmp_path, inputs=STAMP)
        run_build.build_tables(SPEC, tmp_path, inputs=STAMP)
        assert row_delta.claim_fold("another-output.tsv.gz")
        if route == "base":
            base = tmp_path / table_module.windows_head(tmp_path, "default").base.name
            raw = bytearray(base.read_bytes())
            raw[len(raw) // 2] ^= 1
            base.write_bytes(bytes(raw))
        before = _windows_bytes(tmp_path)
        plan = run_build._plan_windows
        planned: dict[str, str] = {}

        def planning(tables_dir, configs):
            routes = plan(tables_dir, configs)
            planned.update((config, routed.route) for config, routed in routes.items())
            return routes

        monkeypatch.setattr(run_build, "_plan_windows", planning)
        dropped = 1000
        taken: list[int] = []

        class Thief:
            """A payload's stream with `dropped` bytes taken out of the middle of its first long read past the lines its reader takes whole, as another reader of the payload would take them."""

            def __init__(self, stream) -> None:
                self._stream = stream

            def readline(self) -> bytes:
                return self._stream.readline()

            def read(self, size: int, /) -> bytes:
                chunk = self._stream.read(size)
                if taken or len(chunk) <= 2 * dropped:
                    return chunk
                taken.append(dropped)
                middle = len(chunk) // 2
                return chunk[:middle] + chunk[middle + dropped :]

        take = run_build._take_windows
        monkeypatch.setattr(
            run_build,
            "_take_windows",
            lambda stream, route: take(Thief(stream) if route.config == "default" else stream, route),
        )
        real = kernel_exec.build_table_files
        written: dict[str, int] = {}

        def build_table_files(*args, **rest):
            built = real(*args, **rest)
            written.update(built.windows_bytes)
            return built

        monkeypatch.setattr(kernel_exec, "build_table_files", build_table_files)
        error = _outcome_within(120, lambda: run_build.build_tables(narrow, tmp_path, inputs=STAMP))
        assert planned == {
            **dict.fromkeys(CONFIGS, run_build.SEGMENT_ROUTE),
            "default": run_build.BASE_ROUTE if route == "base" else run_build.SEGMENT_ROUTE,
        }
        assert taken == [dropped]
        assert isinstance(error, kernel_exec.KernelRunError), error
        assert str(error) == (
            f"default: the window payload's reader received {written['default'] - dropped} bytes"
            f" where the crate wrote {written['default']}"
        )
        assert _windows_bytes(tmp_path) == before
        assert not list(tmp_path.glob("*.tmp"))

    @pytest.mark.parametrize("head", ["a head line that does not parse", "a head line under another stamp"])
    def test_a_head_line_that_fails_its_check_commits_nothing(self, monkeypatch, tmp_path, head):
        """No commit starts before every kept head line has parsed and carries the build's stamp, so a build whose head line does not parse, or is stamped other than the build is, raises once the crate has exited cleanly and commits nothing: each configuration's head file, windows head and parts are the previous build's, byte for byte, and nothing the build staged or wrote is left, no staged head file and no part. The head line that does not parse is `default`'s, cut short after its reader staged it whole; the ones under another stamp are every configuration's, from a crate asked for another stamp than the build's."""
        narrow = spec_load.narrowed(SPEC, ("qsTea", "qsMay", "qsIt"))
        run_build.build_tables(narrow, tmp_path, inputs=STAMP)
        run_build.build_tables(SPEC, tmp_path, inputs=STAMP)
        before = _windows_bytes(tmp_path)
        if head == "a head line that does not parse":
            take = run_build._take_windows

            def cut(stream, route):
                kept = take(stream, route)
                if route.config != "default":
                    return kept
                return run_build.TakenWindows(kept.head[: len(kept.head) // 2] + b"\n", kept.received)

            monkeypatch.setattr(run_build, "_take_windows", cut)
        else:
            real = kernel_exec.build_table_files

            def build_table_files(spec_bytes, out_dir, configs, *, inputs, **rest):
                return real(spec_bytes, out_dir, configs, inputs="another-stamp", **rest)

            monkeypatch.setattr(kernel_exec, "build_table_files", build_table_files)
        error = _outcome_within(120, lambda: run_build.build_tables(narrow, tmp_path, inputs=STAMP))
        assert isinstance(error, ValueError), error
        if head == "a head line under another stamp":
            assert f"is stamped 'another-stamp' where the build is stamped {STAMP!r}" in str(error)
        assert _windows_bytes(tmp_path) == before
        assert not list(tmp_path.glob("*.tmp"))

    def test_a_part_no_head_lists_is_deleted_by_the_next_build(self, tmp_path):
        """A part a failed build left under its final name, a segment past what the head lists or a base of the next generation, is no head's, and the next build deletes it before it writes, leaving only what its own head lists. So is the staging file a build killed while it filled a part or the head leaves, whose name, a part's carrying its generation and number, no later write may take again."""
        run_build.build_tables(SPEC, tmp_path, inputs=STAMP)
        output = table_module.windows_output("default")
        strays = [
            tmp_path / row_delta.segment_name(output, 0, 1),
            tmp_path / row_delta.base_name(output, 1),
            tmp_path / f"{row_delta.segment_name(output, 0, 17)}{output_sink.STAGING_SUFFIX}",
            tmp_path / f"{row_delta.head_name(output)}{output_sink.STAGING_SUFFIX}",
        ]
        for path in strays:
            path.write_bytes(b"a part a failed build left\n")
        run_build.build_tables(SPEC, tmp_path, inputs=STAMP)
        assert not any(path.exists() for path in strays)
        assert sorted(path.name for path in tmp_path.glob("windows-*")) == _committed_names(tmp_path)

    @pytest.mark.parametrize("damage", ["a flipped byte", "another format", "a segment in another format"])
    def test_a_part_whose_sha256_differs_writes_a_new_base_and_counts_it_rewritten(
        self, monkeypatch, tmp_path, capsys, damage
    ):
        """A part that is not the one its head records, here `default`'s base with one byte flipped and its size kept, fails the plan's check, so the build writes `default` a new base, the next generation's, and counts it as rewritten whole on the pass's counts file, which the cycle prints as `rewritten whole: windows-default.tsv.gz`. So does a part that hashes to its head but was written in another format, as every part is once its format moves, a base whose head line names another windows format or a segment whose header names another segment format: the plan runs every header check a part's feeder makes before the crate starts, rather than the feeder failing the build and every build after it. Every other configuration writes its head alone, and every configuration's rows materialize to the build's own."""
        run_build.build_tables(SPEC, tmp_path, inputs=STAMP)
        expected = {
            config: b"".join(table_module.materialized_windows(tmp_path, config)) for config in CONFIGS
        }
        head = table_module.windows_head(tmp_path, "default")
        base = tmp_path / head.base.name
        if damage == "a flipped byte":
            raw = bytearray(base.read_bytes())
            raw[len(raw) // 2] ^= 1
            base.write_bytes(bytes(raw))
        elif damage == "a segment in another format":
            header = row_delta.segment_header(head.output, head.generation, 1, row_delta.MERGE_KEY)
            assert row_delta.SEGMENT_FORMAT.encode() in header

            def fill(stream):
                stream.write(header.replace(row_delta.SEGMENT_FORMAT.encode(), b"ams-row-delta-segment/0"))
                return 0, 0

            segment = row_delta.write_part(
                tmp_path, row_delta.segment_name(head.output, head.generation, 1), fill
            )
            row_delta.commit(tmp_path, dataclasses.replace(head, segments=(segment,)))
        else:
            payload = gzip.decompress(base.read_bytes())
            assert payload.startswith(table_module.WINDOWS_MARKER)
            older = payload.replace(table_module.WINDOWS_FORMAT.encode(), b"ams-windows/2", 1)
            base.write_bytes(gzip.compress(older, compresslevel=1, mtime=0))
            row_delta.commit(
                tmp_path,
                dataclasses.replace(
                    head,
                    base=dataclasses.replace(
                        head.base, size=base.stat().st_size, sha256=row_delta.file_sha256(base)
                    ),
                ),
            )
        counts = tmp_path / "counts"
        counts.write_text("")
        monkeypatch.setenv(output_sink.OUTPUT_COUNTS_ENV, str(counts))
        capsys.readouterr()
        run_build.build_tables(SPEC, tmp_path, inputs=STAMP)
        output = capsys.readouterr().out
        assert "wrote=base reason=unusable" in output
        assert output.count("wrote=head") == len(CONFIGS) - 1
        assert f"{output_sink.REWRITTEN}\t{table_module.windows_output('default')}\n" in counts.read_text()
        assert table_module.windows_head(tmp_path, "default").generation == 1
        assert not base.exists()
        for config in CONFIGS:
            assert (
                b"".join(table_module.materialized_windows(tmp_path, config, sha256=True)) == expected[config]
            )

    def test_the_widest_build_and_its_walks_run_under_the_default_descriptor_limit(self, tmp_path):
        """Every configuration at its widest, a base and twenty segments, with the pass's fold held by another output so none folds, merged by the build and walked by the shipped-order stage, each started under the 256-descriptor soft limit macOS gives a process by default: the build and the walks raise the limit toward the hard limit before they open a part (`kernel_exec.raise_descriptor_limit`), so the build holds a part handle and a pipe for each of the 126 parts and every walk passes."""
        import resource

        tables, _digests = run_build.build_tables(SPEC, tmp_path, inputs=STAMP)
        widest = row_delta.SEGMENT_CAP + row_delta.FOLD_OVERRUN - 1
        for config in CONFIGS:
            head = table_module.windows_head(tmp_path, config)
            segments = []
            for number in range(1, widest + 1):

                def fill(stream, number=number):
                    stream.write(row_delta.segment_header(head.output, 0, number, row_delta.MERGE_KEY))
                    return 0, 0

                segments.append(
                    row_delta.write_part(tmp_path, row_delta.segment_name(head.output, 0, number), fill)
                )
            row_delta.commit(
                tmp_path,
                row_delta.Head(
                    head.output, 0, head.content, head.stamps, head.base, tuple(segments), head.merge
                ),
            )
        assert row_delta.claim_fold("another-output.tsv.gz")
        soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
        try:
            resource.setrlimit(resource.RLIMIT_NOFILE, (256, hard))
            tables, _digests = run_build.build_tables(SPEC, tmp_path, inputs=STAMP)
            resource.setrlimit(resource.RLIMIT_NOFILE, (256, hard))
            summary = run_build.run_emitted_order(_shipped(tables), tmp_path)
        finally:
            resource.setrlimit(resource.RLIMIT_NOFILE, (soft, hard))
        assert summary["pass"], summary
        for config in CONFIGS:
            assert len(table_module.windows_head(tmp_path, config).segments) == widest, config

    def test_the_packed_base_is_the_reference_packing_of_its_payload(self, tmp_path):
        """Each base a payload's pipe reader packs is byte for byte the reference packing of the same payload from a plain file (`_reference_pack`), and so is the payload written into a pipe in ragged pieces, so how the payload arrives changes no base. The reader counts every byte it received."""
        run_build.build_tables(SPEC, tmp_path, inputs=STAMP)
        for config in CONFIGS:
            packed = (tmp_path / table_module.windows_head(tmp_path, config).base.name).read_bytes()
            reference = _reference_pack(gzip.decompress(packed), tmp_path / f"reference-{config}")
            assert packed == reference, config
        payload = b"".join(table_module.materialized_windows(tmp_path, "ss04"))
        reference = _reference_pack(payload, tmp_path / "reference")
        ragged = tmp_path / "ragged"
        ragged.mkdir()

        def write(pipes):
            with open(pipes.path("ss04"), "wb", buffering=0) as sink:
                offset = 0
                for size in itertools.cycle((1, 511, 65_537, 3, 1 << 20, 4_093)):
                    if offset >= len(payload):
                        break
                    offset += sink.write(payload[offset : offset + size])

        route = run_build.WindowsRoute("ss04", ragged, run_build.BASE_ROUTE, "first")
        _ran, taken = kernel_exec.stream_payloads(
            ["ss04"], lambda _config, source: run_build._take_windows(source, route), write
        )
        assert taken["ss04"] == run_build.TakenWindows(payload[: payload.index(b"\n") + 1], len(payload))
        assert route.part is not None and (ragged / route.part.name).read_bytes() == reference
        assert gzip.decompress((route.staged or ragged).read_bytes()) == taken["ss04"].head

    def test_each_walk_waits_on_its_own_pack(self, monkeypatch, tmp_path):
        """The packs are released one at a time in reverse order, and each walk must find its own configuration's pack released and its windows head committed when it calls `kernel_exec.replay_emitted`."""
        release = {config: threading.Event() for config in CONFIGS}
        _gated_pack(monkeypatch, release)
        packing = run_build.Packing(len(CONFIGS))
        tables, _digests = run_build.build_tables(SPEC, tmp_path, inputs=STAMP, packing=packing)
        walked: list = []

        def replay_emitted(head, *, config, table, order, order_rules, context, timings=False):
            assert release[config].is_set(), f"{config}'s walk started before its pack was released"
            assert head.is_file(), f"{config}'s walk started before its head was committed"
            walked.append(config)
            return {"rows": 1, "checked_per_member": 0, "open_rows": 0, "continued": 0}

        monkeypatch.setattr(kernel_exec, "replay_emitted", replay_emitted)
        failures: list = []

        def walk():
            try:
                run_build.run_emitted_order(_shipped(tables), tmp_path, ready=packing.wait)
            except BaseException as error:
                failures.append(error)

        walker = threading.Thread(target=walk)
        walker.start()
        for config in reversed(CONFIGS):
            release[config].set()
            time.sleep(0.05)
        walker.join(timeout=300)
        packing.close()
        assert not walker.is_alive()
        assert failures == []
        assert sorted(walked) == sorted(CONFIGS)

    def test_the_glyph_chain_waits_for_every_pack_before_the_crate_reads_a_head(self, monkeypatch, tmp_path):
        """The packs are released one at a time in reverse order, and the build crate's glyph chain (`run_build.crate_glyph_chain`, handed `Packing.wait` as `run` hands it) must find every configuration's pack released and its windows head and head file committed when it starts, since it reads the tables through them."""
        release = {config: threading.Event() for config in CONFIGS}
        _gated_pack(monkeypatch, release)
        packing = run_build.Packing(len(CONFIGS))
        run_build.build_tables(SPEC, tmp_path, inputs=STAMP, packing=packing)
        started: list = []

        def chain(spec, request, timings=False):
            for config in CONFIGS:
                assert release[config].is_set(), f"the crate started before {config}'s pack was released"
                assert table_module.windows_head_path(tmp_path, config).is_file()
                assert table_module.windows_head_file(tmp_path, config).is_file()
            started.append([entry["config"] for entry in request["tables"]])
            return SimpleNamespace(chain="ran", stderr="", peaks=None)

        monkeypatch.setattr(glyph_chain_exec, "run", chain)
        answers: list = []
        runner = threading.Thread(
            target=lambda: answers.append(
                run_build.crate_glyph_chain(SPEC, tmp_path, list(CONFIGS), STAMP, ready=packing.wait)
            )
        )
        runner.start()
        for config in reversed(CONFIGS):
            release[config].set()
            time.sleep(0.05)
        runner.join(timeout=300)
        packing.close()
        assert not runner.is_alive()
        assert [answer.chain for answer in answers] == ["ran"] and started == [list(CONFIGS)]

    def test_every_walk_runs_in_one_wave_at_the_cores_not_the_builds_width(self, monkeypatch, tmp_path):
        """With the memory-derived width set to one and every pack already on disk, as many walkers as `_core_bound_threads` allows call `kernel_exec.replay_emitted` at the same time: the walk pool is sized from the configuration count and the cores, not from the table build's width. Each stub walker waits until that many walkers are inside, so a pool sized at the build's width fails on the wait's timeout instead of hanging."""
        width = run_build._core_bound_threads(len(CONFIGS))
        monkeypatch.setattr(kernel_exec, "kernel_threads_default", lambda **_: 1)
        packing = run_build.Packing(len(CONFIGS))
        tables, _digests = run_build.build_tables(SPEC, tmp_path, inputs=STAMP, packing=packing)
        for config in CONFIGS:
            packing.wait(config)
        lock = threading.Lock()
        full = threading.Event()
        inside = {"count": 0, "peak": 0}

        def replay_emitted(head, *, config, table, order, order_rules, context, timings=False):
            with lock:
                inside["count"] += 1
                inside["peak"] = max(inside["peak"], inside["count"])
                if inside["count"] >= width:
                    full.set()
            assert full.wait(timeout=20), f"{config}'s walk never saw {width} walkers in flight at once"
            with lock:
                inside["count"] -= 1
            return {"rows": 1, "checked_per_member": 0, "open_rows": 0, "continued": 0}

        monkeypatch.setattr(kernel_exec, "replay_emitted", replay_emitted)
        try:
            summary = run_build.run_emitted_order(_shipped(tables), tmp_path, ready=packing.wait)
        finally:
            packing.close()
        assert summary["pass"]
        assert inside["peak"] == width


class TestTheTailWidth:
    def test_the_core_bound_width_is_the_count_capped_at_the_cores(self, monkeypatch):
        """`_core_bound_threads` is the configuration count capped at the cores this process may run on, with a minimum of one. Setting the memory-derived `kernel_threads_default` to one does not change it, so the setting that keeps the table build out of swap does not narrow these pools."""
        monkeypatch.setattr(kernel_exec, "kernel_threads_default", lambda **_: 1)
        monkeypatch.setattr(run_build, "usable_cores", lambda: 2)
        assert run_build._core_bound_threads(len(CONFIGS)) == 2
        assert run_build._core_bound_threads(99) == 2
        assert run_build._core_bound_threads(0) == 1
        monkeypatch.setattr(run_build, "usable_cores", lambda: 64)
        assert run_build._core_bound_threads(len(CONFIGS)) == len(CONFIGS)

    def test_the_replay_takes_its_own_width_not_the_builds(self, monkeypatch, tmp_path):
        """With `kernel_threads=2`, the replay runs at its own width, not at 2. Its width is budgeted from `kernel_exec.REPLAY_PEAK_BYTES`, so `run` passes it `replay_threads` (None for the derived width, or a stated `--replay-threads`, used as given) and never the build's width. `kernel_exec.replay_strings` is stubbed to record the width it is called with. The machine is set to a 48 GiB fleet Mac with many cores, so the derived width is the configuration count on any machine that runs the suite."""
        events: list = []
        widths: list[int] = []
        real_replay = run_build.run_replay_strings
        _stub_chain(monkeypatch, events)
        _stub_gates(monkeypatch, events)
        monkeypatch.setattr(run_build, "run_replay_strings", real_replay)
        monkeypatch.setattr(run_build, "replay_structure_stamp", lambda spec, root=None: "s1")
        monkeypatch.setattr(run_build.fingerprint, "rune_digests", lambda root: {})
        monkeypatch.delenv("AMS_REPLAY_THREADS", raising=False)
        monkeypatch.setenv("AMS_TOTAL_MEMORY_BYTES", str(MACHINE_48_GIB))
        monkeypatch.setattr(run_build, "usable_cores", lambda: 64)

        def replay_strings(
            spec,
            out_dir,
            configs,
            *,
            max_length,
            families,
            threads,
            timings=False,
            on_peak=None,
        ):
            widths.append(threads)
            return {config: {"texts": 1, "windows": 1, "skipped": 0} for config in configs}

        monkeypatch.setattr(kernel_exec, "replay_strings", replay_strings)
        for stated in (None, 1):
            _summary, gates = _run(tmp_path / f"stated-{stated}", kernel_threads=2, replay_threads=stated)
            try:
                gates.join()
            finally:
                gates.close()
        assert widths == [len(CONFIGS), 1] and len(CONFIGS) != 2

    def test_the_packing_and_the_walks_take_the_cores_not_the_builds_width(self, monkeypatch, tmp_path):
        """With `kernel_threads=1`, the `Packing` pool is still created at `_core_bound_threads`'s width, and `run_emitted_order` is called with no keyword argument but the pack wait (`ready`), so neither `--kernel-threads` nor `kernel_exec.kernel_threads_default` reaches either pool."""
        events: list = []
        widths: dict[str, int] = {}
        calls: list[set[str]] = []
        _stub_chain(monkeypatch, events)
        _stub_gates(monkeypatch, events)
        packing_class = run_build.Packing
        walks = run_build.run_emitted_order

        class RecordingPacking(packing_class):
            def __init__(self, threads: int) -> None:
                widths["packing"] = threads
                super().__init__(threads)

        def recording_walks(shipped, out_dir, **rest):
            calls.append(set(rest))
            return walks(shipped, out_dir, **rest)

        monkeypatch.setattr(run_build, "Packing", RecordingPacking)
        monkeypatch.setattr(run_build, "run_emitted_order", recording_walks)
        _summary, gates = _run(tmp_path, kernel_threads=1)
        try:
            gates.join()
        finally:
            gates.close()
        assert widths == {"packing": run_build._core_bound_threads(len(CONFIGS))}
        assert calls == [{"ready"}]
