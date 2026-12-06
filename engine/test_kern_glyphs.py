"""Tests for the kern glyphs: the punctuation marks the registry lists, which kern against the letters.

They follow one mark through every layer: the loader (`spec_load._load_kern_glyphs`), the kern stage's breaks and records (`kern.collect_breaks`, `kern.resolve`), the kern lookup's plan, the contact check, the conformance sweep's kern reading, the keys (`fingerprint`), the block writer (`kern_writer.locate_glyph`), the routes' edits, and the inventory's texts. The alphabet is engine/test_kern.py's, over a registry that lists the marks and a small glyph file written under `tmp_path`, so no test reads glyph_data/punctuation.yaml.
"""

from __future__ import annotations

import dataclasses
import json
import textwrap
import warnings
from pathlib import Path

import pytest
import yaml

from engine.pipeline import defects, emit_gpos, fingerprint, kern, kern_inventory, kern_parity, spec_load
from engine.pipeline import table as table_module
from engine.pipeline.model import CellId, ResolvedSpec, kern_glyph_cell
from engine.pipeline.settle import cell_label
from engine.pipeline.table import DecisionTable
from engine.review import kern_routes, kern_writer
from engine.test_kern import (
    IT,
    LIGATURE_FULL,
    NO_FLIPPED,
    NO_LOOP,
    REGISTRY_WITH_ZWNJ,
    TEA_FULL,
    TEA_HALF,
    _alphabet,
    cell,
    realized,
    tables,
    values,
)

MARKS = ("period", "periodcentered", "periodcentered.lowered", "quotedblleft", "qsAngleParenLeft")
MARKED_REGISTRY = (
    REGISTRY_WITH_ZWNJ.replace(
        "  zwnj: {codepoint: 0x200C, splits_runs: true}\n",
        "  zwnj: {codepoint: 0x200C, splits_runs: true}\n  namer-dot: {codepoint: 0x00B7, splits_runs: false}\n",
    ).replace(
        "  can-enter-at-baseline: {can_enter_at: baseline}\n",
        "  can-enter-at-baseline: {can_enter_at: baseline}\n  shorts: {height_class: short}\n",
    )
    + "kern_glyphs: [MARKS]\n"
)
PUNCTUATION = textwrap.dedent("""\
    glyphs:
      space:  # U+0020
        advance_width: 7
        bitmap: []

      period:  # . U+002E, as Mono draws it
        bitmap:
          - "  #  "

      period.prop:  # . U+002E
        bitmap:
          - "#"
          - "#"

      periodcentered.prop:  # · U+00B7
        y_offset: 3
        bitmap:
          - "#"
          - "#"

      periodcentered.lowered.prop:  # ·, lowered before Short letters
        y_offset: 2
        bitmap:
          - "#"
          - "#"

      quotedblleft.prop:  # “ U+201C
        y_offset: 5
        bitmap:
          - "# #"
          - "# #"
          - " ##"

      qsAngleParenLeft:  # U+E66E
        y_offset: -3
        bitmap:
          - " #"
          - "# "
          - " #"
    """)
QUOTE_CELL = kern_glyph_cell("quotedblleft")
PERIOD = kern_glyph_cell("period")
DOT = kern_glyph_cell("periodcentered")
LOWERED = kern_glyph_cell("periodcentered.lowered")
TEA_FULL_LOCKED = cell("qsTea", "full", None, None, "locked")
ZWNJ_CELLS = {"zwnj_before": [IT], "zwnj_after": [TEA_FULL_LOCKED]}


@pytest.fixture(autouse=True, scope="module")
def _kern_parity():
    """Hold every kern resolution this module makes, the ones inside its module fixtures included, to the crate's (`kern_parity.checking`)."""
    with kern_parity.checking():
        yield


def write_sources(
    tmp_path: Path,
    kerns: dict[str, list[dict]] | None = None,
    punctuation: str = PUNCTUATION,
    marks: tuple[str, ...] = MARKS,
) -> tuple[Path, Path, Path]:
    """Write the test alphabet's rune files with `kerns`, a registry that lists `marks` as kern glyphs, and the glyph file, and return the runes directory, the registry and the glyph file."""
    runes_dir = tmp_path / "runes"
    runes_dir.mkdir(parents=True, exist_ok=True)
    for name, document in _alphabet().items():
        records = (kerns or {}).get(name)
        body = {**document, "kern": records} if records else document
        (runes_dir / f"{name}.yaml").write_text(yaml.safe_dump(body, sort_keys=False))
    registry = tmp_path / "script.yaml"
    registry.write_text(MARKED_REGISTRY.replace("MARKS", ", ".join(marks)))
    glyphs_path = tmp_path / "glyph_data" / "punctuation.yaml"
    glyphs_path.parent.mkdir(parents=True, exist_ok=True)
    glyphs_path.write_text(punctuation)
    return runes_dir, registry, glyphs_path


def load(tmp_path: Path, kerns=None, punctuation: str = PUNCTUATION, marks=MARKS) -> ResolvedSpec:
    runes_dir, registry, glyphs_path = write_sources(tmp_path, kerns, punctuation, marks)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", spec_load.SpecWarning)
        return spec_load.load_spec(runes_dir, registry, spec_load.DEFAULT_SCHEMA_DIR, glyphs_path)


def load_error(tmp_path: Path, kerns=None, punctuation: str = PUNCTUATION, marks=MARKS) -> str:
    with pytest.raises(spec_load.SpecError) as caught:
        load(tmp_path, kerns, punctuation, marks)
    return str(caught.value)


def with_kern(key: str, records: str) -> str:
    """Return the glyph file with `records`, a `kern:` list's lines, as the last key of the entry `key`."""
    located = kern_writer.locate_glyph(PUNCTUATION, key, "punctuation.yaml")
    return located.with_block("kern:\n" + records, "punctuation.yaml")


def with_groups(groups: str, punctuation: str = PUNCTUATION) -> str:
    """Return the glyph file `punctuation` with `groups`, the body of a `kern_groups:` mapping, as its first key."""
    return "kern_groups:\n" + textwrap.indent(textwrap.dedent(groups), "  ") + punctuation


def built_tables(spec: ResolvedSpec, rows, beside: dict[str, list[CellId]], config: str = "default"):
    """One configuration's join table beside a decision table whose head lists `beside`, a map from a head key (`table.BESIDE_KEYS`) to the cells settled there. A key it leaves out lists no cell, but for the ZWNJ's two, which list `ZWNJ_CELLS`: the registry has the ZWNJ token, so the stage refuses a head with no cell beside one."""
    joins = tables(spec, {config: rows})
    listed: dict[str, frozenset[str]] = {
        key: frozenset(cell_label(spec, one) for one in beside.get(key, ZWNJ_CELLS.get(key, ())))
        for key in table_module.BESIDE_KEYS
    }
    decision = dataclasses.replace(DecisionTable(config=config), **listed)
    return {config: (decision, joins[config])}


BREAK_ROWS = [(IT, TEA_FULL, "break")]
CELLS = {IT, NO_LOOP, NO_FLIPPED, TEA_FULL, TEA_HALF, TEA_FULL_LOCKED, LIGATURE_FULL}
EDGES = {"edge_before": [IT, NO_LOOP], "edge_after": [TEA_FULL, IT]}


def resolve(spec: ResolvedSpec, beside=EDGES, rows=BREAK_ROWS, ss10=None) -> kern.KernResolution:
    return kern.resolve(spec, built_tables(spec, rows, beside), realized(spec, CELLS), ss10)


def members(resolution: kern.KernResolution) -> set[tuple[CellId, CellId]]:
    return {member for pair in resolution.pairs for member in pair.members}


class TestTheLoader:
    def test_a_listed_mark_loads_with_its_drawing_and_the_advance_the_font_gives_it(self, tmp_path):
        spec = load(tmp_path)
        assert tuple(spec.kern_glyphs) == MARKS == spec.registry.kern_glyphs
        period = spec.kern_glyphs["period"]
        assert (period.record.name, period.record.bitmap, period.record.y_offset) == ("period", ("#", "#"), 0)
        assert period.record.advance_width == 3, "one pixel of ink and a blank pixel on each side"
        assert spec.kern_glyphs["quotedblleft"].record.advance_width == 5
        assert spec.kern_glyphs["periodcentered.lowered"].record.y_offset == 2
        assert kern.advance(period.record) == 3

    def test_a_mark_named_as_a_quikscript_glyph_takes_the_senior_tightening(self, tmp_path):
        spec = load(tmp_path)
        assert spec.kern_glyphs["qsAngleParenLeft"].record.advance_width == 2 + 2 - 1

    def test_a_mark_s_kern_list_loads_as_its_records(self, tmp_path):
        spec = load(
            tmp_path,
            punctuation=with_kern(
                "quotedblleft", "- {right: {family: qsTea, stance: full}, by: -1, why: A note}\n"
            ),
        )
        (record,) = spec.kern_glyphs["quotedblleft"].kern.records
        assert (record.rune, record.by, record.why) == ("quotedblleft", -1, "A note")
        assert (record.right.family, record.right.stance) == (("qsTea",), "full")
        assert record.provenance is not None
        assert record.provenance.file.endswith("punctuation.yaml")
        assert record.provenance.path == "glyphs.quotedblleft.prop.kern[0]"

    def test_a_mark_s_record_names_another_mark_with_glyph(self, tmp_path):
        spec = load(
            tmp_path, punctuation=with_kern("period", "- {right: {glyph: [quotedblleft, period]}, by: -1}\n")
        )
        (record,) = spec.kern_glyphs["period"].kern.records
        assert record.right.glyph == ("quotedblleft", "period") and record.right.family == ()

    def test_a_rune_s_record_names_a_mark_with_glyph(self, tmp_path):
        spec = load(tmp_path, {"qsNo": [{"right": {"glyph": ["period", "quotedblleft"]}, "by": -1}]})
        (record,) = spec.runes["qsNo"].kern.records
        assert record.right.glyph == ("period", "quotedblleft") and record.right.family == ()
        assert kern.describe(record) == "{right: {glyph: [period, quotedblleft]}, by: -1}"

    def test_a_registry_that_lists_no_mark_never_opens_the_glyph_file(self, tmp_path):
        runes_dir, registry, glyphs_path = write_sources(tmp_path, marks=())
        glyphs_path.unlink()
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", spec_load.SpecWarning)
            spec = spec_load.load_spec(runes_dir, registry, spec_load.DEFAULT_SCHEMA_DIR, glyphs_path)
        assert spec.kern_glyphs == {}

    def test_the_kernel_s_spec_dump_carries_no_kern_glyph(self, tmp_path):
        from engine.pipeline import kernel_io

        dump = kernel_io.spec_bytes(load(tmp_path)).decode()
        assert "kern_glyphs" not in dump and "quotedblleft" not in dump

    @pytest.mark.parametrize(
        "marks, message",
        [
            (("period", "period"), "lists 'period' twice"),
            (("qsTea",), "is a rune"),
            (("comma",), "is no glyph of"),
            (("space",), "needs a drawing"),
            (("periodcentered",), "the two are kern glyphs together"),
        ],
    )
    def test_a_list_the_stage_cannot_use_is_refused(self, tmp_path, marks, message):
        assert message in load_error(tmp_path, marks=marks)

    @pytest.mark.parametrize(
        "punctuation, message",
        [
            (
                PUNCTUATION.replace(
                    "  period.prop:  # . U+002E\n", "  period.prop:  # . U+002E\n    advance_width: 4\n"
                ),
                "carries advance_width",
            ),
            (
                PUNCTUATION.replace(
                    '      - "  #  "\n',
                    '      - "  #  "\n    kern:\n    - {right: {family: qsTea}, by: -1}\n',
                ),
                "its `kern:` list goes there",
            ),
            (
                PUNCTUATION.replace(
                    "    bitmap: []\n", "    bitmap: []\n    kern:\n    - {right: {family: qsTea}, by: -1}\n"
                ),
                "does not list it",
            ),
            (
                with_kern("period", "- {right: {glyph: comma}, by: -1}\n"),
                "is not one of the registry's kern_glyphs",
            ),
            (
                with_kern("period", "- {right: {glyph: quotedblleft, family: qsTea}, by: -1}\n"),
                "`glyph` stands alone",
            ),
            (
                with_kern("period", "- {stance: full, right: {family: qsTea}, by: -1}\n"),
                "unknown key 'stance'",
            ),
            (with_kern("period", "- {right: {family: qsNope}, by: -1}\n"), "has no rune file"),
            (
                with_kern("period", "- {right: {family: qsTea, stance: loop}, by: -1}\n"),
                "has a stance 'loop'",
            ),
        ],
    )
    def test_a_glyph_file_the_stage_cannot_use_is_refused(self, tmp_path, punctuation, message):
        assert message in load_error(tmp_path, punctuation=punctuation)

    @pytest.mark.parametrize(
        "right, message",
        [
            ({"glyph": "comma"}, "is not one of the registry's kern_glyphs"),
            ({"glyph": "period", "family": "qsTea"}, "`glyph` stands alone"),
            ({"glyph": "period", "stance": "full"}, "`glyph` stands alone"),
        ],
    )
    def test_a_rune_s_glyph_follower_names_listed_marks_and_stands_alone(self, tmp_path, right, message):
        assert message in load_error(tmp_path, {"qsNo": [{"right": right, "by": -1}]})

    def test_the_checked_in_registry_s_marks_all_load(self):
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", spec_load.SpecWarning)
            spec = spec_load.load_default_spec()
        assert tuple(spec.kern_glyphs) == spec.registry.kern_glyphs
        assert all(glyph.record.advance_width for glyph in spec.kern_glyphs.values())


class TestTheBreaks:
    def test_a_mark_follows_every_cell_before_the_edge_and_leads_every_cell_after_it(self, tmp_path):
        spec = load(tmp_path, marks=("period",))
        found = members(resolve(spec))
        assert {(IT, PERIOD), (NO_LOOP, PERIOD), (PERIOD, TEA_FULL), (PERIOD, IT)} <= found
        assert (NO_FLIPPED, PERIOD) not in found and (PERIOD, TEA_HALF) not in found

    def test_every_mark_meets_every_mark_but_the_lowered_dot_leads_none(self, tmp_path):
        spec = load(tmp_path)
        resolution = resolve(spec)
        found = members(resolution)
        marks = [kern_glyph_cell(name) for name in MARKS]
        for lead in marks:
            for follow in marks:
                assert ((lead, follow) in found) == (lead != LOWERED), (lead.rune, follow.rune)
        (pair,) = [
            one
            for one in resolution.pairs
            if (one.leading.name, one.following.name) == ("period", "quotedblleft")
        ]
        assert pair.members == ((PERIOD, QUOTE_CELL),)
        assert pair.configs == (
            "default",
            *kern.overlay_configs(spec),
        ), "in every configuration, the overlay's too"

    def test_a_zwnj_between_a_mark_and_a_letter_changes_neither_glyph(self, tmp_path):
        spec = load(tmp_path, marks=("period",))
        found = members(
            resolve(spec, {**EDGES, "zwnj_before": [NO_FLIPPED], "zwnj_after": [TEA_FULL_LOCKED]})
        )
        assert {(NO_FLIPPED, PERIOD), (PERIOD, TEA_FULL_LOCKED)} <= found

    def test_the_namer_dot_stands_beside_the_cells_settled_beside_it_not_the_edge_s(self, tmp_path):
        spec = load(tmp_path)
        beside = {**EDGES, "namer_dot_before": [NO_FLIPPED], "namer_dot_after": [IT, TEA_FULL]}
        found = members(resolve(spec, beside))
        assert {(NO_FLIPPED, DOT), (NO_FLIPPED, LOWERED), (DOT, IT), (DOT, TEA_FULL)} <= found
        assert (NO_LOOP, DOT) not in found and (NO_LOOP, LOWERED) not in found

    def test_the_lowered_dot_leads_only_the_runes_the_font_lowers_it_before(self, tmp_path):
        spec = load(tmp_path)
        assert "qsIt" in spec.registry.predicate_classes["shorts"]
        assert "qsDay_qsUtter" not in spec.registry.predicate_classes["shorts"]
        beside = {**EDGES, "namer_dot_after": [IT, LIGATURE_FULL], "zwnj_after": [TEA_FULL_LOCKED]}
        found = members(resolve(spec, beside))
        assert (LOWERED, IT) in found and (DOT, LIGATURE_FULL) in found
        assert (LOWERED, LIGATURE_FULL) not in found, "the font lowers the dot before no ligature"
        assert (LOWERED, TEA_FULL_LOCKED) not in found, "the dot keeps its height before a ZWNJ"
        assert (DOT, TEA_FULL_LOCKED) in found

    def test_under_the_overlay_every_letter_s_copy_meets_every_mark(self, tmp_path):
        from engine.pipeline.model import ss10_copy_name

        spec = load(tmp_path)
        copies = {
            name: ss10_copy_name(name) for name, rune in spec.runes.items() if rune.codepoint is not None
        }
        resolution = resolve(spec, ss10=copies)
        found = members(resolution)
        for source in resolution.ss10_sources.values():
            assert (source, PERIOD) in found and (PERIOD, source) in found
            assert ((LOWERED, source) in found) == (source.rune in spec.registry.predicate_classes["shorts"])

    def test_the_breaks_are_told_apart_by_how_they_are_reached(self, tmp_path):
        """The collected breaks keep each reach's apart (`kern.Breaks.reached`): a mark's breaks beside a letter in a text, across a ZWNJ, and under the overlay, as a letter's are, and every break is reached one of the three ways."""
        spec = load(tmp_path, marks=("period",))
        built = built_tables(spec, BREAK_ROWS, {**EDGES, "zwnj_before": [NO_FLIPPED]})
        collected = kern.collect_breaks(spec, built, realized(spec, CELLS))
        word = collected.reached[kern.REACH_WORD]
        zwnj = collected.reached[kern.REACH_ZWNJ]
        beside = {pair for pair in word if PERIOD in pair}
        across = {pair for pair in zwnj if PERIOD in pair}
        assert (IT, PERIOD) in beside and (NO_FLIPPED, PERIOD) not in beside
        assert across == {(NO_FLIPPED, PERIOD), (PERIOD, TEA_FULL_LOCKED), (PERIOD, PERIOD)}
        assert (PERIOD, PERIOD) in beside, "two marks meet side by side and across a ZWNJ alike"
        assert (IT, TEA_FULL) in word and (NO_FLIPPED, TEA_FULL_LOCKED) in zwnj
        overlay = collected.reached[kern.REACH_OVERLAY]
        assert set(overlay) == {
            (PERIOD, PERIOD)
        }, "no letter has an ss10 copy here, and the marks meet under the overlay"
        assert set(collected.merged) == set(word) | set(zwnj) | set(overlay)

    def test_tables_whose_heads_list_no_edge_cells_are_refused(self, tmp_path):
        spec = load(tmp_path, marks=("period",))
        joins = tables(spec, {"default": BREAK_ROWS})["default"]
        old = {
            "default": (
                DecisionTable(
                    config="default",
                    zwnj_before=frozenset({cell_label(spec, IT)}),
                    zwnj_after=frozenset({cell_label(spec, TEA_FULL_LOCKED)}),
                ),
                joins,
            )
        }
        with pytest.raises(kern.KernInternalError, match="has no edge_before"):
            kern.resolve(spec, old, realized(spec, CELLS))

    def test_a_cell_listed_before_the_edge_with_a_live_exit_is_refused(self, tmp_path):
        spec = load(tmp_path, marks=("period",))
        exiting = cell("qsIt", "sole", None, "baseline")
        built = built_tables(spec, BREAK_ROWS, {"edge_before": [exiting]})
        with pytest.raises(kern.KernInternalError, match="live exit"):
            kern.resolve(spec, built, realized(spec, {*CELLS, exiting}))

    def test_a_spec_with_no_mark_reads_no_edge_cells(self, tmp_path):
        spec = load(tmp_path, marks=())
        joins = tables(spec, {"default": BREAK_ROWS})["default"]
        old = {
            "default": (
                DecisionTable(
                    config="default",
                    zwnj_before=frozenset({cell_label(spec, IT)}),
                    zwnj_after=frozenset({cell_label(spec, TEA_FULL_LOCKED)}),
                ),
                joins,
            )
        }
        assert members(kern.resolve(spec, old, realized(spec, CELLS))) == {
            (IT, TEA_FULL),
            (IT, TEA_FULL_LOCKED),
        }


class TestTheRecords:
    def test_a_rune_s_record_decides_its_letter_before_the_mark(self, tmp_path):
        spec = load(tmp_path, {"qsNo": [{"right": {"glyph": "period"}, "by": -1}]}, marks=("period",))
        found = values(resolve(spec))
        assert found[("qsNo", "period")] == -1 and found[("qsIt", "period")] == 0

    def test_a_mark_s_record_decides_the_mark_before_its_letter(self, tmp_path):
        spec = load(
            tmp_path,
            punctuation=with_kern("period", "- {right: {family: qsTea}, by: -2}\n"),
            marks=("period",),
        )
        resolution = resolve(spec)
        found = values(resolution)
        assert found[("period", "qsTea")] == -2 and found[("period", "qsIt")] == 0
        (pair,) = [
            pair
            for pair in resolution.pairs
            if (pair.leading.name, pair.following.name) == ("period", "qsTea")
        ]
        assert str(pair.deciders[0]).endswith("punctuation.yaml:glyphs.period.prop.kern[0]")

    def test_a_mark_s_record_decides_the_mark_before_another_mark(self, tmp_path):
        spec = load(
            tmp_path,
            punctuation=with_kern(
                "period", "- {right: {family: qsTea}, by: -2}\n- {right: {glyph: quotedblleft}, by: -1}\n"
            ),
            marks=("period", "quotedblleft"),
        )
        found = values(resolve(spec))
        assert found[("period", "quotedblleft")] == -1 and found[("period", "qsTea")] == -2
        assert found[("period", "period")] == 0 and found[("quotedblleft", "period")] == 0

    def test_a_group_s_record_for_a_mark_decides_it_after_every_member(self, tmp_path):
        spec = load(
            tmp_path,
            punctuation=with_groups(
                BOTH.replace("{family: qsTea}, by: -2", "{glyph: period}, by: -1"),
                with_kern("quotedblleft", "- {right: {glyph: period}, by: 0}\n"),
            ),
            marks=("period", "quotedblleft"),
        )
        found = values(resolve(spec))
        assert found[("period", "period")] == -1, "the group's record"
        assert found[("quotedblleft", "period")] == 0, "the mark's own record outranks its group's"
        assert found[("period", "quotedblleft")] == 0

    def test_a_record_without_glyph_matches_no_mark_however_broad(self, tmp_path):
        spec = load(
            tmp_path,
            {"qsNo": [{"right": {"class": "can-enter-at-baseline"}, "by": -1}]},
            marks=("period",),
        )
        resolution = kern.resolve(
            spec, built_tables(spec, [(NO_LOOP, IT, "break")], EDGES), realized(spec, CELLS)
        )
        assert values(resolution)[("qsNo", "qsIt")] == -1
        assert values(resolution)[("qsNo", "period")] == 0

    def test_a_mark_s_record_reads_the_follower_s_settled_stance(self, tmp_path):
        spec = load(
            tmp_path,
            punctuation=with_kern(
                "period",
                "- {right: {family: qsTea}, by: -1}\n- {right: {family: qsTea, stance: half}, by: 0}\n",
            ),
            marks=("period",),
        )
        found = values(resolve(spec, {"edge_after": [TEA_FULL, TEA_HALF]}))
        assert found[("period", "qsTea[full]")] == -1 and found[("period", "qsTea[half]")] == 0

    def test_a_ligature_takes_its_last_component_s_record_for_a_mark(self, tmp_path):
        spec = load(tmp_path, {"qsUtter": [{"right": {"glyph": "period"}, "by": -1}]}, marks=("period",))
        utter = cell("qsUtter", "sole")
        built = built_tables(spec, BREAK_ROWS, {"edge_before": [utter, LIGATURE_FULL]})
        resolution = kern.resolve(spec, built, realized(spec, {*CELLS, utter, LIGATURE_FULL}))
        found = values(resolution)
        assert found[("qsUtter", "period")] == -1 and found[("qsDay_qsUtter", "period")] == -1

    def test_a_record_for_a_mark_no_cell_meets_is_unmatched(self, tmp_path):
        spec = load(tmp_path, {"qsTea": [{"right": {"glyph": "period"}, "by": -1}]}, marks=("period",))
        with pytest.raises(kern.KernError, match="E-KERN-UNMATCHED.*glyph: period"):
            resolve(spec)

    def test_a_mark_s_record_for_a_letter_that_never_follows_it_is_unmatched(self, tmp_path):
        spec = load(
            tmp_path,
            punctuation=with_kern("period", "- {right: {family: qsNo}, by: -1}\n"),
            marks=("period",),
        )
        with pytest.raises(kern.KernError, match="E-KERN-UNMATCHED.*glyphs.period.prop.kern"):
            resolve(spec)

    def test_the_coverage_table_lists_the_marks_after_the_runes(self, tmp_path):
        spec = load(
            tmp_path, {"qsNo": [{"right": {"glyph": "period"}, "by": -1}]}, marks=("period", "quotedblleft")
        )
        leading = [line.split("\t")[0] for line in kern.kern_tsv(resolve(spec)).splitlines()[2:]]
        assert leading.index("period") > max(
            index for index, rune in enumerate(leading) if rune.startswith("qs")
        )
        assert leading.index("period") < leading.index("quotedblleft")


BOTH = textwrap.dedent("""\
    both:
      glyphs: [period, quotedblleft]
      kern:
      - {right: {family: qsTea}, by: -2}
    """)


class TestTheGroups:
    def test_a_group_loads_with_its_marks_in_the_registry_s_order_and_its_records(self, tmp_path):
        spec = load(
            tmp_path,
            punctuation=with_groups("""\
                pair:
                  glyphs: [quotedblleft, period]
                  kern:
                  - {right: {family: qsTea}, by: -2, why: A note}
                rest:
                  except: [qsAngleParenLeft]
                  kern:
                  - {right: {family: qsIt}, by: -1}
                """),
        )
        assert list(spec.kern_groups) == ["pair", "rest"]
        assert spec.kern_groups["pair"].glyphs == ("period", "quotedblleft")
        assert spec.kern_groups["rest"].glyphs == MARKS[:-1]
        (record,) = spec.kern_groups["pair"].kern.records
        assert (record.right.family, record.by, record.why) == (("qsTea",), -2, "A note")
        assert record.provenance is not None and record.provenance.path == "kern_groups.pair.kern[0]"

    def test_a_file_without_the_key_has_no_group(self, tmp_path):
        assert load(tmp_path).kern_groups == {}

    def test_every_mark_of_a_group_takes_its_records(self, tmp_path):
        spec = load(tmp_path, punctuation=with_groups(BOTH), marks=("period", "quotedblleft"))
        resolution = resolve(spec)
        found = values(resolution)
        assert found[("period", "qsTea")] == -2 and found[("quotedblleft", "qsTea")] == -2
        assert found[("period", "qsIt")] == 0
        deciders = {
            str(decider)
            for pair in resolution.pairs
            if pair.following.name == "qsTea" and pair.leading.rune in ("period", "quotedblleft")
            for decider in pair.deciders
        }
        (decider,) = deciders
        assert decider.endswith("punctuation.yaml:kern_groups.both.kern[0]")

    def test_a_mark_s_own_record_outranks_its_group_s_however_narrow(self, tmp_path):
        punctuation = with_groups(
            """\
            both:
              glyphs: [period, quotedblleft]
              kern:
              - {right: {family: qsTea, stance: half}, by: -2}
            """,
            with_kern("period", "- {right: {family: qsTea}, by: -1}\n"),
        )
        spec = load(tmp_path, punctuation=punctuation, marks=("period", "quotedblleft"))
        found = values(resolve(spec, {"edge_after": [TEA_FULL, TEA_HALF]}))
        assert found[("period", "qsTea[full]")] == -1 and found[("period", "qsTea[half]")] == -1
        assert found[("quotedblleft", "qsTea[full]")] == 0 and found[("quotedblleft", "qsTea[half]")] == -2

    def test_a_narrower_group_s_record_outranks_a_broader_group_s(self, tmp_path):
        spec = load(
            tmp_path,
            punctuation=with_groups("""\
                every:
                  glyphs: [period, quotedblleft]
                  kern:
                  - {right: {family: [qsTea, qsIt]}, by: -1}
                one:
                  glyphs: [period]
                  kern:
                  - {right: {family: qsTea}, by: -3}
                """),
            marks=("period", "quotedblleft"),
        )
        found = values(resolve(spec))
        assert found[("period", "qsTea")] == -3 and found[("period", "qsIt")] == -1
        assert found[("quotedblleft", "qsTea")] == -1 and found[("quotedblleft", "qsIt")] == -1

    def test_a_group_s_record_no_member_meets_is_unmatched(self, tmp_path):
        spec = load(
            tmp_path,
            punctuation=with_groups(BOTH.replace("qsTea", "qsNo")),
            marks=("period", "quotedblleft"),
        )
        with pytest.raises(kern.KernError, match="E-KERN-UNMATCHED.*kern_groups.both.kern"):
            resolve(spec)

    @pytest.mark.parametrize(
        "groups, message",
        [
            (BOTH.replace("quotedblleft", "comma"), "which the registry's kern_glyphs does not list"),
            (BOTH.replace("both:", "period:"), "is a glyph of this file"),
            (
                BOTH.replace("{family: qsTea}", "{glyph: comma}"),
                "is not one of the registry's kern_glyphs",
            ),
            (BOTH.replace("  glyphs: [period, quotedblleft]\n", ""), "kern_groups.both"),
            (BOTH.replace("  kern:", "  except: [period]\n  kern:"), "kern_groups.both"),
            (BOTH.replace("both:", "Both:"), "kern_groups"),
            (
                BOTH + "other:\n  glyphs: [quotedblleft, periodcentered]\n  kern: []\n",
                "two groups that share a mark nest",
            ),
            (
                BOTH + "same:\n  glyphs: [quotedblleft, period]\n  kern: []\n",
                "two groups that share a mark nest",
            ),
        ],
    )
    def test_a_group_the_stage_cannot_use_is_refused(self, tmp_path, groups, message):
        assert message in load_error(tmp_path, punctuation=with_groups(groups))

    def test_the_font_assembly_reads_a_glyph_file_with_groups(self, tmp_path):
        from engine.pipeline import font_assembly

        path = tmp_path / "punctuation.yaml"
        path.write_text(with_groups(BOTH))
        assert "period.prop" in font_assembly.load_glyph_data(path)["glyphs"]

    def test_a_group_moves_the_kern_line_and_no_data_line(self, tmp_path):
        root = tmp_path / "repo"
        (root / "glyph_data" / "runes").mkdir(parents=True)
        path = root / "glyph_data" / "punctuation.yaml"
        path.write_text(PUNCTUATION)
        data = fingerprint.data_path_lines(root, [path])
        bare = fingerprint.kern_lines(root)
        path.write_text(with_groups(BOTH))
        assert fingerprint.data_path_lines(root, [path]) == data
        grouped = fingerprint.kern_lines(root)
        assert grouped != bare
        path.write_text(with_groups(BOTH.replace("by: -2}", "by: -2, why: A note}")))
        noted = fingerprint.kern_lines(root)
        path.write_text(with_groups(BOTH.replace("by: -2}", "by: -2, why: Another note}")))
        assert fingerprint.kern_lines(root) == noted, "a reworded note moves no key"
        path.write_text(with_groups(BOTH.replace("[period, quotedblleft]", "[period]")))
        assert fingerprint.kern_lines(root) != grouped, "a group's marks are kern data"
        assert fingerprint.data_path_lines(root, [path]) == data

    def test_the_checked_in_groups_load_and_nest(self):
        spec = spec_load.load_default_spec()
        assert spec.kern_groups, "glyph_data/punctuation.yaml holds the kern groups"
        for group in spec.kern_groups.values():
            assert set(group.glyphs) <= set(spec.kern_glyphs)


class TestThePlanAndTheGates:
    def _kerned(self, tmp_path):
        spec = load(
            tmp_path,
            {"qsNo": [{"right": {"glyph": "period"}, "by": -1}]},
            punctuation=with_kern("quotedblleft", "- {right: {family: qsTea}, by: -1}\n"),
            marks=("period", "quotedblleft"),
        )
        return spec, resolve(spec), realized(spec, CELLS)

    def test_a_mark_sits_in_the_lookup_s_classes_under_its_glyph_name(self, tmp_path):
        spec, resolution, cells = self._kerned(tmp_path)
        relation = emit_gpos.kern_plan(resolution, cells).relation()
        assert relation[(cell_label(spec, NO_LOOP), "period")] == -1 * emit_gpos.PIXEL
        assert relation[("quotedblleft", cell_label(spec, TEA_FULL))] == -1 * emit_gpos.PIXEL
        assert ("period", cell_label(spec, TEA_FULL)) not in relation

    def test_the_classes_document_gives_each_mark_its_sides(self, tmp_path):
        spec, resolution, cells = self._kerned(tmp_path)
        document = kern.classes_document(resolution, cells)
        assert document["leading"]["quotedblleft"] == "quotedblleft"
        assert document["following"]["period"] == "period"
        assert ["qsNo", "period", -1] in document["values"]

    def test_a_kerned_mark_is_placed_at_its_own_advance_with_no_tightening(self, tmp_path):
        spec, resolution, cells = self._kerned(tmp_path)
        records = {**resolution.realized, **cells}
        # The quotation mark is three pixels wide, so its ink ends at x=3 and its advance is 5: at -1 the Tall ·Tea's bar stands at x=5 less the kern, clear of it, and at -2 it stands in the mark's last column.
        clear = defects.check_kerned_breaks(frozenset(), records, {(QUOTE_CELL, TEA_FULL): -1})
        assert clear.errors == []
        touching = defects.check_kerned_breaks(frozenset(), records, {(QUOTE_CELL, TEA_FULL): -3})
        assert [defect.signature for defect in touching.errors] == [
            "contact:quotedblleft:qsTea.full:overlap:kern-3"
        ]


class TestTheKeys:
    def _repo(self, tmp_path: Path) -> Path:
        root = tmp_path / "repo"
        (root / "glyph_data" / "runes").mkdir(parents=True)
        (root / "glyph_data" / "punctuation.yaml").write_text(PUNCTUATION)
        return root

    def test_a_mark_s_kern_list_moves_its_kern_line_and_no_data_line(self, tmp_path):
        root = self._repo(tmp_path)
        path = root / "glyph_data" / "punctuation.yaml"
        data = fingerprint.data_path_lines(root, [path])
        (kern_line,) = fingerprint.kern_lines(root)
        assert kern_line.startswith("glyph_data/punctuation.yaml#kern\t")
        path.write_text(with_kern("period", "- {right: {family: qsTea}, by: -1}\n"))
        assert fingerprint.data_path_lines(root, [path]) == data
        (kerned,) = fingerprint.kern_lines(root)
        assert kerned != kern_line
        path.write_text(with_kern("period", "- {right: {family: qsTea}, by: -1, why: A note}\n"))
        (noted,) = fingerprint.kern_lines(root)
        path.write_text(with_kern("period", "- {right: {family: qsTea}, by: -1, why: Another note}\n"))
        assert fingerprint.kern_lines(root) == [noted], "a reworded note moves no key"
        path.write_text(with_kern("period", "- {right: {family: qsTea}, by: -2, why: Another note}\n"))
        assert fingerprint.kern_lines(root) != [noted]

    def test_a_mark_s_drawing_moves_the_data_line_and_not_the_kern_line(self, tmp_path):
        root = self._repo(tmp_path)
        path = root / "glyph_data" / "punctuation.yaml"
        data = fingerprint.data_path_lines(root, [path])
        kern_lines = fingerprint.kern_lines(root)
        path.write_text(PUNCTUATION.replace('      - " ##"\n', '      - "## "\n'))
        assert fingerprint.data_path_lines(root, [path]) != data
        assert fingerprint.kern_lines(root) == kern_lines

    def test_a_kern_edit_in_the_glyph_file_is_a_kern_only_rebuild(self, tmp_path):
        from engine.tools import artifact_cycle

        assert artifact_cycle.font_only_label("glyph_data/punctuation.yaml#kern")
        assert not artifact_cycle.font_only_label("glyph_data/punctuation.yaml")


class TestTheWriter:
    FILE = "glyph_data/punctuation.yaml"

    def test_an_entry_with_no_list_takes_one_after_its_last_line_and_gives_it_back(self):
        located = kern_writer.locate_glyph(PUNCTUATION, "quotedblleft", self.FILE)
        assert located.block == "" and located.with_block("", self.FILE) == PUNCTUATION
        block = "kern:\n- {right: {family: qsTea}, by: -1}\n"
        written = located.with_block(block, self.FILE)
        assert (
            '      - " ##"\n    kern:\n    - {right: {family: qsTea}, by: -1}\n\n  qsAngleParenLeft:'
            in written
        )
        again = kern_writer.locate_glyph(written, "quotedblleft", self.FILE)
        assert again.block == block
        assert again.with_block("", self.FILE) == PUNCTUATION
        assert yaml.safe_load(written)["glyphs"]["quotedblleft.prop"]["kern"] == [
            {"right": {"family": "qsTea"}, "by": -1}
        ]

    def test_the_proportional_entry_is_the_one_found(self):
        located = kern_writer.locate_glyph(PUNCTUATION, "period", self.FILE)
        assert located.prefix.endswith('  period.prop:  # . U+002E\n    bitmap:\n      - "#"\n      - "#"\n')

    def test_the_last_entry_of_the_file_takes_a_list_too(self):
        located = kern_writer.locate_glyph(PUNCTUATION, "qsAngleParenLeft", self.FILE)
        written = located.with_block("kern:\n- {right: {family: qsTea}, by: 1}\n", self.FILE)
        assert written.endswith('      - " #"\n    kern:\n    - {right: {family: qsTea}, by: 1}\n')
        assert (
            kern_writer.locate_glyph(written, "qsAngleParenLeft", self.FILE).with_block("", self.FILE)
            == PUNCTUATION
        )

    def test_a_list_reads_and_writes_in_the_form_of_a_rune_s_block(self):
        text = with_kern("period", "- {right: {family: qsTea}, by: -1}\n- {right: {family: qsIt}, by: 1}\n")
        located = kern_writer.locate_glyph(text, "period", self.FILE)
        records = kern_writer.parse_block(located.block, self.FILE)
        assert [kern_writer.plain(record)["by"] for record in records] == [-1, 1]
        assert located.with_block(kern_writer.render_block(records), self.FILE) == text

    @pytest.mark.parametrize(
        "text, message",
        [
            (PUNCTUATION, "has no entry for comma"),
            (
                with_kern("period", "- {right: {family: qsTea}, by: -1}\n").replace(
                    "by: -1}\n", "by: -1}\n    y_offset: 0\n"
                ),
                "must be the entry's last key",
            ),
            (
                PUNCTUATION.replace(
                    '      - "#"\n      - "#"\n\n  periodcentered.prop',
                    '      - "#"\n      - "#"\n    kern: [{right: {family: qsTea}, by: -1}]\n\n  periodcentered.prop',
                ),
                "is not a block list",
            ),
        ],
    )
    def test_an_entry_the_writer_cannot_write_back_is_refused(self, text, message):
        name = "comma" if "comma" in message else "period"
        with pytest.raises(kern_writer.BlockRefused, match=message):
            kern_writer.locate_glyph(text, name, self.FILE)

    def test_a_scope_names_a_mark_as_a_follower_once_bound_and_as_a_side(self):
        scope = kern_writer.letters_scope("qsNo", "period").bound(["period"])
        assert scope.right == (("glyph", "period"),) and scope.follow_rune == "period"
        assert scope.label == "qsNo | period"
        assert kern_writer.plain(scope.record(-1, None)) == {"right": {"glyph": "period"}, "by": -1}
        assert kern_writer.letters_scope("qsNo", "qsTea").bound(["period"]).right == (("family", "qsTea"),)
        lowered = kern_writer.facing_scope("qsNo[flipped]", "periodcentered.lowered").bound(
            ["periodcentered.lowered"]
        )
        assert lowered.own == (("stance", "flipped"),) and lowered.follow_rune == "periodcentered.lowered"
        assert kern_writer.record_sides("qsNo", {"right": {"glyph": "period"}, "by": -1}) == [
            "qsNo",
            "period",
        ]
        assert kern_writer.record_sides("qsNo", {"right": {"glyph": ["period"]}, "by": -1}) is None
        assert kern_writer.record_sides(
            "period", {"right": {"family": "qsTea", "stance": "full"}, "by": 1}
        ) == ["period", "qsTea[full]"]

    def test_a_block_s_records_for_marks_sort_after_its_records_for_runes(self, tmp_path):
        spec = load(tmp_path)
        records = kern_writer.parse_block(
            "kern:\n- {right: {glyph: period}, by: -1}\n- {right: {family: qsTea}, by: -1}\n", "qsNo.yaml"
        )
        ordered = kern_writer.canonical(records, lambda rune: kern.rune_order_key(spec, rune))
        assert [list(kern_writer.plain(record)["right"]) for record in ordered] == [["family"], ["glyph"]]


class MarkedTree:
    """A repository tree under `tmp_path` holding the test alphabet, the marked registry and the glyph file, and the routes over it, handed tables whose head lists `EDGES`."""

    def __init__(self, tmp_path: Path, kerns=None, punctuation: str = PUNCTUATION) -> None:
        self.root = tmp_path
        runes_dir, registry, self.glyphs_path = write_sources(
            tmp_path, kerns, punctuation, ("period", "quotedblleft")
        )
        self.build_out = tmp_path / "engine" / "out" / "build"
        self.build_out.mkdir(parents=True)
        self.routes = kern_routes.KernRoutes(
            tmp_path, self.build_out, tables_inputs=lambda: "the-stamp", runes_dir=runes_dir
        )
        self.routes.registry = registry
        self.routes.schema_dir = spec_load.DEFAULT_SCHEMA_DIR
        spec = load(tmp_path / "scratch", kerns, punctuation, ("period", "quotedblleft"))
        built = built_tables(spec, BREAK_ROWS, EDGES)
        self.routes.tables = lambda: (built, "the-stamp", None)  # pyright: ignore[reportAttributeAccessIssue]

    def base(self, owner: str) -> str:
        if owner in ("period", "quotedblleft"):
            block = kern_writer.locate_glyph(self.glyphs_path.read_text(), owner, "punctuation.yaml").block
        else:
            block = kern_writer.split_file((self.routes.runes_dir / f"{owner}.yaml").read_text())[1]
        return kern_writer.block_sha(block)

    def set(
        self, lead: str, follow: str, by: int | None, scope: str = "letters", **extra
    ) -> tuple[int, dict]:
        return self.routes.post_delta(
            {
                "sets": [
                    {
                        "scope": scope,
                        "lead": lead,
                        "follow": follow,
                        "by": by,
                        "base": self.base(lead.split("[")[0]),
                        **extra,
                    }
                ]
            }
        )


@pytest.fixture
def minted(monkeypatch):
    """Mint the test's cells as engine/test_kern.py realizes them, since the handed tables' heads list no reachable cells."""
    from engine.pipeline import run_build

    monkeypatch.setattr(run_build, "mint_cell_glyphs", lambda spec, _built: realized(spec, CELLS))


def live(reply: dict) -> dict[tuple[str, str], int]:
    return {(value["lead"], value["follow"]): value["by"] for value in reply["values"]["live"]["values"]}


@pytest.mark.usefixtures("minted")
class TestTheRoutes:
    def test_the_answer_lists_each_mark_s_list_beside_the_runes_blocks(self, tmp_path):
        tree = MarkedTree(
            tmp_path, punctuation=with_kern("quotedblleft", "- {right: {family: qsTea}, by: -1}\n")
        )
        payload = tree.routes.values_payload()
        assert kern_routes.check_values_payload(payload) == []
        block = payload["runes"]["quotedblleft"]
        assert block["file"] == "glyph_data/punctuation.yaml"
        assert block["text"] == "kern:\n- {right: {family: qsTea}, by: -1}\n" and block["refusal"] is None
        (record,) = block["records"]
        assert (
            record["sides"] == ["quotedblleft", "qsTea"]
            and record["line"] == "- {right: {family: qsTea}, by: -1}"
        )
        assert payload["runes"]["period"]["text"] == ""
        assert live({"values": payload})[("quotedblleft", "qsTea")] == -1

    def test_a_letter_before_a_mark_is_written_to_the_letter_s_rune_file(self, tmp_path):
        tree = MarkedTree(tmp_path)
        glyph_file = tree.glyphs_path.read_text()
        status, reply = tree.set("qsNo", "period", -1)
        assert (status, reply["status"]) == (200, "applied"), reply
        rune_file = (tree.routes.runes_dir / "qsNo.yaml").read_text()
        assert rune_file.endswith("kern:\n- {right: {glyph: period}, by: -1}\n")
        assert tree.glyphs_path.read_text() == glyph_file
        assert live(reply)[("qsNo", "period")] == -1
        assert reply["changes"][0]["scope"] == "qsNo | period"

    def test_a_mark_before_a_letter_is_written_to_the_mark_s_entry_and_undone_byte_for_byte(self, tmp_path):
        tree = MarkedTree(tmp_path)
        rune_file = (tree.routes.runes_dir / "qsTea.yaml").read_text()
        status, reply = tree.set("quotedblleft", "qsTea", -1, why="Tucked under the mark")
        assert (status, reply["status"]) == (200, "applied"), reply
        assert reply["file"].endswith("glyph_data/punctuation.yaml")
        written = tree.glyphs_path.read_text()
        assert written == with_kern(
            "quotedblleft", "- {right: {family: qsTea}, by: -1, why: Tucked under the mark}\n"
        )
        assert (tree.routes.runes_dir / "qsTea.yaml").read_text() == rune_file
        assert live(reply)[("quotedblleft", "qsTea")] == -1
        (event,) = [json.loads(line) for line in tree.routes.journal.path.read_text().splitlines()]
        assert (event["rune"], event["before"]) == ("quotedblleft", "")
        assert event["after"] == "kern:\n- {right: {family: qsTea}, by: -1, why: Tucked under the mark}\n"
        status, undone = tree.routes.post_undo({"undoes": reply["seq"]})
        assert (status, undone["status"]) == (200, "undone"), undone
        assert tree.glyphs_path.read_text() == PUNCTUATION

    def test_a_second_record_joins_the_mark_s_list_and_dropping_both_takes_the_key(self, tmp_path):
        tree = MarkedTree(tmp_path)
        assert tree.set("quotedblleft", "qsTea", -1)[0] == 200
        assert tree.set("quotedblleft", "qsIt", 1)[0] == 200
        assert tree.glyphs_path.read_text() == with_kern(
            "quotedblleft", "- {right: {family: qsTea}, by: -1}\n- {right: {family: qsIt}, by: 1}\n"
        )
        assert tree.set("quotedblleft", "qsTea", None)[0] == 200
        assert tree.set("quotedblleft", "qsIt", None)[0] == 200
        assert tree.glyphs_path.read_text() == PUNCTUATION

    def test_a_mark_s_edit_goes_to_its_own_entry_and_leaves_its_group_s_list(self, tmp_path):
        grouped = with_groups(BOTH)
        tree = MarkedTree(tmp_path, punctuation=grouped)
        assert live({"values": tree.routes.values_payload()})[("quotedblleft", "qsTea")] == -2
        status, reply = tree.set("quotedblleft", "qsTea", -1)
        assert (status, reply["status"]) == (200, "applied"), reply
        assert tree.glyphs_path.read_text() == with_groups(
            BOTH, with_kern("quotedblleft", "- {right: {family: qsTea}, by: -1}\n")
        )
        assert live(reply)[("quotedblleft", "qsTea")] == -1 and live(reply)[("period", "qsTea")] == -2
        status, reply = tree.set("quotedblleft", "qsTea", -2)
        assert status == 200, reply
        assert tree.glyphs_path.read_text() == grouped, "a record that restates the group's value is dropped"
        assert live(reply)[("quotedblleft", "qsTea")] == -2

    def test_a_stale_base_for_a_mark_s_list_is_a_conflict_that_carries_the_list(self, tmp_path):
        tree = MarkedTree(tmp_path)
        stale = tree.base("quotedblleft")
        assert tree.set("quotedblleft", "qsTea", -1)[0] == 200
        status, reply = tree.routes.post_delta(
            {"sets": [{"scope": "letters", "lead": "quotedblleft", "follow": "qsIt", "by": 1, "base": stale}]}
        )
        assert (status, reply["status"]) == (409, "conflict")
        assert reply["block"]["text"] == "kern:\n- {right: {family: qsTea}, by: -1}\n"

    def test_a_mark_before_a_mark_is_written_to_the_first_mark_s_entry(self, tmp_path):
        tree = MarkedTree(tmp_path)
        status, reply = tree.set("quotedblleft", "period", -1)
        assert (status, reply["status"]) == (200, "applied"), reply
        assert tree.glyphs_path.read_text() == with_kern(
            "quotedblleft", "- {right: {glyph: period}, by: -1}\n"
        )
        assert live(reply)[("quotedblleft", "period")] == -1
        assert reply["changes"][0]["scope"] == "quotedblleft | period"
        status, reply = tree.set("quotedblleft", "period", None)
        assert status == 200, reply
        assert tree.glyphs_path.read_text() == PUNCTUATION

    def test_a_name_the_spec_lacks_is_refused(self, tmp_path):
        tree = MarkedTree(tmp_path)
        status, reply = tree.set("qsNo", "comma", -1)
        assert status == 422 and "no kern glyph of the registry" in reply["message"]
        assert tree.glyphs_path.read_text() == PUNCTUATION

    def test_an_overlap_with_a_mark_is_refused_with_the_gate_s_message(self, tmp_path):
        tree = MarkedTree(tmp_path)
        status, reply = tree.set("quotedblleft", "qsTea", -3)
        assert status == 422, reply
        assert any(
            "contact:quotedblleft:qsTea.full:overlap:kern-3" in text for _code, text in reply["issues"]
        )
        assert tree.glyphs_path.read_text() == PUNCTUATION

    def test_a_mark_s_entry_the_writer_cannot_find_is_reported_and_refuses_its_edits(self, tmp_path):
        flow = PUNCTUATION.replace(
            '  quotedblleft.prop:  # “ U+201C\n    y_offset: 5\n    bitmap:\n      - "# #"\n      - "# #"\n      - " ##"\n',
            '  quotedblleft.prop: {y_offset: 5, bitmap: ["# #", "# #", " ##"]}\n',
        )
        tree = MarkedTree(tmp_path, punctuation=flow)
        assert (
            "has no entry for quotedblleft"
            in tree.routes.values_payload()["runes"]["quotedblleft"]["refusal"]
        )
        status, reply = tree.routes.post_delta(
            {
                "sets": [
                    {
                        "scope": "letters",
                        "lead": "quotedblleft",
                        "follow": "qsTea",
                        "by": -1,
                        "base": kern_writer.block_sha(""),
                    }
                ]
            }
        )
        assert status == 422 and "has no entry for quotedblleft" in reply["message"]
        assert tree.glyphs_path.read_text() == flow


class TestTheInventory:
    MARKS = {"period": 0x2E, "periodcentered": 0xB7, "periodcentered.lowered": 0xB7, "quotedblleft": 0x201C}

    def test_the_manual_s_words_keep_the_marks_written_against_them(self):
        page = '<p title="">. “” &ldquo;&zwnj;&rdquo;. x.</p>'.encode()
        pages = {kern_inventory.MANUAL_PAGES[0]: page, kern_inventory.MANUAL_PAGES[1]: None}
        letters = [0xE670, 0xE652]
        assert kern_inventory.manual_words(pages, letters) == [(0xE652,), (0xE670,), (0xE670, 0xE652)]
        found = kern_inventory.manual_words(pages, letters, [0x2E, 0x201C])
        assert found == [
            (0x2E, 0xE652),
            (0x2E, 0xE670),
            (0x201C, 0xE652, 0x200C, 0xE670),
            (0x201C, 0xE670),
            (0xE670, 0xE652, 0x2E),
        ]

    def test_two_marks_written_together_stay_in_one_word(self):
        page = "<p>\ue670.\u201c\ue652 ..\u201c</p>".encode()
        pages = {kern_inventory.MANUAL_PAGES[0]: page, kern_inventory.MANUAL_PAGES[1]: None}
        found = kern_inventory.manual_words(pages, [0xE670, 0xE652], [0x2E, 0x201C])
        assert found == [(0xE670, 0x2E, 0x201C, 0xE652)], "a run of marks with no letter is no word"

    def test_a_text_of_two_marks_settles_to_their_two_cells(self, tmp_path):
        spec = load(tmp_path)

        def settle(texts, _config) -> list[list[kern_inventory.Slot] | None]:
            slots: dict[int, kern_inventory.Slot] = {0xE670: IT, 0xB7: "periodcentered"}
            return [[slots[codepoint] for codepoint in text] for text in texts]

        run = kern_inventory.glyph_settle(spec, settle, self.MARKS)
        texts = [(0x2E, 0x201C), (0x201C, 0xB7), (0x201C, 0xB7, 0xE670), (0xB7, 0x2E)]
        assert run(texts, "default") == [
            [PERIOD, QUOTE_CELL],
            [QUOTE_CELL, DOT],
            [QUOTE_CELL, LOWERED, IT],
            [DOT, PERIOD],
        ]

    def test_a_text_is_cut_at_each_mark_and_settled_piece_by_piece(self, tmp_path):
        spec = load(tmp_path)
        asked: list[tuple[int, ...]] = []

        def settle(texts, _config) -> list[list[kern_inventory.Slot] | None]:
            asked.extend(texts)
            return [[IT if codepoint == 0xE670 else TEA_FULL for codepoint in text] for text in texts]

        run = kern_inventory.glyph_settle(spec, settle, self.MARKS)
        (slots,) = run([(0x201C, 0xE670, 0xE652, 0x2E)], "default")
        assert slots == [QUOTE_CELL, IT, TEA_FULL, PERIOD]
        assert asked == [(0xE670, 0xE652)], "the marks never reach the kernel"

    def test_the_namer_dot_s_slot_becomes_the_glyph_the_font_draws_there(self, tmp_path):
        spec = load(tmp_path)

        def settle(texts, _config) -> list[list[kern_inventory.Slot] | None]:
            slots: dict[int, kern_inventory.Slot] = {
                0xE670: IT,
                0xE653: LIGATURE_FULL,
                0xB7: "periodcentered",
                0x200C: "uni200C",
            }
            return [[slots[codepoint] for codepoint in text] for text in texts]

        run = kern_inventory.glyph_settle(spec, settle, self.MARKS)
        texts = [(0xB7, 0xE670), (0xB7, 0xE653), (0xE670, 0xB7), (0xB7, 0x200C, 0xE670)]
        assert run(texts, "default") == [[LOWERED, IT], [DOT, LIGATURE_FULL], [IT, DOT], [DOT, "uni200C", IT]]

    def test_a_refused_piece_refuses_its_text(self, tmp_path):
        spec = load(tmp_path)
        run = kern_inventory.glyph_settle(spec, lambda texts, _config: [None for _text in texts], self.MARKS)
        assert run([(0xE670, 0x2E)], "default") == [None]

    def test_a_mark_is_placed_at_the_left_letter_s_advance_and_advances_by_its_own(self, tmp_path):
        spec = load(tmp_path)
        records = {
            **realized(spec, CELLS),
            **{kern_glyph_cell(name): glyph.record for name, glyph in spec.kern_glyphs.items()},
        }
        # ·It is one pixel wide, so its advance is 2; the quotation mark's is 5.
        assert kern_inventory.place([QUOTE_CELL, IT, PERIOD], records) == [0, 5, 7]

    def test_the_marks_are_labeled_by_their_character_and_typed_with_its_code_point(self):
        assert kern_inventory.glyph_label("period", 0x2E) == "."
        assert kern_inventory.glyph_label("periodcentered.lowered", 0xB7) == "periodcentered.lowered"
        assert kern_inventory.glyph_label("qsAngleParenLeft", 0xE66E) == "qsAngleParenLeft"
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", spec_load.SpecWarning)
            spec = spec_load.load_default_spec()
        found = kern_inventory.glyph_codepoints(spec)
        assert (
            found["period"] == 0x2E
            and found["periodcentered.lowered"] == 0xB7
            and found["quotedblleft"] == 0x201C
        )
        assert set(found) == set(spec.kern_glyphs)
