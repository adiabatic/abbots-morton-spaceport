"""`Shaper`, the tests' reader of a compiled font through uharfbuzz and fontTools, and the facts' font half held to it.

`Shaper` shapes a text over a font as the sweep binary does (`engine/sweep-blood/hb.blood`, at `MONOTONE_CHARACTERS`, with the `kern` feature on or off), and reads a glyph's `hmtx` advance and the pen calls fontTools records as it draws the glyph (`outline_signature`). `engine/test_compile_exec.py` holds the binary's `shape` to it, and the tests that check what HarfBuzz does with a compiled font read it through it.

The test here holds the font half of the facts the build binary writes (`ams-build sweep-facts` over a font alone, `engine/build-blood/sweep_facts_font.blood`) to what `Shaper` reads of the same font, for every font checked in for the engine suite that the font compile wrote, for the fonts of the sweeps' session build `sweep-mini` (`sweep_mini_fonts` of `engine/test_program_runs_sweep.py`) and for the fonts of the review corpus inputs, which `engine/fixtures/make_review_corpus.py` writes when the test runs (`make_review_corpus.write_inputs`): the glyph order, each glyph's advance, and outline classes shared exactly by the glyphs whose drawings are equal. `engine/test_program_runs_readback.py` runs the same check (`font_half_refusals`) over the fonts the read-back cases build. Every other checked-in font, each named in `REFUSED_FONTS`, is refused in the one line stated there.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import pytest

from engine.fixtures import sweep_cases
from engine.test_program_runs_sweep import sweep_mini, sweep_mini_fonts  # noqa: F401 (both are fixtures)

REPO_ROOT = Path(__file__).resolve().parent.parent
# The directories whose checked-in fonts the font half is compared over.
FONT_ROOTS = (
    REPO_ROOT / "engine" / "fixtures",
    REPO_ROOT / "engine" / "review" / "fixtures",
    REPO_ROOT / "reference",
)
# Every font there that the font compile did not write and the binary refuses, by its path under the repository, with the refusal the binary gives it after the font's path: Departure Mono and Inter, whose Top DICTs hold operators the compile does not write (`version`, 0, first), and the review corpus's outline fixtures, each written with a local subroutine in its Private DICT.
NOT_EMPTY = "its CFF Private DICT is not empty, where the font compile writes it empty"
REFUSED_FONTS = {
    **{
        f"reference/{name}-Regular.otf": "its CFF top DICT holds the operator 0, which the font compile does not write"
        for name in ("DepartureMono", "Inter")
    },
    **{
        f"engine/fixtures/review-corpus/outlines/{name}.otf": NOT_EMPTY
        for name in ("fixed-fraction", "fixed-whole", "flex", "seac", "shapes")
    },
}


class Shaper:
    """HarfBuzz over a compiled font through uharfbuzz, with fontTools for the glyph order, the advances and the drawings. One buffer is reused across calls, so a shaper is not shared across threads."""

    def __init__(self, font_path: Path):
        import uharfbuzz as hb
        from fontTools.ttLib import TTFont

        self._hb = hb
        self.font_path = Path(font_path)
        self.tt = TTFont(str(font_path))
        self.hb_font = hb.Font(hb.Face(hb.Blob.from_file_path(str(font_path))))
        self.glyph_set = self.tt.getGlyphSet()
        self._outline_cache: dict[str, tuple] = {}
        self._glyph_order = self.tt.getGlyphOrder()
        self._advances: dict[str, int] = {}
        self._buffer = hb.Buffer()

    def _shaped(self, text: str, features: frozenset[str], kern: bool = True):
        """Shape `text` into this shaper's one reused buffer and return it, with the `kern` feature on (HarfBuzz's default) or, with `kern` False, off."""
        hb = self._hb
        buf = self._buffer
        buf.clear_contents()
        # MONOTONE_CHARACTERS keeps each input character in its own cluster, so the ZWNJ slot stays identifiable.
        buf.cluster_level = hb.BufferClusterLevel.MONOTONE_CHARACTERS
        buf.add_str(text)
        buf.guess_segment_properties()
        settings = {tag: True for tag in features}
        if not kern:
            settings["kern"] = False
        hb.shape(self.hb_font, buf, settings)
        return buf

    def shape(self, text: str, features: frozenset[str], kern: bool = True) -> list[dict]:
        """Each slot of `text` shaped with `features` on: its glyph's name and id, its cluster, and its x advance and offsets."""
        buf = self._shaped(text, features, kern)
        names = self._glyph_order
        return [
            {
                "name": names[info.codepoint],
                "gid": info.codepoint,
                "cluster": info.cluster,
                "x_advance": pos.x_advance,
                "x_offset": pos.x_offset,
                "y_offset": pos.y_offset,
            }
            for info, pos in zip(buf.glyph_infos, buf.glyph_positions)
        ]

    def advance(self, glyph_name: str) -> int:
        """The glyph's `hmtx` advance: how far the pen moves at a slot nothing positions."""
        advance = self._advances.get(glyph_name)
        if advance is None:
            advance = self._advances[glyph_name] = self.tt["hmtx"][glyph_name][0]
        return advance

    def outline_signature(self, glyph_name: str) -> tuple:
        """The pen calls fontTools records as it draws the glyph."""
        cached = self._outline_cache.get(glyph_name)
        if cached is None:
            from fontTools.pens.recordingPen import RecordingPen

            pen = RecordingPen()
            self.glyph_set[glyph_name].draw(pen)
            cached = tuple(pen.value)
            self._outline_cache[glyph_name] = cached
        return cached

    def font_half(self) -> dict:
        """The facts' font half as this shaper reads it: the glyph order, each glyph's advance, and each glyph's outline class, counted from 0 in glyph order, a glyph whose drawing no earlier glyph drew taking the next one."""
        order = self.tt.getGlyphOrder()
        classes: dict[tuple, int] = {}
        return {
            "glyphs": order,
            "advances": [self.advance(name) for name in order],
            "outlines": [classes.setdefault(self.outline_signature(name), len(classes)) for name in order],
        }


@pytest.fixture
def one_facts(tmp_path_factory, request) -> Iterator[None]:
    """One facts process at a time across the engine suite's workers, under the bound `engine/test_sweep_boundary.py` holds its processes to."""
    from engine.pipeline import build_exec
    from engine.review import store_lock
    from engine.test_sweep_boundary import bounded

    basetemp = tmp_path_factory.getbasetemp()
    root = basetemp.parent if hasattr(request.config, "workerinput") else basetemp
    with store_lock.hold_flock(root / "sweep-facts-one.lock"):
        build_exec.ensure_built()
        with bounded():
            yield


def _checked_in_fonts(built: Path) -> list[Path]:
    """Every font under `FONT_ROOTS` and under `built`."""
    return sorted(path for root in (*FONT_ROOTS, built) for path in root.rglob("*.otf"))


def font_half_refusals(fonts: list[Path], scratch: Path) -> dict[str, str]:
    """Run the binary's facts over each of `fonts` alone, no table and no kern assignment, writing into `scratch`, and hold the glyph order, advances and outline classes it gives for each font it does not refuse to what `Shaper` reads. Returns each refused font, by its path under the repository or else its name, with the refusal the binary gives after the font's path."""
    from engine.pipeline.fixtures import mini_spec
    from engine.tools import sweep_facts_exec

    spec = mini_spec()
    refused: dict[str, str] = {}
    for index, font in enumerate(fonts):
        output = scratch / f"facts-{index}.json"
        try:
            sweep_facts_exec.sweep_facts(output, font, spec, None, "font-half", None)
        except sweep_facts_exec.SweepFactsRunError as error:
            label = font.relative_to(REPO_ROOT).as_posix() if font.is_relative_to(REPO_ROOT) else font.name
            refused[label] = str(error).removeprefix(f"{font}: ")
            continue
        facts = json.loads(output.read_text())
        expected = Shaper(font).font_half()
        assert {key: facts[key] for key in expected} == expected, font
    return refused


@pytest.mark.usefixtures("one_facts")
def test_the_facts_font_half_of_every_checked_in_font_is_what_fonttools_reads(sweep_mini_fonts, tmp_path):
    """Over each font alone, no table and no kern assignment, the binary gives the glyph order, advances and outline classes `Shaper` reads for every checked-in font the font compile wrote, every font of the sweeps' session build and the fonts of the review corpus inputs (`make_review_corpus.write_inputs`), and refuses each of the others, which fontTools reads, as `REFUSED_FONTS` states."""
    from engine.fixtures import make_review_corpus

    corpus = make_review_corpus.write_inputs(tmp_path / "review-corpus")
    checked_in = _checked_in_fonts(sweep_mini_fonts)
    built = [font for font in checked_in if font.is_relative_to(sweep_mini_fonts)]
    assert len(built) == len(sweep_cases.FONTS) + len(sweep_cases.LEAKY_FONTS)
    fonts = [*checked_in, *sorted(corpus.rglob("*.otf"))]
    assert len(fonts) > len(REFUSED_FONTS)
    assert font_half_refusals(fonts, tmp_path) == REFUSED_FONTS
