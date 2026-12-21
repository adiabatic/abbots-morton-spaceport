"""Tests for the boundary between the build and the build crate's read-back (`engine/pipeline/readback_exec.py`, which `run_build._run_glyph_chain` and the scratch build run): the request, the answer and its decoding, the refusals and failures it raises, the limit on how long it waits, the summary a caller writes when the binary gives no report, the scratch directory `verify` writes the plan into, and the figures the `[t] readback` line takes from the report (`readback.budget_figures`). What read-back checks is held by the crate's own tests (`engine/build-rs/tests/readback.rs` over the cases of `engine/build-rs/tests/fixtures/readback/`, and the unit tests of `readback.rs` and the modules it names); engine/test_mini_fonts.py reads freshly compiled mini fonts back through it, and engine/test_emit_exec.py holds the plan `plan_text` writes to the crate's emission's."""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

import pytest

from engine.pipeline import build_exec, compile_exec, readback, readback_exec
from engine.pipeline.font_intent import FontIntent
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


def test_the_request_names_the_fonts_the_plan_the_sequences_the_coverage_and_the_intent():
    """The request carries the intent as the crate reads it: the advances and the glyph classes as mappings, and the cmap as pairs in code point order."""
    request = readback_exec.request_document(
        Path("a.otf"),
        Path("plan.json"),
        bold=Path("b.otf"),
        variation_sequences={0xFE01: {0xE652: "qsTea.half"}},
        coverage=("{}", ("qsTea",)),
        intent=FontIntent({".notdef": 350, "qsTea": 250}, {0xE652: "qsTea", 0x20: "space"}, {"qsTea": 1}),
    )
    assert request == {
        "format": "ams-readback/2",
        "font": "a.otf",
        "bold": "b.otf",
        "plan": "plan.json",
        "variation_sequences": [[0xFE01, [[0xE652, "qsTea.half"]]]],
        "coverage": {"facts": "{}", "runes": ["qsTea"]},
        "intent": {
            "advances": {".notdef": 350, "qsTea": 250},
            "cmap": [[0x20, "space"], [0xE652, "qsTea"]],
            "glyph_classes": {"qsTea": 1},
        },
    }
    bare = readback_exec.request_document("a.otf", "plan.json")
    assert (bare["bold"], bare["variation_sequences"], bare["coverage"], bare["intent"]) == (
        None,
        [],
        None,
        None,
    )


def test_the_request_carries_the_intent_s_sources_in_its_place():
    """A request carries what the crate computes the intent from in the intent's place, never beside it: the glyph records as a compile request carries them, the runes' code points, and the glyph files, the glyph-name map and the checkout as paths, with no glyph file for a font of runes alone."""
    from engine.pipeline.model import GlyphRecord

    records = [GlyphRecord(name="qsTea", bitmap=("##", "#"), y_offset=-3, advance_width=4)]
    codepoints = {"qsTea": 0xE652, "qsTea_qsOy": None}
    whole = readback_exec.intent_sources(records, codepoints, whole=True, root=Path("/checkout"))
    alone = readback_exec.intent_sources(records, codepoints, whole=False, root=Path("/checkout"))
    request = readback_exec.request_document("a.otf", "plan.json", intent_sources=alone)
    assert "intent" not in request and list(request)[-1] == "intent_sources"
    assert request["intent_sources"] == {
        "glyphs": [{"name": "qsTea", "bitmap": ["##", "#"], "y_offset": -3, "advance_width": 4}],
        "rune_codepoints": {"qsTea": 0xE652, "qsTea_qsOy": None},
        "glyph_files": None,
        "glyph_names": "/checkout/postscript_glyph_names.yaml",
        "root": "/checkout",
    }
    assert whole.glyph_files == ()
    here = readback_exec.intent_sources(records, codepoints, whole=True).document()
    assert here["glyph_files"] == [str(path) for path in compile_exec.font_data()[0]] and here["glyph_files"]
    assert here["glyph_names"] == str(compile_exec.font_data()[1])
    with pytest.raises(ValueError, match="the intent or its sources, not both"):
        readback_exec.request_document(
            "a.otf", "plan.json", intent=FontIntent({}, {}, {}), intent_sources=alone
        )


def test_an_answer_to_a_request_with_sources_holds_the_computed_intent():
    """The answer to a request that carried the intent's sources holds the intent the crate computed after the three keys every answer holds, and one of another shape is refused, in its keys, in what each holds, or in an advance, a code point's pair or a glyph class."""
    peaks = ReapedPeaks(None, None)
    summary = json.dumps({"pass": True}, indent=2) + "\n"
    intent = {"advances": {".notdef": 350}, "cmap": [[32, "space"]], "glyph_classes": {}}
    base = {"format": "ams-readback/2", "summary": summary, "coverage": None}
    answer = readback_exec.decode(json.dumps({**base, "intent": intent}).encode(), peaks)
    assert answer.intent == intent and answer.report == {"pass": True}
    assert readback_exec.decode(json.dumps(base).encode(), peaks).intent is None
    for wrong in (
        None,
        [],
        {"advances": {}},
        {"cmap": [], "advances": {}, "glyph_classes": {}},
        {"advances": None, "cmap": False, "glyph_classes": []},
        {**intent, "advances": None},
        {**intent, "advances": {".notdef": 350.0}},
        {**intent, "advances": {".notdef": True}},
        {**intent, "cmap": {"32": "space"}},
        {**intent, "cmap": [[32, "space"], [97]]},
        {**intent, "cmap": [["32", "space"]]},
        {**intent, "cmap": [[32, None]]},
        {**intent, "glyph_classes": []},
        {**intent, "glyph_classes": {"a": "1"}},
    ):
        with pytest.raises(build_exec.RunError, match="an intent of another shape"):
            readback_exec.decode(json.dumps({**base, "intent": wrong}).encode(), peaks)
    with pytest.raises(build_exec.RunError, match="readback.rs does not specify"):
        readback_exec.decode(json.dumps({"intent": intent, **base}).encode(), peaks)


@pytest.mark.parametrize("call", ["run", "verify"])
@pytest.mark.parametrize(
    ("asked", "answered", "phrase"),
    [
        (True, False, "answered no intent to a request that carried the intent's sources"),
        (False, True, "answered an intent to a request that carried no sources of one"),
        (True, True, None),
        (False, False, None),
    ],
)
def test_an_answer_is_held_to_what_its_request_asked(monkeypatch, tmp_path, call, asked, answered, phrase):
    """A request that carried the intent's sources is answered the computed intent and any other is answered none: an answer without the intent it was asked for, or with one it was not, is an answer outside the specification, which raises `build_exec.RunError` and no `ReadbackRunError` from `run` and from `verify`, since the binary refused nothing; and the two that match are returned."""
    from engine.pipeline.model import GlyphRecord

    monkeypatch.setattr(build_exec, "ensure_built", lambda: None)
    line: dict = {"format": "ams-readback/2", "summary": json.dumps({"pass": True}) + "\n", "coverage": None}
    if answered:
        line["intent"] = {"advances": {".notdef": 350}, "cmap": [[32, "space"]], "glyph_classes": {}}

    def spawn(arguments, *, stdin, pass_fds=()):
        return subprocess.Popen(
            [sys.executable, "-c", f"print({json.dumps(line)!r})"],
            stdin=stdin,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )

    monkeypatch.setattr(build_exec, "spawn", spawn)
    sources = (
        readback_exec.intent_sources(
            [GlyphRecord(name="qsTea", bitmap=("#",))], {}, whole=False, root=tmp_path
        )
        if asked
        else None
    )

    def answer() -> readback_exec.Answer:
        if call == "run":
            return readback_exec.run(
                readback_exec.request_document(tmp_path / "font.otf", "plan.json", intent_sources=sources)
            )
        return readback_exec.verify(tmp_path / "font.otf", EMPTY_PLAN.encode(), intent_sources=sources)

    if phrase is None:
        assert (answer().intent is not None) == asked
    else:
        with pytest.raises(build_exec.RunError, match=phrase) as failed:
            answer()
        assert not isinstance(failed.value, readback_exec.ReadbackRunError)


def test_an_answer_of_another_shape_is_refused():
    peaks = ReapedPeaks(None, None)
    summary = json.dumps({"pass": True}, indent=2) + "\n"
    answer = readback_exec.decode(
        json.dumps({"format": "ams-readback/2", "summary": summary, "coverage": None}).encode(), peaks
    )
    assert (answer.summary, answer.report, answer.coverage) == (summary, {"pass": True}, None)
    for wrong in (
        {"format": "ams-readback/1", "summary": summary, "coverage": None},
        {"summary": summary, "format": "ams-readback/2", "coverage": None},
        {"format": "ams-readback/2", "summary": None, "coverage": None},
        {"format": "ams-readback/2", "summary": summary, "coverage": 1},
    ):
        with pytest.raises(build_exec.RunError, match="readback answered"):
            readback_exec.decode(json.dumps(wrong).encode(), peaks)
    for line in (b"not JSON\n", b"\xff\n", b"[]\n"):
        with pytest.raises(build_exec.RunError, match="readback answered what readback.rs does not specify"):
            readback_exec.decode(line, peaks)
    for text in ("not JSON", "[]"):
        line = json.dumps({"format": "ams-readback/2", "summary": text, "coverage": None}).encode()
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


def test_the_crate_holds_the_font_to_the_intent_it_is_handed(tmp_path):
    """The review app's mini Senior, which holds no GDEF, read back against an intent that is the font's own but for one glyph's advance, one code point's glyph, one glyph it does not make and one GDEF class: the report counts what the intent holds and names each of the four, and an intent of another shape is refused."""
    from fontTools.ttLib import TTFont

    font = tmp_path / "Senior-Regular.otf"
    font.write_bytes(MINI_FONT.read_bytes())
    held = TTFont(str(font))
    advances: dict[str, int] = {name: advance for name, (advance, _bearing) in held["hmtx"].metrics.items()}
    best = held.getBestCmap()
    assert best is not None
    cmap: dict[int, str] = {int(code): str(name) for code, name in best.items()}
    widened, extra = held.getGlyphOrder()[2], held.getGlyphOrder()[3]
    code = min(cmap)
    other = next(name for name in held.getGlyphOrder()[1:] if name != cmap[code])
    intent = FontIntent(
        {
            **{name: advance for name, advance in advances.items() if name != extra},
            widened: advances[widened] + 50,
        },
        {**cmap, code: other},
        {widened: 3},
    )
    answer = readback_exec.verify(font, EMPTY_PLAN.encode(), intent=intent)
    checked = answer.report["checked"]
    assert (checked["advances"], checked["cmap"], checked["glyph_classes"]) == (
        len(advances) - 1,
        len(cmap),
        1,
    )
    assert "GDEF" not in held and answer.report["divergence_count"] < 50
    assert [
        line
        for line in answer.report["divergences"]
        if line.startswith(("advance", "glyphs", "cmap", "GDEF"))
    ] == [
        f"advance: {widened} advances {advances[widened]} in hmtx, where the build intends {advances[widened] + 50}",
        f"glyphs: the font holds {extra}, which the build does not make",
        f"cmap: U+{code:04X} maps to {cmap[code]}, where the build maps it to {other}",
        "GDEF: the font carries no GDEF table, where the build classes 1 glyph(s)",
    ]
    with pytest.raises(readback_exec.ReadbackRunError, match="outside 1 to 4"):
        readback_exec.verify(font, EMPTY_PLAN.encode(), intent=FontIntent({}, {}, {widened: 5}))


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


@pytest.mark.parametrize(
    "script",
    ["import time; time.sleep(60)", "import os, time; os.close(1); os.close(2); time.sleep(60)"],
    ids=["holds-its-pipes", "closes-its-pipes"],
)
def test_a_binary_that_gives_no_answer_in_time_is_killed_and_raises_a_run_error(
    monkeypatch, tmp_path, script
):
    """A binary that has not answered and exited within `TIMEOUT` is killed and reaped, and its silence raises `build_exec.RunError`, whether it holds its pipes open or closes them and keeps running (`build_exec.exited_by`), so a hung read-back cannot hang a build."""
    monkeypatch.setattr(build_exec, "ensure_built", lambda: None)
    monkeypatch.setattr(readback_exec, "TIMEOUT", 0.5)
    spawned: list[subprocess.Popen] = []

    def spawn(arguments, *, stdin, pass_fds=()):
        process = subprocess.Popen(
            [sys.executable, "-c", script],
            stdin=stdin,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        spawned.append(process)
        return process

    monkeypatch.setattr(build_exec, "spawn", spawn)
    started = time.monotonic()
    try:
        with pytest.raises(build_exec.RunError, match="no answer within 0.5 seconds on readback") as failed:
            readback_exec.verify(tmp_path / "font.otf", EMPTY_PLAN.encode())
        took = time.monotonic() - started
    finally:
        for process in spawned:
            if process.poll() is None:
                process.kill()
                process.wait()
    assert took < 5, took
    assert not isinstance(failed.value, readback_exec.ReadbackRunError)
    assert spawned[0].returncode is not None and spawned[0].returncode < 0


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
