"""Tests for the boundary between the build and the build crate's read-back (`engine/pipeline/readback_exec.py`, which `run_build._run_glyph_chain` and the scratch build run): the request, the answer and its decoding, the refusals and failures it raises, the limit on how long it waits, the summary a caller writes when the binary gives no report, the scratch directory `verify` writes the plan into, and the figures the `[t] readback` line takes from the report (`readback.budget_figures`). What read-back checks is held by the crate's own tests (`engine/build-rs/tests/readback.rs` over the cases of `engine/build-rs/tests/fixtures/readback/`, and the unit tests of `readback.rs` and the modules it names); engine/test_mini_fonts.py reads freshly compiled mini fonts back through it, and engine/test_emit_exec.py holds the plan `plan_text` writes to the crate's emission's."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from engine.pipeline import build_exec, readback, readback_exec
from engine.tools import cycle_timings as ct
from engine.tools.peak_rss import ReapedPeaks

ENGINE = Path(__file__).resolve().parent
MINI_FONT = ENGINE / "review" / "fixtures" / "mini" / "Senior-Regular.otf"
EMPTY_PLAN = (
    json.dumps(
        {
            "format": readback_exec.PLAN_FORMAT,
            "classes": [],
            "gsub": {
                "rule_count": 0,
                "marker_glyphs": {},
                "locked_glyphs": {},
                "named_glyphs": [],
                "ss10_input": {},
                "formation_guarded_rows": [],
                "formation_plain": [],
                "marker_lines": {},
                "settle_rules": [],
                "namer_dot_stage": None,
                "namer_midword": [],
                "calt_stages": [],
                "cosmetic_lines": {},
            },
            "cursive": [],
            "kern": [],
        },
        separators=(",", ":"),
    )
    + "\n"
)


def test_the_request_names_the_fonts_the_plan_the_sequences_and_the_coverage():
    request = readback_exec.request_document(
        Path("a.otf"),
        Path("plan.json"),
        bold=Path("b.otf"),
        variation_sequences={0xFE01: {0xE652: "qsTea.half"}},
        coverage=("{}", ("qsTea",)),
    )
    assert request == {
        "format": "ams-readback/1",
        "font": "a.otf",
        "bold": "b.otf",
        "plan": "plan.json",
        "variation_sequences": [[0xFE01, [[0xE652, "qsTea.half"]]]],
        "coverage": {"facts": "{}", "runes": ["qsTea"]},
    }
    bare = readback_exec.request_document("a.otf", "plan.json")
    assert (bare["bold"], bare["variation_sequences"], bare["coverage"]) == (None, [], None)


def test_an_answer_of_another_shape_is_refused():
    peaks = ReapedPeaks(None, None)
    summary = json.dumps({"pass": True}, indent=2) + "\n"
    answer = readback_exec.decode(
        json.dumps({"format": "ams-readback/1", "summary": summary, "coverage": None}).encode(), peaks
    )
    assert (answer.summary, answer.report, answer.coverage) == (summary, {"pass": True}, None)
    for wrong in (
        {"format": "ams-readback/0", "summary": summary, "coverage": None},
        {"summary": summary, "format": "ams-readback/1", "coverage": None},
        {"format": "ams-readback/1", "summary": None, "coverage": None},
        {"format": "ams-readback/1", "summary": summary, "coverage": 1},
    ):
        with pytest.raises(build_exec.RunError, match="readback answered"):
            readback_exec.decode(json.dumps(wrong).encode(), peaks)
    for line in (b"not JSON\n", b"\xff\n", b"[]\n"):
        with pytest.raises(build_exec.RunError, match="readback answered what readback.rs does not specify"):
            readback_exec.decode(line, peaks)
    for text in ("not JSON", "[]"):
        line = json.dumps({"format": "ams-readback/1", "summary": text, "coverage": None}).encode()
        with pytest.raises(build_exec.RunError, match="a summary that is no report"):
            readback_exec.decode(line, peaks)


def test_a_binary_that_answers_no_json_raises_a_run_error(monkeypatch, tmp_path):
    """A binary that exits 0 with a line that is not JSON raises `build_exec.RunError`, which the build answers with a failure summary, and no other exception."""
    monkeypatch.setattr(build_exec, "ensure_built", lambda: None)

    def spawn(arguments, *, stdin, pass_fds=()):
        return subprocess.Popen(
            [sys.executable, "-c", "print('not JSON')"],
            stdin=stdin,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )

    monkeypatch.setattr(build_exec, "spawn", spawn)
    with pytest.raises(build_exec.RunError, match="does not specify") as failed:
        readback_exec.verify(tmp_path / "font.otf", EMPTY_PLAN.encode())
    assert not isinstance(failed.value, readback_exec.ReadbackRunError)


def test_the_crate_reads_a_font_back_and_answers_its_report(tmp_path):
    """The review app's mini Senior read back against a plan that plans nothing: the crate answers the summary `readback_summary.json` holds, which names the font as the request does, does not pass, and lists what the plan does not plan; the coverage check answers a sidecar that names a glyph the font lacks. `verify` leaves nothing behind."""
    font = tmp_path / "Senior-Regular.otf"
    font.write_bytes(MINI_FONT.read_bytes())
    facts = json.dumps({"glyphs": {"qsGone": {}}})
    answer = readback_exec.verify(font, EMPTY_PLAN.encode(), coverage=(facts, ("qsPea",)))
    assert answer.summary == json.dumps(answer.report, indent=2) + "\n"
    assert answer.report["font"] == str(font)
    assert answer.report["pass"] is False and answer.report["divergence_count"] > 0
    assert (
        answer.coverage is not None and "facts for 1 glyph(s) the font lacks, ['qsGone']" in answer.coverage
    )
    assert answer.peaks.resident is None or answer.peaks.resident > 0
    assert sorted(path.name for path in tmp_path.iterdir()) == ["Senior-Regular.otf"]


def test_a_font_the_crate_refuses_raises_its_message(tmp_path):
    """A file that is not a font the compile writes is refused with the crate's one-line message, without its `ams-build: ` prefix, and so is a plan of another format."""
    font = tmp_path / "Senior-Regular.otf"
    font.write_bytes(b"\0\x01\0\0 a TrueType header")
    with pytest.raises(readback_exec.ReadbackRunError) as refused:
        readback_exec.verify(font, EMPTY_PLAN.encode())
    assert str(refused.value).startswith(f"{font}: ") and "ams-build" not in str(refused.value)
    font.write_bytes(MINI_FONT.read_bytes())
    with pytest.raises(readback_exec.ReadbackRunError, match="ams-emit-plan/0"):
        readback_exec.verify(font, EMPTY_PLAN.replace("ams-emit-plan/1", "ams-emit-plan/0").encode())


def test_a_binary_that_cannot_answer_raises_a_run_error(monkeypatch, tmp_path):
    """An exit other than 0 and 1 is no refusal of the font but a binary that cannot answer, which `build_exec.RunError` names with its status and stderr."""
    monkeypatch.setattr(build_exec, "ensure_built", lambda: None)

    def spawn(arguments, *, stdin, pass_fds=()):
        script = "import sys; sys.stderr.write('a crash\\n'); sys.exit(3)"
        return subprocess.Popen(
            [sys.executable, "-c", script], stdin=stdin, stdout=subprocess.PIPE, stderr=subprocess.PIPE
        )

    monkeypatch.setattr(build_exec, "spawn", spawn)
    with pytest.raises(build_exec.RunError, match="exited 3 on readback: a crash") as failed:
        readback_exec.verify(tmp_path / "font.otf", EMPTY_PLAN.encode())
    assert not isinstance(failed.value, readback_exec.ReadbackRunError)


def test_a_binary_that_gives_no_answer_in_time_is_killed_and_raises_a_run_error(monkeypatch, tmp_path):
    """A binary that has not answered within `TIMEOUT` is killed, and its silence raises `build_exec.RunError`, so a hung read-back cannot hang a build."""
    monkeypatch.setattr(build_exec, "ensure_built", lambda: None)
    monkeypatch.setattr(readback_exec, "TIMEOUT", 0.5)
    spawned: list[subprocess.Popen] = []

    def spawn(arguments, *, stdin, pass_fds=()):
        process = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(60)"],
            stdin=stdin,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        spawned.append(process)
        return process

    monkeypatch.setattr(build_exec, "spawn", spawn)
    with pytest.raises(build_exec.RunError, match="no answer within 0.5 seconds on readback") as failed:
        readback_exec.verify(tmp_path / "font.otf", EMPTY_PLAN.encode())
    assert not isinstance(failed.value, readback_exec.ReadbackRunError)
    assert spawned[0].returncode is not None


def test_a_failure_summary_does_not_pass_and_names_the_refusal_or_the_failure():
    """The summary a caller writes when the binary gives no report: a report that does not pass, in the crate's indentation, with the refusal under `refused` or any other failure under `error`."""
    refused = readback_exec.failure_summary(Path("font.otf"), readback_exec.ReadbackRunError("its cmap"))
    assert refused == (
        '{\n  "pass": false,\n  "font": "font.otf",\n  "refused": "its cmap",\n  "checked": {},\n'
        '  "divergences": [],\n  "divergence_count": 0\n}\n'
    )
    failed = json.loads(readback_exec.failure_summary("font.otf", build_exec.RunError("exited -11")))
    assert (failed["pass"], failed["error"], "refused" in failed) == (False, "exited -11", False)
    assert readback.budget_figures(failed) == {}


def test_the_budget_figures_are_the_reports_own_under_the_names_the_journal_reads():
    """`budget_figures` hands the timings journal the report's own figures, under exactly the names `cycle_timings.READBACK_TOKENS` reads, so a renamed report key cannot drop a figure from the journal unnoticed. A report with no settlement lookup gives no figure."""
    report = {
        "pass": True,
        "checked": {
            "gsub_budget": {
                "lookups": 68,
                "subtable_offset_headroom": 52_493,
                "largest_group_rule_bytes": 29_764,
            },
            "settle_rules": 41_326,
            "settle_subtable_formats": {"format2": 1_067, "format3": 0},
        },
    }
    figures = readback.budget_figures(report)
    assert figures == {
        "settle_format2": 1_067,
        "settle_format3": 0,
        "subtable_offset_headroom": 52_493,
        "gsub_lookups": 68,
        "settle_rules": 41_326,
        "largest_group_rule_bytes": 29_764,
    }
    assert tuple(figures) == ct.READBACK_FIGURES
    assert readback.budget_figures({"pass": False, "checked": {}}) == {}
