"""Tests for engine.pipeline.geometry on the fixture spec (`fixtures.mini_spec`). The trim and bind tests build those adjustment tokens by hand, because the fixture's own settlement never produces them."""

import pytest

from engine.pipeline import geometry
from engine.pipeline.fixtures import mini_spec
from engine.pipeline.model import CellId, CellPlan, GlyphRecord, Stub, parse_adjustment


@pytest.fixture(scope="module")
def spec():
    return mini_spec()


def _realize(spec, rune, stance, entry, exit, adjustments=(), **plan_kwargs):
    cell = CellId(rune, stance, entry, exit, tuple(adjustments))
    return geometry.realize(spec, CellPlan(cell=cell, **plan_kwargs))


class TestParseAdjustment:
    def test_tokens(self):
        assert parse_adjustment("locked") == ("locked", None, None)
        assert parse_adjustment("en-ext-1") == ("ext", "en", 1)
        assert parse_adjustment("ex-con-2") == ("con", "ex", 2)
        assert parse_adjustment("en-trim-1") == ("trim", "en", 1)
        assert parse_adjustment("ex-bind-pulled-back") == ("bind", "ex", "pulled-back")

    def test_rejects_garbage(self):
        with pytest.raises(ValueError):
            parse_adjustment("before-day")


class TestDisplayName:
    def test_bare_default_stance(self, spec):
        assert geometry.display_name(spec, CellId("qsIt", "sole", None, None, ())) == "qsIt"

    def test_isolated_cell_keeps_the_base_drawing_exit(self, spec):
        assert geometry.isolated_cell(spec, "qsMay") == CellId("qsMay", "loop", None, "x-height", ())
        assert geometry.isolated_cell(spec, "qsIt") == CellId("qsIt", "sole", None, None, ())
        assert geometry.display_name(spec, CellId("qsMay", "loop", None, "x-height", ())) == "qsMay"

    def test_unjoined_exit_gets_a_distinct_marker(self, spec):
        assert geometry.display_name(spec, CellId("qsMay", "loop", None, None, ())) == "qsMay.ex-wd"
        assert (
            geometry.display_name(spec, CellId("qsMay", "loop", "x-height", None, ())) == "qsMay.en-y5.ex-wd"
        )

    def test_anchors_render_as_y_values(self, spec):
        name = geometry.display_name(spec, CellId("qsIt", "sole", "x-height", "baseline", ()))
        assert name == "qsIt.en-y5.ex-y0"

    def test_non_default_stance_is_named(self, spec):
        name = geometry.display_name(spec, CellId("qsMay", "grounded-loop", None, "baseline", ()))
        assert name == "qsMay.grounded-loop.ex-y0"

    def test_adjustments_appended(self, spec):
        name = geometry.display_name(spec, CellId("qsMay", "loop", "baseline", "x-height", ("en-ext-1",)))
        assert name == "qsMay.en-y0.ex-y5.en-ext-1"

    def test_long_names_hash_overflow(self, spec):
        cell = CellId(
            "qsMay", "grounded-loop", "x-height", "baseline", tuple(f"en-ext-{n}" for n in range(9))
        )
        name = geometry.display_name(spec, cell)
        assert len(name.encode()) <= 63


class TestRealizeBase:
    def test_bare_may_keeps_base_bitmap_and_intrinsic_exit(self, spec):
        record = geometry.realize(spec, CellPlan(cell=CellId("qsMay", "loop", None, "x-height", ())))
        assert record.bitmap == spec.runes["qsMay"].stances["loop"].bitmap.rows
        assert record.exit == (5, 5)
        assert record.entry is None

    def test_entered_baseline_cell(self, spec):
        record = geometry.realize(spec, CellPlan(cell=CellId("qsMay", "loop", "baseline", "x-height", ())))
        assert record.entry == (0, 0)
        assert record.exit == (5, 5)

    def test_unjoined_exit_renders_bound_form(self, spec):
        plan = CellPlan(cell=CellId("qsMay", "loop", "x-height", None, ()), bitmap="pulled-back", entry_x=3)
        record = geometry.realize(spec, plan)
        assert record.bitmap == spec.runes["qsMay"].stances["loop"].bitmaps["pulled-back"].rows
        assert record.entry == (3, 5)
        assert record.exit is None

    def test_grounded_joined_anchor_override(self, spec):
        plan = CellPlan(
            cell=CellId("qsMay", "grounded-loop", "x-height", "baseline", ()),
            bitmap="pulled-back-grounded",
        )
        record = geometry.realize(spec, plan)
        assert record.entry == (
            2,
            5,
        )  # the entry row's joined_x applies when the plan binds its joined bitmap
        assert record.exit == (4, 0)


class TestStubArithmetic:
    def test_pea_entry_dip_appears_when_live(self, spec):
        plan = CellPlan(
            cell=CellId("qsPea", "full", "x-height", None, ()),
            entry_stub=Stub(cols=(0,), inks_when="joined"),
        )
        record = geometry.realize(spec, plan)
        y5_row = record.bitmap[3]
        assert y5_row == "#  #"
        assert record.entry == (0, 5)

    def test_pea_dip_absent_when_unjoined(self, spec):
        plan = CellPlan(
            cell=CellId("qsPea", "full", None, "baseline", ()),
            entry_stub=Stub(cols=(0,), inks_when="joined"),
        )
        record = geometry.realize(spec, plan)
        assert record.bitmap[3] == "   #"

    def test_pea_half_exit_dip(self, spec):
        plan = CellPlan(
            cell=CellId("qsPea", "half", None, "x-height", ()),
            exit_stub=Stub(cols=(3,), inks_when="joined"),
            exit_ink_y=6,
        )
        record = geometry.realize(spec, plan)
        assert record.bitmap[3] == "   #"
        assert record.exit == (4, 5)

    def test_pea_both_dips_explicit_cell(self, spec):
        plan = CellPlan(
            cell=CellId("qsPea", "half", "x-height", "x-height", ()),
            bitmap="half-dips-both-sides",
            exit_ink_y=6,
        )
        record = geometry.realize(spec, plan)
        assert record.bitmap[3] == "#  #"
        assert record.entry == (0, 5)
        assert record.exit == (4, 5)

    def test_joined_stub_polarity_removes_ink_when_live(self, spec):
        plan = CellPlan(
            cell=CellId("qsPea", "full", "x-height", None, ()),
            entry_stub=Stub(cols=(3,), inks_when="unjoined"),
        )
        record = geometry.realize(spec, plan)
        assert record.bitmap[3] == "    "


class TestExtensions:
    def test_exit_extension_adds_connector_and_shifts_anchor(self, spec):
        record = _realize(spec, "qsMay", "loop", None, "x-height", ["ex-ext-1"])
        assert record.bitmap[0] == "   ###"
        assert record.exit == (6, 5)

    def test_entry_extension_prepends_and_shifts_exit(self, spec):
        record = _realize(spec, "qsMay", "loop", "baseline", "x-height", ["en-ext-1"])
        assert record.bitmap[5] == "##### "
        assert record.entry == (0, 0)
        assert record.exit == (6, 5)

    def test_double_extension_matches_prototype_geometry(self, spec):
        record = _realize(spec, "qsMay", "loop", "baseline", "x-height", ["en-ext-1", "ex-ext-1"])
        assert record.bitmap == (
            "    ###",
            "   #   ",
            "   #   ",
            "  #    ",
            "  #    ",
            "#####  ",
            "  #  # ",
            "  #  # ",
            "   ##  ",
        )
        assert record.entry == (0, 0)
        assert record.exit == (7, 5)

    def test_it_exit_extension(self, spec):
        record = _realize(spec, "qsIt", "sole", "x-height", "baseline", ["ex-ext-1"])
        assert record.bitmap == ("# ", "# ", "# ", "# ", "# ", "##")
        assert record.exit == (2, 0)

    def test_contract_removes_connector_and_pulls_anchor(self, spec):
        record = _realize(spec, "qsMay", "loop", None, "x-height", ["ex-con-1"])
        assert record.bitmap[0] == "   # "
        assert record.exit == (4, 5)

    def test_trim_blanks_ink_but_keeps_anchor(self, spec):
        record = _realize(spec, "qsIt", "sole", "x-height", "baseline", ["en-trim-1"])
        assert record.bitmap[0] == " "
        assert record.entry == (0, 5)
        assert "entry" in record.convention_exempt

    def test_bind_substitutes_sibling_and_recomputes_anchors(self, spec):
        record = _realize(spec, "qsMay", "loop", "x-height", None, ["en-bind-pulled-back-stubless"])
        assert record.bitmap == spec.runes["qsMay"].stances["loop"].bitmaps["pulled-back-stubless"].rows
        assert record.entry == (2, 5)

    def test_an_extension_is_drawn_on_the_bound_bitmap_whichever_side_binds(self, spec):
        """·May entered at the baseline after an extended join, its x-height exit declined: settlement writes the entry's extension before the exit's bind, and the drawing keeps both."""
        bound = _realize(spec, "qsMay", "loop", "baseline", None, ["ex-bind-pulled-back"])
        record = _realize(spec, "qsMay", "loop", "baseline", None, ["en-ext-1", "ex-bind-pulled-back"])
        baseline = len(bound.bitmap) - 1 + bound.y_offset
        assert record.bitmap == tuple(
            ("#" if index == baseline else " ") + row for index, row in enumerate(bound.bitmap)
        )
        assert record.entry == bound.entry == (0, 0)

    def test_binds_of_two_bitmaps_on_one_cell_are_refused(self, spec):
        with pytest.raises(
            geometry.GeometryError,
            match="'en-bind-pulled-back-stubless' and 'ex-bind-pulled-back' on .* bind two drawings",
        ):
            _realize(
                spec,
                "qsMay",
                "loop",
                "x-height",
                None,
                ["en-bind-pulled-back-stubless", "ex-bind-pulled-back"],
            )
        twice = _realize(
            spec, "qsMay", "loop", "x-height", None, ["en-bind-pulled-back", "ex-bind-pulled-back"]
        )
        assert twice.bitmap == spec.runes["qsMay"].stances["loop"].bitmaps["pulled-back"].rows

    def test_locked_drops_the_entry(self, spec):
        record = _realize(spec, "qsIt", "sole", "x-height", "baseline", ["locked"])
        assert record.entry is None
        assert record.exit == (1, 0)


class TestJunctionGap:
    def test_it_into_may_baseline_gap_zero(self, spec):
        left = _realize(spec, "qsIt", "sole", None, "baseline")
        right = _realize(spec, "qsMay", "loop", "baseline", "x-height")
        assert geometry.junction_gap(left, right, "baseline") == 0

    def test_extended_junction_still_gap_zero(self, spec):
        left = _realize(spec, "qsIt", "sole", "x-height", "baseline", ["ex-ext-1"])
        right = _realize(spec, "qsMay", "loop", "baseline", "x-height")
        assert geometry.junction_gap(left, right, "baseline") == 0

    def test_nonzero_gap_detected(self):
        left = GlyphRecord(name="left", bitmap=("#",), y_offset=0, exit=(1, 0))
        right = GlyphRecord(name="right", bitmap=(" #",), y_offset=0, entry=(0, 0))
        assert geometry.junction_gap(left, right, "baseline") == 1

    def test_overlap_is_negative(self):
        left = GlyphRecord(name="left", bitmap=("##",), y_offset=0, exit=(1, 0))
        right = GlyphRecord(name="right", bitmap=("#",), y_offset=0, entry=(0, 0))
        assert geometry.junction_gap(left, right, "baseline") == -1

    def test_requires_live_sides(self):
        bare = GlyphRecord(name="bare", bitmap=("#",), y_offset=0)
        with pytest.raises(geometry.GeometryError):
            geometry.junction_gap(bare, bare, "baseline")


class TestUnjoinedSafety:
    def test_bar_exit_is_safe(self, spec):
        record = _realize(spec, "qsIt", "sole", None, None)
        assert geometry.verify_unjoined_safe(record, "exit", "baseline")
        assert geometry.verify_unjoined_safe(record, "exit", "x-height")

    def test_may_connector_is_unsafe(self, spec):
        record = geometry.realize(spec, CellPlan(cell=CellId("qsMay", "loop", None, "x-height", ())))
        assert not geometry.verify_unjoined_safe(record, "exit", "x-height")

    def test_empty_row_is_safe(self, spec):
        record = geometry.realize(spec, CellPlan(cell=CellId("qsPea", "half", None, None, ())))
        assert geometry.verify_unjoined_safe(record, "exit", "x-height")

    def test_pea_half_y6_exit_is_safe(self, spec):
        record = geometry.realize(spec, CellPlan(cell=CellId("qsPea", "half", None, "y6", ())))
        assert geometry.verify_unjoined_safe(record, "exit", "y6")

    @pytest.mark.parametrize(
        ("rows", "exit_reach", "entry_reach"),
        [
            (("  #", "###"), 0, 2),
            (("#  ", "###"), 2, 0),
            (("   ", "# #"), 1, 1),
            (("   ", "###"), 3, 3),
            (("###", "   "), 0, 0),
        ],
    )
    def test_reach_counts_the_pixels_before_a_stroke_or_a_blank(self, rows, exit_reach, entry_reach):
        record = GlyphRecord(name="g", bitmap=rows, y_offset=0)
        assert geometry.reaching_ink(record, "exit", "baseline") == exit_reach
        assert geometry.reaching_ink(record, "entry", "baseline") == entry_reach

    @pytest.mark.parametrize(
        ("rows", "exit_apart", "entry_apart"),
        [
            (("#    ", " #   "), 0, 0),
            (("#    ", "  #  "), 1, 1),
            (("#    ", "  ## "), 1, 1),
            (("#    ", "    #"), 3, 3),
            (("#   #", " #   "), 2, 2),
            (("     ", "#  ##"), 2, 2),
            (("#    ", "#    "), 0, 0),
            (("     ", " ##  "), 0, 0),
            (("#  ", "   ", "   ", " # "), 2, 2),
        ],
    )
    def test_apart_is_the_blank_between_the_reaching_piece_and_the_rest(self, rows, exit_apart, entry_apart):
        record = GlyphRecord(name="g", bitmap=rows, y_offset=0)
        assert geometry.reach_apart(record, "exit", "baseline") == exit_apart
        assert geometry.reach_apart(record, "entry", "baseline") == entry_apart


class TestNearestGap:
    @pytest.mark.parametrize(
        ("left", "right", "gap"),
        [
            (("#  ", "## ", "   "), ("#", "#", " "), 0),
            (("#  ", "   "), ("  #", "#  "), 3),
            (("###", "#  "), ("#", " "), -1),
            (("#  ", "   "), ("   ", "  #"), 3),
            (("   ",), ("#",), None),
            (("#",), (" ",), None),
        ],
    )
    def test_it_is_the_smallest_of_any_row_both_sides_ink(self, left, right, gap):
        left = GlyphRecord(name="left", bitmap=left, y_offset=0, exit=(3, 0))
        right = GlyphRecord(name="right", bitmap=right, y_offset=0, entry=(1, 0))
        assert geometry.nearest_gap(left, right) == gap

    def test_a_pair_with_no_anchor_has_none(self):
        bare = GlyphRecord(name="bare", bitmap=("#",), y_offset=0)
        assert geometry.nearest_gap(bare, bare) is None
