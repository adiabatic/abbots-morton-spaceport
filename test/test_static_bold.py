"""Tests for the Regular and Bold static fonts of all three families.

- The fonts are static CFF, with no `fvar`, `gvar`, `HVAR`, or `CFF2` table.
- RIBBI style linking: `OS/2.fsSelection` sets the Regular bit (0x40) or the Bold bit (0x20) and not the other, and `head.macStyle` sets the Bold bit (0x01) on Bold fonts only. Both set the WWS bit (0x100), since they differ in weight alone.
- `OS/2.usWeightClass` is 400 in Regular and 700 in Bold, so that fontconfig tells the two apart.
- The name table gives a family's Regular and Bold the same family name (ID 1), the subfamily names "Regular" and "Bold" (ID 2), and PostScript names ending in the style (ID 6).
- The ink of ·Pea, ·Tea, and ·Ah is `PIXEL_SIZE // 2` font units wider on the right in Bold, at the same height. In Senior and Junior a Quikscript glyph and the namer dot advance as much more, and every other glyph, and every glyph of Mono, keeps its Regular advance width.
- In Senior and Junior, a Quikscript letter stands as far from its neighbors' ink in Bold as in Regular, whether it joins them or not.
"""

from pathlib import Path

import pytest
import uharfbuzz as hb
from fontTools.pens.boundsPen import BoundsPen
from fontTools.ttLib import TTFont

ROOT = Path(__file__).resolve().parent.parent
SITE_DIR = ROOT / "site"

FAMILIES = [
    "AbbotsMortonSpaceportMono",
    "AbbotsMortonSpaceportSansJunior",
    "AbbotsMortonSpaceportSansSenior",
]
STYLES = ["Regular", "Bold"]

PIXEL_SIZE = 50
OVERSTRIKE = PIXEL_SIZE // 2  # 25 font units


def _path(family: str, style: str) -> Path:
    return SITE_DIR / f"{family}-{style}.otf"


@pytest.fixture(params=[(f, s) for f in FAMILIES for s in STYLES], ids=lambda p: f"{p[0]}-{p[1]}")
def font_pair(request: pytest.FixtureRequest) -> tuple[str, str, TTFont]:
    family, style = request.param
    return family, style, TTFont(_path(family, style))


@pytest.fixture(params=FAMILIES)
def family(request: pytest.FixtureRequest) -> tuple[str, TTFont, TTFont]:
    family = request.param
    return (
        family,
        TTFont(_path(family, "Regular")),
        TTFont(_path(family, "Bold")),
    )


class TestStaticCFFStructure:
    def test_no_fvar(self, font_pair):
        _, _, font = font_pair
        assert "fvar" not in font

    def test_no_gvar(self, font_pair):
        _, _, font = font_pair
        assert "gvar" not in font

    def test_no_hvar(self, font_pair):
        _, _, font = font_pair
        assert "HVAR" not in font

    def test_has_cff_not_cff2(self, font_pair):
        _, _, font = font_pair
        assert "CFF " in font
        assert "CFF2" not in font


class TestRIBBIStyleLinking:
    def test_fs_selection(self, font_pair):
        _, style, font = font_pair
        fs = font["OS/2"].fsSelection
        if style == "Regular":
            assert fs & 0x40, "Regular should have fsSelection REGULAR bit (0x40)"
            assert not (fs & 0x20), "Regular should not have fsSelection BOLD bit"
        else:
            assert fs & 0x20, "Bold should have fsSelection BOLD bit (0x20)"
            assert not (fs & 0x40), "Bold should not have fsSelection REGULAR bit"

    def test_wws(self, font_pair):
        _, _, font = font_pair
        assert (
            font["OS/2"].fsSelection & 0x100
        ), "a face that differs in weight alone should have fsSelection WWS bit (0x100)"

    def test_mac_style(self, font_pair):
        _, style, font = font_pair
        mac = font["head"].macStyle
        if style == "Regular":
            assert not (mac & 0x01), "Regular should not have macStyle Bold bit"
        else:
            assert mac & 0x01, "Bold should have macStyle Bold bit"

    def test_weight_class(self, font_pair):
        _, style, font = font_pair
        assert font["OS/2"].usWeightClass == {"Regular": 400, "Bold": 700}[style]

    def test_family_name_matches(self, family):
        _, regular, bold = family
        assert regular["name"].getDebugName(1) == bold["name"].getDebugName(1)

    def test_style_name_differs(self, family):
        _, regular, bold = family
        assert regular["name"].getDebugName(2) == "Regular"
        assert bold["name"].getDebugName(2) == "Bold"

    def test_postscript_name_suffix(self, font_pair):
        _, style, font = font_pair
        ps_name = font["name"].getDebugName(6)
        assert ps_name.endswith(f"-{style}")


class TestBoldOverstrikeWidens:
    """Bold draws each pixel `OVERSTRIKE` units wider to the right and leaves the pixel grid and glyph heights unchanged. A Quikscript glyph and the namer dot of Senior or Junior advance as much more."""

    def _bounds(self, font: TTFont, glyph_name: str):
        glyph_set = font.getGlyphSet()
        pen = BoundsPen(glyph_set)
        glyph_set[glyph_name].draw(pen)
        return pen.bounds  # (xMin, yMin, xMax, yMax) or None

    @pytest.mark.parametrize("glyph_name", ["qsPea", "qsTea", "qsAh"])
    def test_bold_glyph_wider_by_overstrike(self, family, glyph_name):
        _, regular, bold = family
        reg_bounds = self._bounds(regular, glyph_name)
        bold_bounds = self._bounds(bold, glyph_name)
        assert reg_bounds is not None
        assert bold_bounds is not None
        reg_x_min, reg_y_min, reg_x_max, reg_y_max = reg_bounds
        bold_x_min, bold_y_min, bold_x_max, bold_y_max = bold_bounds
        assert bold_x_min == reg_x_min
        assert bold_x_max - reg_x_max == OVERSTRIKE
        assert bold_y_min == reg_y_min
        assert bold_y_max == reg_y_max

    def test_a_quikscript_glyph_and_the_namer_dot_alone_advance_more(self, family):
        name, regular, bold = family
        reg_hmtx = regular["hmtx"].metrics
        bold_hmtx = bold["hmtx"].metrics
        assert set(reg_hmtx) == set(bold_hmtx)
        wider = {glyph for glyph, (advance, _) in reg_hmtx.items() if bold_hmtx[glyph][0] != advance}
        assert {bold_hmtx[glyph][0] - reg_hmtx[glyph][0] for glyph in wider} <= {OVERSTRIKE}
        quikscript = {glyph for glyph in reg_hmtx if glyph.startswith("qs")}
        assert len(quikscript) > 40
        dots = {"periodcentered", "periodcentered.lowered"}
        assert wider == (set() if name.endswith("Mono") else quikscript | dots)


# The Quikscript letters and the angle parentheses.
QUIKSCRIPT = [chr(code) for code in range(0xE650, 0xE67F) if code != 0xE66D]
NAMER_DOT = "\u00b7"
# A Latin letter, a digit, a mark, the namer dot and a Shavian letter.
OTHERS = ["a", "T", "4", ".", "\u201c", "\u2014", NAMER_DOT, "\U00010450"]


class TestBoldSpacing:
    """In Senior and Junior each glyph after one with ink starts `OVERSTRIKE` units farther from it than in Regular, where either is Quikscript, which is as far as the first one's ink reaches past Regular's. So the ink of the two is as far apart as in Regular, and two letters that join meet as they do there."""

    def _starts(self, font: hb.Font, text: str) -> list[tuple[int, int]]:
        """Each glyph of the shaped text and where its drawing starts, and then where the text ends."""
        buffer = hb.Buffer()
        buffer.add_str(text)
        buffer.guess_segment_properties()
        hb.shape(font, buffer)
        pen, out = 0, []
        for info, place in zip(buffer.glyph_infos, buffer.glyph_positions):
            out.append((info.codepoint, pen + place.x_offset))
            pen += place.x_advance
        return [*out, (-1, pen)]

    @pytest.mark.parametrize("family_name", FAMILIES[1:])
    def test_letters_stand_as_far_apart_as_in_regular(self, family_name):
        regular, bold = (
            hb.Font(hb.Face(hb.Blob.from_file_path(str(_path(family_name, style))))) for style in STYLES
        )
        texts = [first + second for first in QUIKSCRIPT for second in QUIKSCRIPT]
        texts += [text for one in QUIKSCRIPT for other in OTHERS for text in (one + other, other + one)]
        # Three letters, the outer ones each beside a join or a break of the middle one's.
        texts += [
            first + middle + last
            for first in QUIKSCRIPT[::4]
            for middle in QUIKSCRIPT
            for last in QUIKSCRIPT[::4]
        ]
        astray = []
        for text in texts:
            light, heavy = self._starts(regular, text), self._starts(bold, text)
            assert [glyph for glyph, _ in light] == [glyph for glyph, _ in heavy], text
            # The end of a text is as far from the ink of a Quikscript letter or a namer dot there as in Regular, and from any other's half a pixel less.
            ends_wider = text[-1] in [*QUIKSCRIPT, NAMER_DOT]
            wanted = [OVERSTRIKE * at for at in range(len(light))]
            wanted[-1] -= 0 if ends_wider else OVERSTRIKE
            if [there - here for (_, here), (_, there) in zip(light, heavy)] != wanted:
                astray.append(text)
        assert not astray, f"{len(astray)} of {len(texts)} texts: {[ascii(text) for text in astray[:20]]}"

    @pytest.mark.parametrize("family_name", FAMILIES[1:])
    def test_the_namer_dot_has_its_room_without_kerning(self, family_name):
        """A browser shapes the dot apart from the letter after it, so that no kerning between the two reaches the text. Before what is not Quikscript, a space among it, the dot is a middle dot, whose kerning takes the room back."""
        regular, bold = (
            hb.Font(hb.Face(hb.Blob.from_file_path(str(_path(family_name, style))))) for style in STYLES
        )
        ends = [self._starts(font, NAMER_DOT)[-1][1] for font in (regular, bold)]
        assert ends[1] - ends[0] == OVERSTRIKE
        for text in (f"{NAMER_DOT} a", f"{NAMER_DOT}{NAMER_DOT} "):
            light, heavy = self._starts(regular, text), self._starts(bold, text)
            assert heavy[-1][1] == light[-1][1], ascii(text)

    @pytest.mark.parametrize("family_name", FAMILIES[1:])
    def test_a_space_after_a_letter_is_as_wide_as_in_regular(self, family_name):
        regular, bold = (
            hb.Font(hb.Face(hb.Blob.from_file_path(str(_path(family_name, style))))) for style in STYLES
        )
        for letter in QUIKSCRIPT:
            light, heavy = (self._starts(font, f"{letter} {letter}") for font in (regular, bold))
            assert [there - here for (_, here), (_, there) in zip(light, heavy)] == [
                0,
                OVERSTRIKE,
                OVERSTRIKE,
                2 * OVERSTRIKE,
            ], ascii(letter)
