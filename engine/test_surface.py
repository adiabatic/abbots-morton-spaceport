"""Tests for engine/pipeline/surface.py's cell enumeration under feature configurations and its check of `cells:` rows, and for how `ams-build` draws a cell of the checked-in runes (`minting.realized`): its drawing bound in the order explicit `cells:` row, then side bindings, then the base drawing, its anchors and stubs, and the error for disagreeing side bindings. Most tests use the checked-in spec; the tests that load a rune text of their own use a synthetic rune."""

import textwrap
import warnings

import pytest

from engine.pipeline import glyph_chain_exec, minting, surface
from engine.pipeline.model import Bitmap, CellId
from engine.pipeline.spec_load import SpecError, SpecWarning, load_default_spec
from engine.test_spec_load import load_tmp_spec


@pytest.fixture(scope="module")
def spec():
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", SpecWarning)
        return load_default_spec()


def cells_as_tuples(spec, rune, features=frozenset()):
    return {(c.stance, c.entry, c.exit) for c in surface.enumerate_cells(spec, rune, features)}


def test_qsit_default_cells(spec):
    assert cells_as_tuples(spec, "qsIt") == {
        ("sole", "x-height", "baseline"),
        ("sole", "x-height", None),
        ("sole", "baseline", "x-height"),
        ("sole", "baseline", None),
        ("sole", None, "x-height"),
        ("sole", None, "baseline"),
        ("sole", None, None),
    }


def test_qsit_ss04_unlock_grants_the_both_sides_baseline_cell(spec):
    default = cells_as_tuples(spec, "qsIt")
    with_ss04 = cells_as_tuples(spec, "qsIt", frozenset({"ss04"}))
    assert with_ss04 - default == {("sole", "baseline", "baseline")}
    tagged = dict(surface.enumerate_cells_with_unlocks(spec, "qsIt", frozenset({"ss04"})))
    granted = tagged[CellId("qsIt", "sole", "baseline", "baseline", ())]
    assert len(granted) == 2
    assert [unlock.feature for unlock in granted] == ["ss04", "ss04"]
    assert all(unlock.when is not None for unlock in granted)


def test_qstea_cells_per_configuration(spec):
    default = cells_as_tuples(spec, "qsTea")
    assert default == {
        ("full", "baseline", None),
        ("full", "top", "baseline"),
        ("full", "top", None),
        ("full", None, "baseline"),
        ("full", None, None),
        ("half", "x-height", None),
        ("half", "top", "x-height"),
        ("half", "top", None),
        ("half", None, "x-height"),
        ("half", None, None),
    }
    assert cells_as_tuples(spec, "qsTea", frozenset({"ss05"})) - default == {("full", "baseline", "baseline")}
    ss05_tagged = dict(surface.enumerate_cells_with_unlocks(spec, "qsTea", frozenset({"ss05"})))
    (both_baseline,) = ss05_tagged[CellId("qsTea", "full", "baseline", "baseline", ())]
    assert both_baseline.feature == "ss05"
    assert both_baseline.when is None
    assert cells_as_tuples(spec, "qsTea", frozenset({"ss03"})) - default == {
        ("full", "x-height", "baseline"),
        ("full", "x-height", None),
    }
    tagged = dict(surface.enumerate_cells_with_unlocks(spec, "qsTea", frozenset({"ss03"})))
    assert tagged[CellId("qsTea", "half", "x-height", None, ())] == ()
    assert [unlock.feature for unlock in tagged[CellId("qsTea", "full", "x-height", None, ())]] == ["ss03"]


def test_qsmay_and_ligature_cells(spec):
    assert cells_as_tuples(spec, "qsMay") == {
        ("loop", "baseline", "x-height"),
        ("loop", "baseline", None),
        ("loop", "x-height", None),
        ("loop", None, "x-height"),
        ("loop", None, None),
        ("grounded-loop", "x-height", "baseline"),
        ("grounded-loop", "x-height", None),
        ("grounded-loop", None, "baseline"),
        ("grounded-loop", None, None),
    }
    assert cells_as_tuples(spec, "qsTea_qsOy") == {
        ("sole", None, "baseline"),
        ("sole", None, None),
    }


def test_qspea_pairings_and_dip_cells(spec):
    cells = cells_as_tuples(spec, "qsPea")
    assert ("half", "x-height", "x-height") in cells
    assert ("half", "x-height", "y6") in cells
    assert ("full", "baseline", "baseline") not in cells
    assert ("half", "y6", "y6") in cells


def drawn(spec, cell: CellId):
    """The cell's glyph record as `ams-build` draws it (`minting.realized`)."""
    return minting.realized(spec, [cell])[cell]


def sibling(spec, rune: str, stance: str, name: str) -> tuple[str, ...]:
    """A stance's named drawing, its rows padded to its width as a drawn record's are."""
    bitmap = spec.runes[rune].stances[stance].bitmaps[name]
    return tuple(row.ljust(bitmap.width) for row in bitmap.rows)


def test_an_explicit_cells_row_names_the_drawing_and_can_move_an_anchor(spec):
    record = drawn(spec, CellId("qsMay", "loop", "x-height", None, ()))
    assert record.bitmap == sibling(spec, "qsMay", "loop", "pulled-back-stubless")
    assert record.entry == (2, 5)
    assert record.safety_checks == (("exit", "x-height"),)
    record = drawn(spec, CellId("qsPea", "half", "x-height", "x-height", ()))
    assert (record.entry, record.exit) == ((0, 5), (4, 5))
    assert list(record.bitmap) == [
        " ## ",
        "#  #",
        "#  #",
        "#  #",
        "    ",
        "    ",
        "    ",
        "    ",
        "    ",
    ]
    record = drawn(spec, CellId("qsOy", "sole", "x-height", "baseline", ()))
    assert record.bitmap == sibling(spec, "qsOy", "sole", "open-on-the-left")
    assert (record.entry, record.exit) == ((0, 5), (5, 0))


def test_side_bindings_stubs_and_the_boundary_rendering(spec):
    record = drawn(spec, CellId("qsMay", "grounded-loop", "x-height", "baseline", ()))
    assert (record.entry, record.exit) == ((2, 5), (4, 0))
    # The entry row's stub inks its column only while the entry is not joined, so the joined cell lacks it.
    assert list(record.bitmap) == [
        "  # ",
        " #  ",
        " #  ",
        "#   ",
        "#   ",
        "# ##",
        "#  #",
        "#  #",
        " ## ",
    ]
    # The exit-none cell with no adjustment tokens is the boundary rendering: its exit was never declined, so the base drawing is used, connector ink included. ·May's pulled-back binding is on the entry side only, so there is no ex-bind rendering on the exit side.
    base = spec.runes["qsMay"].stances["loop"].bitmap
    assert drawn(spec, CellId("qsMay", "loop", None, None, ())).bitmap == tuple(
        row.ljust(base.width) for row in base.rows
    )
    record = drawn(spec, CellId("qsMay", "loop", "baseline", "x-height", ()))
    assert record.bitmap == tuple(row.ljust(base.width) for row in base.rows)
    assert (record.entry, record.exit) == ((0, 0), (5, 5))


def test_each_declined_exit_that_declines_safely_is_checked(spec):
    assert drawn(spec, CellId("qsIt", "sole", "x-height", None, ())).safety_checks == (
        ("exit", "baseline"),
        ("exit", "x-height"),
    )
    assert drawn(spec, CellId("qsMay", "grounded-loop", "x-height", None, ())).safety_checks == (
        ("exit", "baseline"),
    )


def test_exit_ink_rows_and_entry_stubs_are_drawn(spec):
    record = drawn(spec, CellId("qsPea", "half", None, "x-height", ()))
    assert record.exit_ink_y == 6
    assert record.safety_checks == (("exit", "y6"),)
    assert Bitmap(record.bitmap, record.y_offset).row_for_y(5) == "   #"
    record = drawn(spec, CellId("qsPea", "full", "x-height", "baseline", ()))
    assert Bitmap(record.bitmap, record.y_offset).row_for_y(5) == "#  #"
    assert drawn(spec, CellId("qsTea", "half", None, "x-height", ())).entry_curs_only is None
    # A cell only an unlock offers places its anchor by convention on the base drawing.
    assert drawn(spec, CellId("qsTea", "full", "x-height", None, ())).entry == (0, 5)


def test_a_cell_no_stance_offers_is_refused(spec):
    with pytest.raises(glyph_chain_exec.GlyphChainError, match="never offers"):
        drawn(spec, CellId("qsIt", "sole", "top", None, ()))
    with pytest.raises(glyph_chain_exec.GlyphChainError, match="no feature configuration"):
        drawn(spec, CellId("qsIt", "sole", "x-height", "x-height", ()))


def test_effective_rows_synthesize_unlock_anchors(spec):
    entries, exits, granted = surface.effective_rows(spec, "qsTea", "full", frozenset({"ss03"}))
    assert entries["x-height"].x == 0
    assert [unlock.feature for unlock in granted[("entry", "x-height")]] == ["ss03"]
    entries, _exits, _granted = surface.effective_rows(spec, "qsTea", "full", frozenset())
    assert "x-height" not in entries


DISAGREEING_RUNE = textwrap.dedent("""\
    rune: qsMay
    codepoint: 0xE665
    ductus:
      sole: |
        A loop.
    stances:
      sole:
        motion: sole
        bitmap: ["##", "##", "##", "##", "##", "##"]
        bitmaps:
          entry-form: {bitmap: ["# ", "# ", "# ", "# ", "# ", "##"]}
          exit-form: {bitmap: [" #", " #", " #", " #", " #", "##"]}
        surface:
          entries:
            x-height: {x: 0, joined: entry-form}
          exits:
            baseline: {x: 2, unjoined: exit-form}
            x-height: {x: 2, unjoined: safe}
    """)


def test_side_binding_disagreement_is_a_build_error(tmp_path):
    spec = load_tmp_spec(tmp_path, {"qsMay": DISAGREEING_RUNE})
    with pytest.raises(glyph_chain_exec.GlyphChainError) as caught:
        drawn(spec, CellId("qsMay", "sole", "x-height", "x-height", ()))
    message = str(caught.value)
    assert "disagreeing side bindings" in message
    assert "entry-form" in message and "exit-form" in message
    assert "CellId(rune='qsMay', stance='sole', entry='x-height', exit='x-height'" in message


def test_explicit_cells_row_settles_the_disagreement(tmp_path):
    text = DISAGREEING_RUNE.replace(
        "      exits:",
        "      cells:\n      - {entry: x-height, exit: x-height, bitmap: entry-form}\n      exits:",
    )
    spec = load_tmp_spec(tmp_path, {"qsMay": text})
    assert drawn(spec, CellId("qsMay", "sole", "x-height", "x-height", ())).bitmap == sibling(
        spec, "qsMay", "sole", "entry-form"
    )


def test_cell_binding_watchdog_warns_on_dead_rows(tmp_path):
    text = DISAGREEING_RUNE.replace(
        "      exits:",
        "      pairings:\n"
        "        never: [{entry: x-height, exit: x-height}]\n"
        "      cells:\n"
        "      - {entry: x-height, exit: x-height, bitmap: entry-form}\n"
        "      exits:",
    )
    spec = load_tmp_spec(tmp_path, {"qsMay": text})
    with pytest.warns(SpecWarning, match="matches no enumerable cell"):
        surface.check_cell_bindings(spec)


def test_real_cell_bindings_all_match(spec):
    with warnings.catch_warnings():
        warnings.simplefilter("error", SpecWarning)
        surface.check_cell_bindings(spec)


@pytest.mark.parametrize(
    ("entry", "exit", "exempt"),
    [
        ("x: 0, x_off_convention: true", "x: 3, unjoined: safe", ("entry",)),
        ("x: 0", "x: 3, unjoined: safe, x_off_convention: true", ("exit",)),
    ],
)
def test_x_off_convention_exempts_only_its_own_side(tmp_path, entry, exit, exempt):
    """The record drawn names the side whose row sets the flag, and no other."""
    text = textwrap.dedent("""\
        rune: qsIt
        codepoint: 0xE670
        ductus:
          sole: |
            A vertical stroke.
        stances:
          sole:
            motion: sole
            bitmap: [" #", " #", " #", " #", " #", " #"]
            surface:
              entries:
                baseline: {ENTRY}
              exits:
                baseline: {EXIT}
        """)
    spec = load_tmp_spec(tmp_path, {"qsIt": text.replace("ENTRY", entry).replace("EXIT", exit)})
    assert drawn(spec, CellId("qsIt", "sole", "baseline", "baseline", ())).convention_exempt == exempt
