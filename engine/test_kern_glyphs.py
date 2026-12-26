"""Tests for the kern glyphs: the punctuation marks the registry lists, which kern against the letters.

They follow one mark through every layer: the loader (`load_kern_glyphs` in `engine/spec-blood/kern.blood`), the kern stage's breaks and records (`kern.resolve`), the kern lookup's plan, the contact check, the conformance sweep's kern reading, the keys (`fingerprint`), the block writer (`kern_writer.locate_glyph`, `kern_writer.locate_group`) and the routes' edits, a kern group's among them; the inventory's texts of the marks are the build package's to test (the `marked` cases of `engine/build-blood/kern_inventory_cases_tests.blood`). The alphabet is engine/test_kern.py's, over a registry that lists the marks and a small glyph file written under `tmp_path`, and only the tests of the checked-in groups read glyph_data/punctuation.yaml.
"""

from __future__ import annotations

import dataclasses
import json
import textwrap
import warnings
from pathlib import Path

import pytest
import yaml

from engine.pipeline import defects, fingerprint, kern, minting, spec_load
from engine.pipeline import table as table_module
from engine.pipeline.model import CellId, ResolvedSpec, kern_glyph_cell
from engine.pipeline.settle import cell_label
from engine.pipeline.table import DecisionTable
from engine.review import kern_routes, kern_writer, store_lock
from engine.test_kern import (
    IT,
    LIGATURE_FULL,
    NO_FLIPPED,
    NO_LOOP,
    REGISTRY_WITH_ZWNJ,
    TEA_FULL,
    TEA_HALF,
    _alphabet,
    roomy_alphabet,
    cell,
    kerning_of,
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
BESIDE_CELLS = {
    "zwnj_before": [IT],
    "zwnj_after": [TEA_FULL_LOCKED],
    "edge_before": [IT],
    "edge_after": [IT],
    "namer_dot_before": [IT],
    "namer_dot_after": [IT],
}


def write_sources(
    tmp_path: Path,
    kerns: dict[str, list[dict]] | None = None,
    punctuation: str = PUNCTUATION,
    marks: tuple[str, ...] = MARKS,
    alphabet: dict[str, dict] | None = None,
) -> tuple[Path, Path, Path]:
    """Write the rune files of `alphabet`, the test alphabet by default, with `kerns`, a registry that lists `marks` as kern glyphs, and the glyph file, and return the runes directory, the registry and the glyph file."""
    runes_dir = tmp_path / "runes"
    runes_dir.mkdir(parents=True, exist_ok=True)
    for name, document in (alphabet or _alphabet()).items():
        records = (kerns or {}).get(name)
        body = {**document, "kern": records} if records else document
        (runes_dir / f"{name}.yaml").write_text(yaml.safe_dump(body, sort_keys=False))
    registry = tmp_path / "script.yaml"
    registry.write_text(MARKED_REGISTRY.replace("MARKS", ", ".join(marks)))
    glyphs_path = tmp_path / "glyph_data" / "punctuation.yaml"
    glyphs_path.parent.mkdir(parents=True, exist_ok=True)
    glyphs_path.write_text(punctuation)
    return runes_dir, registry, glyphs_path


def load(
    tmp_path: Path, kerns=None, punctuation: str = PUNCTUATION, marks=MARKS, alphabet=None
) -> ResolvedSpec:
    runes_dir, registry, glyphs_path = write_sources(tmp_path, kerns, punctuation, marks, alphabet)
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
    """One configuration's join table beside a decision table whose head lists `beside`, a map from a head key (`table.BESIDE_KEYS`) to the cells settled there. A key it leaves out lists the cells `BESIDE_CELLS` gives it: the registry has the ZWNJ and the namer dot as tokens, so the stage refuses a head with no cell beside a boundary."""
    joins = tables(spec, {config: rows})
    listed: dict[str, frozenset[str]] = {
        key: frozenset(cell_label(spec, one) for one in beside.get(key, BESIDE_CELLS[key]))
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
        moved = kerning_of(resolution, cells, tmp_path)
        assert moved[(cell_label(spec, NO_LOOP), "period")] == -50
        assert moved[("quotedblleft", cell_label(spec, TEA_FULL))] == -50
        assert ("period", cell_label(spec, TEA_FULL)) not in moved

    def test_the_classes_document_gives_each_mark_its_sides(self, tmp_path):
        spec, resolution, cells = self._kerned(tmp_path)
        document = kern.classes_document(resolution, cells)
        assert document["leading"]["quotedblleft"] == "quotedblleft"
        assert document["following"]["period"] == "period"
        assert ["qsNo", "period", -1] in document["values"]

    def test_a_kerned_mark_is_placed_at_its_own_advance_with_no_tightening(self, tmp_path):
        spec, resolution, cells = self._kerned(tmp_path)
        records = {**resolution.realized, **cells}
        # The quotation mark is three pixels wide and its advance is 5, so the Tall ·Tea's bar stands one blank column from the mark's last column at -1, beside it at -2 and in it at -3.
        for by, found in (
            (-1, []),
            (-2, ["contact:quotedblleft:qsTea.full:touch:edges3:kern-2"]),
            (-3, ["contact:quotedblleft:qsTea.full:overlap:px3:kern-3"]),
        ):
            report = defects.check_kerned_breaks(frozenset(), records, {(QUOTE_CELL, TEA_FULL): by})
            assert [defect.signature for defect in report.errors] == found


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

    GROUPS = """\
        # What the groups are for.
        quotes:  # a note on the entry
          glyphs: [period, quotedblleft]
          kern:
          - {right: {family: qsTea}, by: -1}
          - {right: {family: qsIt}, by: 1}

        # The next group's note.
        one:
          glyphs: [period]
          kern: []
        """

    def test_a_group_s_list_is_cut_out_of_its_entry_and_every_other_byte_stays(self):
        text = with_groups(self.GROUPS)
        located = kern_writer.locate_group(text, "quotes", self.FILE)
        assert (
            located.block == "kern:\n- {right: {family: qsTea}, by: -1}\n- {right: {family: qsIt}, by: 1}\n"
        )
        assert located.with_block(located.block, self.FILE) == text
        one = "kern:\n- {right: {family: qsTea}, by: 2}\n"
        assert located.with_block(one, self.FILE) == text.replace(
            "    - {right: {family: qsTea}, by: -1}\n    - {right: {family: qsIt}, by: 1}\n",
            "    - {right: {family: qsTea}, by: 2}\n",
        )

    @pytest.mark.parametrize("newline", ["\n", "\r\n"])
    def test_a_group_with_no_record_keeps_its_key_with_an_empty_list(self, newline):
        text = with_groups(self.GROUPS).replace("\n", newline)
        located = kern_writer.locate_group(text, "one", self.FILE)
        assert located.block == "" and located.with_block("", self.FILE) == text
        block = f"kern:{newline}- {{right: {{family: qsTea}}, by: -1}}{newline}"
        written = located.with_block(block, self.FILE)
        again = kern_writer.locate_group(written, "one", self.FILE)
        assert again.block == block and again.with_block("", self.FILE) == text
        assert yaml.safe_load(written)["kern_groups"]["one"]["kern"] == [
            {"right": {"family": "qsTea"}, "by": -1}
        ]

    @pytest.mark.parametrize(
        "text, message",
        [
            (PUNCTUATION, "has no kern group period"),
            (with_groups("other:\n  glyphs: [period]\n  kern: []\n"), "has no kern group period"),
            (with_groups("period: {glyphs: [quotedblleft], kern: []}\n"), "has no kern group period"),
            (with_groups("period:\n  kern: []\n  glyphs: [quotedblleft]\n"), "must be the entry's last key"),
            (
                with_groups("period:\n  glyphs: [period]\n  kern: [{right: {family: qsTea}, by: 1}]\n"),
                "is not a block list",
            ),
        ],
    )
    def test_a_group_the_writer_cannot_find_is_refused(self, text, message):
        """A mark's entry under `glyphs:` is never taken for a group's."""
        with pytest.raises(kern_writer.BlockRefused, match=message):
            kern_writer.locate_group(text, "period", self.FILE)

    def test_a_group_s_entry_is_never_taken_for_a_mark_s(self):
        text = with_groups("qsAngleParenLeft:\n  glyphs: [period]\n  kern: []\n")
        located = kern_writer.locate_glyph(text, "qsAngleParenLeft", self.FILE)
        assert located.prefix == text and located.block == ""

    def test_each_checked_in_group_s_list_is_rewritten_alone(self, tmp_path):
        """Over a copy of glyph_data/punctuation.yaml, a record added to each group's list and one taken out change lines of that list alone, comments and every other list staying byte for byte, and the first text comes back."""
        path = tmp_path / "punctuation.yaml"
        path.write_bytes((spec_load.REPO_ROOT / "glyph_data" / "punctuation.yaml").read_bytes())
        whole = kern_writer.read_text(path)
        document = yaml.safe_load(whole)
        assert document["kern_groups"]
        for name, group in document["kern_groups"].items():
            located = kern_writer.locate_group(whole, name, self.FILE)
            records = kern_writer.parse_block(located.block, self.FILE)
            assert [kern_writer.plain(record) for record in records] == group["kern"]
            assert located.with_block(kern_writer.render_block(records), self.FILE) == whole
            added = kern_writer.group_scope(name, "qsTea[half exit=x-height]").record(
                5, "A note, with a comma"
            )
            for changed in ([*records, added], records[1:], []):
                kern_writer.replace_text(
                    path,
                    located.with_block(kern_writer.render_block(changed), self.FILE),
                    tmp_path / "staging",
                )
                written = kern_writer.read_text(path)
                assert written.startswith(located.prefix) and written.endswith(located.suffix)
                lines = written.splitlines()[len(located.prefix.splitlines()) :]
                lines = lines[: len(lines) - len(located.suffix.splitlines())]
                assert len(lines) == (len(changed) + 1 if changed else 1)
                found = yaml.safe_load(written)
                assert found["kern_groups"][name].pop("kern") == [kern_writer.plain(one) for one in changed]
                other = yaml.safe_load(whole)
                del other["kern_groups"][name]["kern"]
                assert found == other
                back = kern_writer.locate_group(written, name, self.FILE)
                assert back.with_block(located.block, self.FILE) == whole

    def test_a_group_s_scope_fits_the_cells_its_follower_s_keys_name(self):
        half = cell("qsTea", "half", None, "x-height", "ex-bind-padded-left-1")
        for follow, fits in (
            ("qsTea", True),
            ("qsTea[half]", True),
            ("qsTea[full]", False),
            ("qsTea[half exit=x-height]", True),
            ("qsTea[half exit=none]", False),
            ("qsTea[half exit=x-height bitmap=padded-left-1]", True),
            ("qsTea[half exit=x-height bitmap=other]", False),
            ("qsIt", False),
        ):
            assert kern_writer.group_scope("quotes", follow).fits(half) == fits, follow
        assert kern_writer.group_scope("quotes", "qsTea[full exit=none]").fits(TEA_FULL)
        mark = kern_writer.group_scope("quotes", "period").bound(["period"])
        assert mark.right == (("glyph", "period"),) and mark.fits(PERIOD) and not mark.fits(DOT)
        assert (mark.label, mark.group, mark.rune) == ("quotes | period", "quotes", "group:quotes")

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
    """A repository tree under `tmp_path` holding the test alphabet with room after ·No (`roomy_alphabet`), the marked registry and the glyph file, and the routes over it, handed tables whose head lists `EDGES`."""

    def __init__(self, tmp_path: Path, kerns=None, punctuation: str = PUNCTUATION) -> None:
        self.root = tmp_path
        runes_dir, registry, self.glyphs_path = write_sources(
            tmp_path, kerns, punctuation, ("period", "quotedblleft"), roomy_alphabet()
        )
        self.build_out = tmp_path / "engine" / "out" / "build"
        self.build_out.mkdir(parents=True)
        self.routes = kern_routes.KernRoutes(
            tmp_path, self.build_out, tables_inputs=lambda: "the-stamp", runes_dir=runes_dir
        )
        self.routes.registry = registry
        self.routes.schema_dir = spec_load.DEFAULT_SCHEMA_DIR
        spec = load(tmp_path / "scratch", kerns, punctuation, ("period", "quotedblleft"), roomy_alphabet())
        built = built_tables(spec, BREAK_ROWS, EDGES)
        self.routes.tables = lambda: (built, "the-stamp", None)  # pyright: ignore[reportAttributeAccessIssue]

    def base(self, owner: str) -> str:
        if owner.startswith("group:"):
            text = self.glyphs_path.read_text()
            block = kern_writer.locate_group(text, owner.removeprefix("group:"), "punctuation.yaml").block
        elif owner in ("period", "quotedblleft"):
            block = kern_writer.locate_glyph(self.glyphs_path.read_text(), owner, "punctuation.yaml").block
        else:
            block = kern_writer.split_file((self.routes.runes_dir / f"{owner}.yaml").read_text())[1]
        return kern_writer.block_sha(block)

    def set(
        self, lead: str, follow: str, by: int | None, scope: str = "letters", **extra
    ) -> tuple[int, dict]:
        if "base" not in extra:
            extra["base"] = self.base(f"group:{lead}" if scope == "group" else lead.split("[")[0])
        return self.routes.post_delta(
            {"sets": [{"scope": scope, "lead": lead, "follow": follow, "by": by, **extra}]}
        )


@pytest.fixture
def minted(monkeypatch):
    """Mint the test's cells as engine/test_kern.py realizes them, since the handed tables' heads list no reachable cells."""

    monkeypatch.setattr(minting, "mint_cell_glyphs", lambda spec, _built: realized(spec, CELLS))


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
        both = BOTH.replace("by: -2", "by: -1")
        grouped = with_groups(both)
        tree = MarkedTree(tmp_path, punctuation=grouped)
        assert live({"values": tree.routes.values_payload()})[("quotedblleft", "qsTea")] == -1
        status, reply = tree.set("quotedblleft", "qsTea", 1)
        assert (status, reply["status"]) == (200, "applied"), reply
        assert tree.glyphs_path.read_text() == with_groups(
            both, with_kern("quotedblleft", "- {right: {family: qsTea}, by: 1}\n")
        )
        assert live(reply)[("quotedblleft", "qsTea")] == 1 and live(reply)[("period", "qsTea")] == -1
        status, reply = tree.set("quotedblleft", "qsTea", -1)
        assert status == 200, reply
        assert tree.glyphs_path.read_text() == grouped, "a record that restates the group's value is dropped"
        assert live(reply)[("quotedblleft", "qsTea")] == -1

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
            "contact:quotedblleft:qsTea.full:overlap:px3:kern-3" in text for _code, text in reply["issues"]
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


NESTED = """\
    every:
      glyphs: [period, quotedblleft]
      kern:
      - {right: {family: qsIt}, by: 1}
    one:  # the narrower group
      glyphs: [period]
      kern: []
    """


@pytest.mark.usefixtures("minted")
class TestTheGroupEdits:
    """A set of scope `group` on the routes: one record in the group's own list, which each mark takes below its own records and a narrower group's."""

    def _tree(self, tmp_path: Path, groups: str = NESTED, punctuation: str = PUNCTUATION) -> MarkedTree:
        return MarkedTree(tmp_path, punctuation=with_groups(groups, punctuation))

    def test_the_answer_lists_each_group_s_list_with_its_marks(self, tmp_path):
        payload = self._tree(tmp_path).routes.values_payload()
        assert kern_routes.check_values_payload(payload) == []
        assert list(payload["groups"]) == ["every", "one"]
        every, one = payload["groups"].values()
        assert (every["file"], every["members"]) == (
            "glyph_data/punctuation.yaml",
            ["period", "quotedblleft"],
        )
        assert every["text"] == "kern:\n- {right: {family: qsIt}, by: 1}\n"
        assert every["sha256"] == kern_writer.block_sha(every["text"])
        (record,) = every["records"]
        assert (record["path"], record["sides"]) == ("kern_groups.every.kern[0]", ["every", "qsIt"])
        assert (one["text"], one["records"], one["refusal"]) == ("", [], None)

    @pytest.mark.parametrize(
        "broken",
        [None, {"every": None}, {"every": {"file": "f", "text": "", "refusal": None, "records": []}}],
    )
    def test_an_answer_with_broken_groups_is_named(self, tmp_path, broken):
        payload = {**self._tree(tmp_path).routes.values_payload(), "groups": broken}
        assert kern_routes.check_values_payload(payload)

    def test_one_edit_kerns_every_mark_of_the_group_and_its_undo_gives_the_file_back(self, tmp_path):
        tree = self._tree(tmp_path)
        original = tree.glyphs_path.read_bytes()
        status, reply = tree.set("every", "qsTea", -1, "group", why="Tucked under the marks")
        assert (status, reply["status"]) == (200, "applied"), reply
        assert tree.glyphs_path.read_text() == with_groups(
            NESTED.replace(
                "      - {right: {family: qsIt}, by: 1}\n",
                "      - {right: {family: qsTea}, by: -1, why: Tucked under the marks}\n      - {right: {family: qsIt}, by: 1}\n",
            )
        )
        found = live(reply)
        assert found[("period", "qsTea")] == found[("quotedblleft", "qsTea")] == -1
        assert reply["changes"][0]["scope"] == "every | qsTea"
        both = ["period|qsTea", "quotedblleft|qsTea"]
        assert (reply["reaches"], reply["exceptions"]) == (both, [])
        assert reply["values"]["decided"] == {"facing": dict.fromkeys(both, -1), "letters": {}}
        (event,) = [json.loads(line) for line in tree.routes.journal.path.read_text().splitlines()]
        assert (event["rune"], sorted(event["reaches"][0])) == ("group:every", both)
        status, undone = tree.routes.post_undo({"undoes": reply["seq"]})
        assert (status, undone["status"]) == (200, "undone"), undone
        assert tree.glyphs_path.read_bytes() == original
        assert undone["values"]["decided"] == {"facing": {}, "letters": {}}

    def test_a_mark_s_own_record_and_a_narrower_group_s_stay_and_are_listed(self, tmp_path):
        own = with_kern("quotedblleft", "- {right: {family: qsTea}, by: -1}\n")
        groups = NESTED.replace("kern: []", "kern:\n      - {right: {family: qsTea}, by: 2}")
        tree = self._tree(tmp_path, groups, own)
        status, reply = tree.set("every", "qsTea", 1, "group")
        assert (status, reply["status"], reply["reaches"]) == (200, "unchanged", []), reply
        listed = {"follow": "qsTea", "kind": "group", "lead": "period", "by": 2, "owner": "one"}
        mark = {"follow": "qsTea", "kind": "mark", "lead": "quotedblleft", "by": -1, "owner": "quotedblleft"}
        assert reply["exceptions"] == [listed, mark]
        assert tree.glyphs_path.read_text() == with_groups(groups, own)

        assert tree.set("one", "qsTea", None, "group")[0] == 200
        assert "    kern: []\n" in tree.glyphs_path.read_text()
        status, reply = tree.set("every", "qsTea", 1, "group")
        assert (status, reply["status"], reply["exceptions"]) == (200, "applied", [mark]), reply
        assert live(reply)[("period", "qsTea")] == 1 and live(reply)[("quotedblleft", "qsTea")] == -1
        assert reply["reaches"] == ["period|qsTea"]
        assert reply["values"]["decided"]["facing"] == {"period|qsTea": 1}
        status, reply = tree.set("one", "qsTea", 3, "group")
        assert live(reply)[("period", "qsTea")] == 3
        assert reply["values"]["decided"]["facing"] == {"period|qsTea": 3}

    def test_a_drop_takes_the_group_s_record_and_its_marks_keep_what_they_inherit(self, tmp_path):
        tree = self._tree(tmp_path)
        assert tree.set("one", "qsIt", 2, "group")[0] == 200
        status, reply = tree.set("every", "qsIt", None, "group")
        assert (status, reply["status"]) == (200, "applied"), reply
        found = live(reply)
        assert found[("period", "qsIt")] == 2 and ("quotedblleft", "qsIt") not in found
        assert [one["lead"] for one in reply["exceptions"]] == ["period"]
        assert reply["values"]["decided"]["facing"] == {"period|qsIt": 2}
        status, reply = tree.set("one", "qsIt", None, "group")
        assert ("period", "qsIt") not in live(reply) and reply["values"]["decided"]["facing"] == {}
        assert tree.glyphs_path.read_text() == with_groups(
            NESTED.replace("kern:\n      - {right: {family: qsIt}, by: 1}", "kern: []")
        )

    def test_a_record_that_restates_the_broader_group_s_is_dropped(self, tmp_path):
        tree = self._tree(tmp_path)
        original = tree.glyphs_path.read_text()
        assert tree.set("one", "qsIt", 2, "group")[0] == 200
        status, reply = tree.set("one", "qsIt", 1, "group")
        assert (status, reply["status"], reply["changes"][0]["after"]) == (200, "applied", None)
        assert tree.glyphs_path.read_text() == original
        assert reply["values"]["decided"]["facing"] == {"period|qsIt": 1}

    def test_the_mark_s_own_later_edit_is_the_one_decided_until_it_is_dropped(self, tmp_path):
        tree = self._tree(tmp_path)
        assert tree.set("quotedblleft", "qsTea", 1)[0] == 200
        assert tree.set("quotedblleft", "qsTea", 0)[1]["values"]["decided"]["letters"] == {
            "quotedblleft|qsTea": 0
        }
        both = {"period|qsTea": -1, "quotedblleft|qsTea": -1}
        reply = tree.set("every", "qsTea", -1, "group")[1]
        assert reply["values"]["decided"] == {"facing": both, "letters": {}}
        reply = tree.set("quotedblleft", "qsTea", 2)[1]
        assert reply["values"]["decided"] == {
            "facing": {"period|qsTea": -1},
            "letters": {"quotedblleft|qsTea": 2},
        }
        reply = tree.set("quotedblleft", "qsTea", None)[1]
        assert reply["values"]["decided"] == {"facing": both, "letters": {}}

    def test_contact_on_one_mark_refuses_the_whole_edit(self, tmp_path):
        tree = self._tree(tmp_path)
        original = tree.glyphs_path.read_text()
        status, reply = tree.set("every", "qsTea", -3, "group")
        assert (status, reply["status"]) == (422, "refused")
        assert any("contact:quotedblleft:qsTea.full:overlap" in text for _code, text in reply["issues"])
        assert tree.glyphs_path.read_text() == original and not tree.routes.journal.path.exists()

    def test_a_group_s_edit_is_checked_for_joins(self, tmp_path, monkeypatch):
        tree = self._tree(tmp_path)

        def refuse(_self, _glyphs):
            raise kern.KernPlanError("a join would move")

        monkeypatch.setattr(kern.KernResolution, "check_joins", refuse)
        status, reply = tree.set("every", "qsTea", -1, "group")
        assert (status, reply["issues"]) == (422, [["KernPlanError", "a join would move"]])

    def test_a_stale_base_is_a_conflict_that_carries_the_group_s_list(self, tmp_path):
        tree = self._tree(tmp_path)
        stale = tree.base("group:every")
        assert tree.set("every", "qsTea", -1, "group")[0] == 200
        written = tree.glyphs_path.read_text()
        status, reply = tree.set("every", "qsTea", 1, "group", base=stale)
        assert (status, reply["status"]) == (409, "conflict")
        assert reply["block"]["text"] == kern_writer.locate_group(written, "every", "f").block
        assert tree.glyphs_path.read_text() == written
        assert tree.set("one", "qsTea", 2, "group")[0] == 200, "another list of the file is no conflict"

    def test_an_edit_waits_for_a_running_pass_and_is_decided_once_it_is_written(self, tmp_path):
        tree = self._tree(tmp_path)
        with store_lock.hold_flock(tree.routes.pass_lock):
            status, reply = tree.set("every", "qsTea", -1, "group")
            assert (status, reply["status"], reply["values"]["decided"]["facing"]) == (202, "pending", {})
        tree.routes.drain()
        payload = tree.routes.values_payload()
        assert payload["journal"]["pending"] == 0 and payload["journal"]["dropped"] == []
        assert payload["decided"]["facing"] == {"period|qsTea": -1, "quotedblleft|qsTea": -1}
        assert tree.routes.post_undo({"undoes": reply["seq"]})[1]["status"] == "undone"
        assert tree.routes.values_payload()["decided"]["facing"] == {}

    @pytest.mark.parametrize(
        ("lead", "follow", "code", "says"),
        [
            ("none-such", "qsTea", 422, "no kern group"),
            ("every", "qsNone", 422, "no rune of the alphabet"),
            ("Every", "qsTea", 400, "kern group's name"),
            ("every", "qsTea[entry=none]", 400, "does not take"),
        ],
    )
    def test_a_set_that_names_no_group_or_no_follower_is_refused(self, tmp_path, lead, follow, code, says):
        tree = self._tree(tmp_path)
        original = tree.glyphs_path.read_text()
        status, reply = tree.set(lead, follow, -1, "group", base="0" * 64)
        assert status == code and says in reply["message"], reply
        assert tree.glyphs_path.read_text() == original

    def test_a_group_s_record_for_a_mark(self, tmp_path):
        tree = self._tree(tmp_path)
        status, reply = tree.set("every", "period", 1, "group")
        assert status == 200, reply
        assert "- {right: {glyph: period}, by: 1}" in tree.glyphs_path.read_text()
        assert reply["reaches"] == ["period|period", "quotedblleft|period"]

    def test_the_group_s_own_record_for_one_stance_stays_and_is_listed(self, tmp_path):
        tree = self._tree(tmp_path)
        spec = tree.routes._load(tree.routes.runes_dir)
        built = built_tables(spec, BREAK_ROWS, {**EDGES, "edge_after": [TEA_FULL, TEA_HALF, IT]})
        tree.routes.tables = lambda: (built, "the-stamp", None)  # pyright: ignore[reportAttributeAccessIssue]
        status, reply = tree.set("every", "qsTea[half]", 1, "group")
        assert (status, reply["reaches"]) == (200, ["period|qsTea[half]", "quotedblleft|qsTea[half]"]), reply
        status, reply = tree.set("every", "qsTea", 2, "group")
        assert status == 200, reply
        assert tree.glyphs_path.read_text() == with_groups(
            NESTED.replace(
                "      - {right: {family: qsIt}, by: 1}\n",
                "      - {right: {family: qsTea}, by: 2}\n      - {right: {family: qsTea, stance: half}, by: 1}\n      - {right: {family: qsIt}, by: 1}\n",
            )
        )
        assert reply["reaches"] == ["period|qsTea[full]", "quotedblleft|qsTea[full]"]
        assert reply["exceptions"] == [
            {"lead": lead, "follow": "qsTea[half]", "by": 1, "owner": "every", "kind": "group"}
            for lead in ("period", "quotedblleft")
        ]


def test_a_group_event_with_no_usable_reach_decides_nothing_and_breaks_nothing(tmp_path):
    delta = {"sets": [{"scope": "group", "lead": "every", "follow": "qsTea", "by": 1, "base": "0" * 64}]}
    path = tmp_path / "journal.ndjson"
    events = [{"reaches": reach} for reach in (None, "x", [], [None], [[1]])] + [{}]
    path.write_text(
        "".join(
            json.dumps({"seq": seq, "event": "applied", "delta": delta, **event}) + "\n"
            for seq, event in enumerate(events, 1)
        )
    )
    assert kern_routes.Decisions(path).payload() == {"facing": {}, "letters": {}}
