"""Tests of the kern editor's check of the breaks an edit moves (`defects.check_kerned_breaks`), over drawings made for each case. The build's gates, which make the same check of every kerned break, are tested in `engine/build-blood/defects_tests.blood`."""

from dataclasses import replace

from engine.pipeline import defects
from engine.pipeline.fixtures import mini_spec
from engine.pipeline.model import (
    Bitmap,
    CellId,
    CosmeticRecord,
    FeatureInfo,
    GlyphRecord,
)
from engine.pipeline.table import TABLE, JoinRow, JoinTable

LEFT = CellId("qsIt", "sole", None, None, ())
RIGHT = CellId("qsMay", "loop", None, None, ())


def _glyphs(left, right, advance=None) -> dict[CellId, GlyphRecord]:
    return {
        LEFT: GlyphRecord(name="l", bitmap=left, y_offset=0, advance_width=advance),
        RIGHT: GlyphRecord(name="r", bitmap=right, y_offset=0),
    }


def _check(left, right, advance=None, kern=-1, allow=()) -> defects.DefectReport:
    return defects.check_kerned_breaks(frozenset(allow), _glyphs(left, right, advance), {(LEFT, RIGHT): kern})


def _signatures(found) -> list[str]:
    assert all(defect.code == "E-CONTACT" for defect in found)
    return [defect.signature for defect in found]


def test_a_break_touches_and_then_overlaps_as_the_kern_deepens():
    """A break sits at the left glyph's compiled advance (its widest row plus two blank pixels, less the Senior tightening's pixel) plus the kern stage's value, so two bars one pixel wide stand one blank column apart unkerned, touch at a kern of -1, and overlap at -2."""
    for kern, found in (
        (0, []),
        (1, []),
        (-1, ["contact:l:r:touch:edges1:kern-1"]),
        (-2, ["contact:l:r:overlap:px1:kern-2"]),
    ):
        assert _signatures(_check(("#",), ("#",), kern=kern).errors) == found


def test_an_overlap_with_no_kern_is_found_and_its_signature_names_none():
    """An edit that takes a pair's kern away moves its break to 0."""
    assert _signatures(_check(("#",), ("#",), advance=0, kern=0).errors) == ["contact:l:r:overlap:px1"]


def test_a_kern_that_makes_unjoined_letters_touch_or_pass_names_the_kern_the_rows_and_the_size():
    """What a kern does to the ink two unjoined letters do not share. A pixel edge where they touch, side by side or one above the other, counts and a corner does not, and a row where the right letter's ink has gone past the left's counts how far. A bless holds one kern and one size. A row that is passed with no kern is not the kern's doing, and letters that touch with no kern are left alone."""

    def found(*args, **kwargs):
        return [(d.signature, d.message) for d in _check(*args, **kwargs).errors]

    def touch(edges, rows, kern=-1):
        return (
            f"contact:l:r:touch:edges{edges}:kern{kern:+d}",
            f"l + r: a kern of {kern:+d} makes the ink touch at rows {rows}, pixel edges shared: {edges}",
        )

    def past(pixels, rows, kern=-1):
        return (
            f"contact:l:r:past:px{pixels}:kern{kern:+d}",
            f"l + r: a kern of {kern:+d} carries the right glyph's ink past the left's at rows {rows}, pixels past: {pixels}",
        )

    bar = ("#", "#", "#")
    assert found(bar, bar) == [touch(3, "[0, 1, 2]")]
    assert found(bar, ("#", " ", "#")) == [touch(2, "[0, 2]")]
    for stacked, rows in ((("#", " ", " "), "[1, 2]"), ((" ", " ", "#"), "[0, 1]")):
        assert found((" ", "#", " "), stacked) == []
        assert found((" ", "#", " "), stacked, advance=1) == [touch(1, rows)]
    assert found(("#", "#"), (" #", "##"), advance=1) == [
        ("contact:l:r:overlap:px1:kern-1", "l + r: ink overlap at [(0, 0)]"),
        touch(1, "[1]"),
    ]
    assert found(("##", " #"), (" ", "#"), advance=1) == [touch(2, "[0, 1]"), past(1, "[0]")]
    assert found(bar, bar, kern=-3) == [touch(3, "[0, 1, 2]", -3), past(3, "[0, 1, 2]", -3)]
    assert found(bar, bar, kern=-4) == [past(6, "[0, 1, 2]", -4)]
    assert found(("##", "# "), ("#", "#"), kern=-5) == [past(5, "[0, 1]", -5)]
    assert found(("#", " "), (" ", "#"), kern=-4) == []
    assert found(bar, bar, advance=0, kern=1) == [touch(3, "[0, 1, 2]", 1)]
    # With no kern the right letter's ink is on the left's last column, which the kern then carries it past, or one column past it already.
    assert found(("  #",), ("#",), advance=2, kern=-2) == [past(2, "[0]", -2)]
    assert found(("  #",), ("#",), advance=1, kern=-2) == []
    assert found(bar, bar, advance=1, kern=0) == []
    for kern, entry, others in (
        (-1, touch(3, "[0, 1, 2]"), ("touch:edges2:kern-1", "touch:edges3:kern-2")),
        (-4, past(6, "[0, 1, 2]", -4), ("past:px5:kern-4", "past:px6:kern-5")),
    ):
        assert found(bar, bar, kern=kern, allow=[entry[0]]) == []
        for other in others:
            assert found(bar, bar, kern=kern, allow=[f"contact:l:r:{other}"]) == [entry]


def test_a_kern_that_carries_a_joined_letter_into_one_two_places_away_is_found():
    """The third letter joins the second and reaches back under it, toward the first. The kern between the first two moves it as well, so it meets the first before the second does. A join and a break that no combination of the stylistic sets reaches together are in no text, and the same holds the other way round for a letter that reaches over the second from before it."""
    beyond = CellId("qsNo", "bare", "baseline", None, ())

    def found(kern, under=1, mirrored=False, joined=True):
        if mirrored:
            order = (beyond, LEFT, RIGHT)
            drawings = (("###", "  #", "  #"), (" ", " ", "#"), ("#", " ", " "))
        else:
            order = (LEFT, RIGHT, beyond)
            drawings = ((" ", " ", "#"), ("#", " ", " "), ("   ", "   ", "###"))
        glyphs = {
            cell: GlyphRecord(
                name=name,
                bitmap=drawing,
                y_offset=0,
                exit=(len(drawing[0]), 0),
                entry=(1, 0),
            )
            for cell, name, drawing in zip(order, "abc", drawings, strict=True)
        }
        kerned = order[1:] if mirrored else order[:2]
        rows = [("a", "b", "baseline", 0, under), ("b", "c", "break", 0, 1)]
        if not mirrored:
            rows = [("a", "b", "break", 0, 1), ("b", "c", "baseline", 0, under)]
        joins = defects.joined_cells(
            JoinTable(config=TABLE, rows=tuple(JoinRow(*row) for row in rows)), glyphs
        )
        report = defects.check_kerned_breaks(
            frozenset(), glyphs, {kerned: kern}, joined=joins if joined else None
        )
        return [one for one in _signatures(report.errors) if one.startswith("contact:a:b:c:")]

    assert found(0) == []
    assert found(-1) == ["contact:a:b:c:touch:edges1:kern-1"]
    assert found(-2) == ["contact:a:b:c:overlap:px1:kern-2"]
    assert found(-2, under=2) == [] and found(-2, joined=False) == []
    assert found(0, mirrored=True) == [] and found(-2, mirrored=True) != []


def test_a_bless_at_one_kern_does_not_cover_a_deeper_one():
    """The signature names the kern, so the entry blessing the overlap at -2 leaves the same pair at -4 an error. The bars are three pixels wide, so both kerns overlap."""
    blessed = "contact:l:r:overlap:px1:kern-2"
    shallow = _check(("###",), ("###",), kern=-2, allow=[blessed])
    assert _signatures(shallow.errors) == [] and _signatures(shallow.blessed) == [blessed]
    deep = _check(("###",), ("###",), kern=-4, allow=[blessed])
    assert _signatures(deep.errors) == ["contact:l:r:overlap:px3:kern-4"] and deep.blessed == []


def test_a_cosmetic_copy_is_checked_in_its_cell_s_place():
    """The copies' bars reach both edges of cells whose own bars stand clear of each other, so the kern that leaves the cells apart puts the copies' ink into it."""
    spec = mini_spec()
    glyphs = _glyphs(("#  ",), ("  #",))
    registry = replace(
        spec.registry,
        features={**spec.registry.features, "ss06": FeatureInfo(kind="taste", overlay="cosmetic")},
    )
    runes = dict(spec.runes)
    for cell in glyphs:
        drawn = CosmeticRecord(cell.rune, "ss06", cell.stance, Bitmap(("###",), 0))
        runes[cell.rune] = replace(runes[cell.rune], cosmetic=(drawn,))
    redrawn = replace(spec, registry=registry, runes=runes)
    expected = {
        -2: ["contact:l.ss06:r.ss06:overlap:px1:kern-2"],
        -3: [
            "contact:l.ss06:r:touch:edges1:kern-3",
            "contact:l:r.ss06:touch:edges1:kern-3",
            "contact:l.ss06:r.ss06:overlap:px2:kern-3",
        ],
        -4: [
            "contact:l.ss06:r:overlap:px1:kern-4",
            "contact:l:r.ss06:overlap:px1:kern-4",
            "contact:l.ss06:r.ss06:overlap:px3:kern-4",
        ],
    }
    for value, signatures in expected.items():
        for one, wanted in ((spec, []), (redrawn, signatures)):
            report = defects.check_kerned_breaks(
                frozenset(), glyphs, {(LEFT, RIGHT): value}, defects.cosmetic_glyphs(one, glyphs)
            )
            assert _signatures(report.errors) == wanted
