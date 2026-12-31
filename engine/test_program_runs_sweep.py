"""What HarfBuzz shapes with the fonts of the session build `sweep-mini` (`engine/fixtures/sweep_cases.py`), held to glyph names and advances written by hand.

The build is made once a run (`build_once`), and `sweep_mini_fonts` is the folder of its fonts, which `engine/test_shaper.py` reads too. Since the font builder and the sweeps share the kernel and the sweep package, a clean sweep of the build is self-consistency; these tests shape hand-written texts through uharfbuzz (`Shaper`). Whole units over the build's faults are `engine/test_program_runs_units.py`'s, and what the driver does with units is the packages' own to test (`sweep_run_tests.blood` and `sweep_merge_tests.blood` in `engine/sweep-blood/`, `conform_command_tests.blood` in `engine/build-blood/`).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from engine.fixtures import sweep_cases
from engine.pipeline import labels
from engine.test_sweep_boundary import leaky_spec

PEA, TEA, DAY, MAY, IT, OY, UTTER = "\ue650", "\ue652", "\ue653", "\ue665", "\ue670", "\ue679", "\ue67a"
ZWNJ = "\u200c"


@pytest.fixture(scope="session")
def sweep_mini(build_once) -> Path:
    """The session build `sweep-mini` (`sweep_cases.build_into`), made once a run."""
    return build_once(sweep_cases.NAME, sweep_cases.build_into)


@pytest.fixture(scope="session")
def sweep_mini_fonts(sweep_mini) -> Path:
    """The folder that holds the session build's fonts, `mini/*.otf` and `leaky/*.otf`, beside its other files."""
    return sweep_mini


def _names(font: Path, text: str, features: frozenset[str] = frozenset()) -> list[str]:
    from engine.test_shaper import Shaper

    return [glyph["name"] for glyph in Shaper(font).shape(text, features)]


def test_the_mini_fonts_shape_hand_written_texts_to_their_glyphs(sweep_mini):
    """HarfBuzz over the mini build's fonts: ·Pea·Pea joins at ·Pea's half exit, ·Tea alone is its full form, ·Tea·Oy is their ligature, ss06 redraws one cell of ·Day and the font without the cosmetic lookup keeps the plain one, ·It kerns a pixel tighter before ·Pea, the doubled font doubles a letter before a space, and the swapped font, under ss10 alone, gives ·Tea's copy for ·Pea's before a space."""
    from engine.test_shaper import Shaper

    mini = sweep_mini / "mini"
    built = mini / "built.otf"
    assert _names(built, PEA + PEA) == ["qsPea.half.ex-y6", "qsPea.full.en-y6"]
    assert _names(built, TEA) == ["qsTea.full"]
    assert _names(built, TEA + OY) == ["qsTea_qsOy.sole"]
    assert _names(built, DAY, frozenset({"ss06"})) == ["qsDay.full.ss06"]
    assert _names(mini / "uncosmetic.otf", DAY, frozenset({"ss06"})) == ["qsDay.full"]
    shaper = Shaper(built)
    it, _pea = shaper.shape(IT + PEA, frozenset())
    assert it["x_advance"] == shaper.advance(it["name"]) - 50
    assert _names(mini / "doubled.otf", PEA + " ") == ["qsPea.full", "qsPea.full", "space"]
    assert _names(mini / "swapped.otf", PEA + " ", frozenset({"ss10"})) == ["qsTea.ss10", "space"]
    assert _names(built, PEA + " ", frozenset({"ss10"})) == ["qsPea.ss10", "space"]


def test_a_letter_settles_across_a_zwnj_only_in_the_misordered_font_whose_lock_is_off_and_whose_rules_are_whole(
    sweep_mini,
):
    """In the leaky build, ·May before the ligature ·Tea·Oy, which has no entry, settles to another glyph than before a boundary (`leak.json`), and the misordered fonts copy that join row ahead of its boundary row. HarfBuzz gives ·May before a ZWNJ and the ligature the join row's glyph in place of the one it settles to before a boundary in the misordered font whose ZWNJ lock leaves the ligature raw and whose settlement lookup holds its own rules whole, in some of the texts that reach the row and in none where the built font settles ·May otherwise. Every other font of the build shapes ·May there as the built font does."""
    from engine.test_shaper import Shaper

    leaky = sweep_mini / "leaky"
    leak = json.loads((leaky / "leak.json").read_text())
    assert {key: leak[key] for key in ("config", "settled", "leaked", "ligature")} == {
        "config": "default",
        "settled": "qsMay.loop.en-y0",
        "leaked": "qsMay.loop.en-y0.ex-bind-pulled-back",
        "ligature": TEA + OY,
    }
    # Each text is ·May before a ZWNJ and the ligature, after a letter the row's backtrack names (·Day, ·May, ·It, ·Oy and ·Utter, by hand from the row), alone and after each symbol.
    suffix = MAY + ZWNJ + TEA + OY
    lefts = {DAY, MAY, IT, OY, UTTER}
    with_symbols = ["", *labels.spec_alphabet(leaky_spec())]
    assert sorted(leak["texts"]) == sorted(
        before + left + suffix for left in lefts for before in with_symbols
    )
    shapers = {font: Shaper(leaky / f"{font}.otf") for font in sweep_cases.LEAKY_FONTS}

    def before_the_zwnj(font: str, text: str) -> str:
        (glyph,) = [
            glyph for glyph in shapers[font].shape(text, frozenset()) if glyph["cluster"] == len(text) - 4
        ]
        return glyph["name"]

    leaked = 0
    for text in leak["texts"]:
        built = before_the_zwnj("built", text)
        assert built != leak["leaked"], text
        for font in sweep_cases.LEAKY_FONTS:
            if font == "misordered_unlocked_whole" and built == leak["settled"]:
                leaked += before_the_zwnj(font, text) == leak["leaked"]
                assert before_the_zwnj(font, text) in (built, leak["leaked"]), text
            else:
                assert before_the_zwnj(font, text) == built, (font, text)
    assert leaked > 0
