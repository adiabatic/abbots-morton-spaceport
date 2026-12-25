"""Tests for the pin gate in `engine/pipeline/manual_pins.py`: `summarize` projects a report, the alphabet switch's scoping counts the letters a narrowed alphabet leaves out, and `run_gate` counts each status the checker answers, over pin pages and a font written for the test, as its module docstring says.

The build checks the live gate itself: `run_build_gates.main()` exits when the gate fails, has no pins in scope, or does not check every pin in scope (`run_build_gates.manual_pin_gate_failure`), so no test repeats that `run_gate` call over the live pages. The checker's own reading is the sweep package's to test: glyph names in `engine/sweep-blood/glyph_name_tests.blood`, modifiers in `engine/sweep-blood/check_font_tests.blood`, and pins, pending ones among them, in `engine/sweep-blood/pin_check_tests.blood` and `engine/sweep-blood/check_pins_tests.blood`.
"""

import json
import shutil
from pathlib import Path

import pytest

from engine.pipeline import glyph_facts, manual_pins, spec_load
from engine.pipeline.spec_load import load_default_spec

REPO_ROOT = Path(__file__).resolve().parent.parent
MINI_FONT = REPO_ROOT / "engine" / "review" / "fixtures" / "mini" / "Senior-Regular.otf"


@pytest.fixture(scope="module")
def spec():
    return load_default_spec()


class TestGate:
    def test_summary_shape(self):
        """`summarize` depends only on the report, so a synthetic report tests its shape without a font. The module docstring says where the live gate is checked."""
        report = manual_pins.ManualPinReport()
        report.pins_in_scope = 3
        report.replayed = 3
        report.pages["site/the-manual.html"] = manual_pins.PageCounts(pins=4, checked=3, passed=2, pending=1)
        report.pending.append("site/the-manual.html:1 '·May': pending (why)")
        report.skipped["Junior runs"] = 2
        report.blocked_by[0xE665] = 2
        report.sole_blocker[0xE665] = 1
        summary = manual_pins.summarize(report)
        assert summary["pass"] == report.passed is True
        assert summary["pins_in_scope"] == 3
        assert summary["pages"]["site/the-manual.html"]["pending"] == 1
        assert summary["pending"] == report.pending
        assert summary["skipped"] == {"Junior runs": 2}
        assert all("letter" in entry and "blocks" in entry for entry in summary["top_blocking_letters"])

    def test_a_pending_pin_does_not_fail_the_gate_and_a_disagreement_does(self):
        report = manual_pins.ManualPinReport()
        report.pending.append("pending")
        assert report.passed
        report.disagreements.append("failed")
        assert not report.passed


class TestScope:
    def test_the_missing_letters_are_the_quikscript_letters_the_alphabet_lacks(self, spec):
        alphabet = manual_pins.spec_codepoints(spec)
        assert manual_pins.missing_letters("\ue665-\ue652", alphabet) == set()
        narrowed = alphabet - {0xE665}
        assert manual_pins.missing_letters("\ue665\ue652", narrowed) == {0xE665}

    def test_spec_codepoints_track_the_spec(self, spec):
        alphabet = manual_pins.spec_codepoints(spec)
        assert {0x0020, 0x00B7, 0x200C} < alphabet
        for rune in spec.runes.values():
            if rune.codepoint is not None:
                assert rune.codepoint in alphabet


# One pin a line of `site/index.html` in `TestTheGateCounts`, with what the mini font makes of it: ·Pea·Tea neither joins nor ligates there.
GATE_PINS = (
    ('<span data-expect="·Pea | ·Tea">\ue650\ue652</span>', "pass"),
    ('<span data-expect="·Pea ~x~ ·Tea">\ue650\ue652</span>', "fail"),
    ('<span data-expect="·Pea ~x~ ·Tea" data-expect-pending="why">\ue650\ue652</span>', "pending"),
    ('<span data-expect="·Pea | ·Tea" data-expect-pending="why">\ue650\ue652</span>', "pending-passes"),
    ('<span data-expect="·Pea.noentry | ·Tea" data-expect-pending="why">\ue650\ue652</span>', "invalid"),
    ('<span data-expect="\\א | \\ב" data-expect-pending="why">אב</span>', "error"),
    ('<span data-expect="·Pea ·Tea"><span class="force-junior">\ue650\ue652</span></span>', "junior only"),
    ('<span data-expect="·May | ·Tea">\ue665\ue652</span>', "blocked"),
)


class TestTheGateCounts:
    def test_each_status_reaches_its_count(self, spec, tmp_path):
        """`run_gate` checks the pages of a root through the checker and counts each status as the module docstring says: a failure, a fault and a refused shaping are disagreements, a refused shaping even on a pending pin; a pending pin is counted whether it fails or passes; a pin with only Junior runs is left out of scope with its run skipped; and a pin with a letter the alphabet leaves out is blocked before its status is read. The mini font sits in a directory of its own beside a sidecar, as the build's Senior does."""
        (tmp_path / "site").mkdir()
        (tmp_path / "site" / "index.html").write_text("\n".join(pin for pin, _ in GATE_PINS) + "\n")
        (tmp_path / "site" / "the-manual.html").write_text("<p>No pins.</p>\n")
        font = tmp_path / "build" / "Senior-Regular.otf"
        font.parent.mkdir()
        shutil.copyfile(MINI_FONT, font)
        (font.parent / glyph_facts.FILE_NAME).write_text(
            json.dumps({"format": glyph_facts.GLYPH_FACTS_FORMAT, "glyphs": {}})
        )
        without_may = spec_load.narrowed(spec, tuple(name for name in spec.runes if "qsMay" not in name))
        report = manual_pins.run_gate(font, without_may, root=tmp_path)
        counts = report.pages["site/index.html"]
        assert (counts.pins, counts.checked, counts.passed, counts.failed) == (8, 6, 1, 2)
        assert (counts.pending, counts.pending_passing, counts.invalid) == (1, 1, 1)
        assert (counts.blocked, counts.junior_runs_skipped) == (1, 1)
        assert "site/the-manual.html" not in report.pages
        assert (report.pins_in_scope, report.replayed) == (6, 6)
        assert [line.split(" ", 1)[0] for line in report.disagreements] == [
            "site/index.html:2",
            "site/index.html:5",
            "site/index.html:6",
        ]
        assert "non-monotonic clusters" in report.disagreements[2]
        assert report.pending == ["site/index.html:3 '·Pea ~x~ ·Tea': pending (why)"]
        assert report.pending_passing == [
            "site/index.html:4 '·Pea | ·Tea': passes, but carries data-expect-pending='why'"
        ]
        assert dict(report.blocked_by) == {0xE665: 1}
        assert not report.passed
