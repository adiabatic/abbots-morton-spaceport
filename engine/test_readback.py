"""Read-back tests over a real build of the mini fixture spec. The fixture runs the whole emit and compile path, so the font under test has every stage the shipped font has: the ss10 input substitution, the guarded and plain formation lookups, the marker lookups, the ZWNJ lock, the settlement lookup dispatched on the glyph after the input to nested lookups that hold refined rules, and the namer dot. A clean build must verify with zero divergences. Each corruption test edits the compiled font so it no longer matches the plan, and checks that read-back reports the mismatch under the right stage name. A second fixture narrows the spec to an alphabet whose settlement lookup is too small to dispatch, which read-back checks as one lookup."""

import dataclasses
import math
from types import SimpleNamespace
from typing import Any

import pytest

from engine.pipeline import (
    compile_font,
    conform,
    emit_gpos,
    emit_gsub,
    fingerprint,
    fixtures,
    geometry,
    kern,
    kern_parity,
    kernel_exec,
    pack_gsub,
    readback,
    run_build,
    spec_load,
)
from engine.pipeline.model import KernBlock, KernFollower, KernRecord, VariationSelector
from engine.pipeline.shapers import Shaper
from engine.tools import cycle_timings as ct
from engine.tools import sweep_exec

CONFIGS = ("default", "ss03")


# An alphabet of the mini spec whose settlement lookup feaLib compiles into fewer subtables than `pack_gsub.MIN_SUBTABLES`, so `pack_gsub.pack_font` leaves it undispatched. It holds a ligature, as every build must (`test_every_rows_alphabet_narrows_the_store_and_holds_a_manual_pin_and_a_ligature` in `engine/test_fault_kit.py`).
UNDISPATCHED_ALPHABET = ("qsTea", "qsOy", "qsTea_qsOy")


@pytest.fixture(autouse=True, scope="module")
def _kern_parity():
    """Hold every kern resolution this module makes, the ones inside its module fixtures included, to the crate's (`kern_parity.checking`)."""
    with kern_parity.checking():
        yield


def _compiled(spec, font_path):
    """Run the emit and compile path over `spec` and return what read-back takes and the corruption tests edit: the font at `font_path`, the GSUB plan, the cursive registrations, and the ss10 copies."""
    tables: dict[str, tuple] = {
        config: kernel_exec.build_tables(spec, conform.features_for_config(config)) for config in CONFIGS
    }
    cell_glyphs = run_build.mint_cell_glyphs(spec, tables)
    bare, copies, ss10_copies = run_build.mint_raw_glyphs(spec)
    dots = run_build.namer_dot_glyphs()
    curs_glyphs = {**cell_glyphs, **bare, **copies}
    gsub_plan = emit_gsub.emit_gsub(spec, tables, glyphs={**cell_glyphs, **bare}, ss10_copies=ss10_copies)
    gpos_fea = emit_gpos.emit_gpos(curs_glyphs, spec=spec)
    compile_font.build_font({**curs_glyphs, **dots}, gsub_plan.fea_text + "\n" + gpos_fea, font_path)
    cursive = emit_gpos.cursive_registrations(curs_glyphs, spec=spec)
    return font_path, gsub_plan, cursive, ss10_copies


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    return _compiled(fixtures.mini_spec(), tmp_path_factory.mktemp("senior-readback") / "SeniorReadback.otf")


@pytest.fixture(scope="module")
def undispatched(tmp_path_factory):
    """The mini fixture narrowed to `UNDISPATCHED_ALPHABET` as the alphabet switch narrows a spec (`spec_load.narrowed`), compiled like `built`. Its settlement lookup holds its rules itself."""
    spec = spec_load.narrowed(fixtures.mini_spec(), UNDISPATCHED_ALPHABET)
    return _compiled(spec, tmp_path_factory.mktemp("senior-undispatched") / "SeniorUndispatched.otf")


class TestOverlayCase:
    """The conformance sweep's overlay case on the real mini font, swept by the sweep binary (`sweep_exec.sweep_font`). Under ss10, HarfBuzz shapes every text up to `OVERLAY_MAX_LENGTH` as per-letter copies at zero offset with their `hmtx` advances, with nothing formed and nothing attached."""

    def test_the_overlay_case_passes_on_the_mini_font(self, built, tmp_path):
        spec = fixtures.mini_spec()
        font_path, _plan, _cursive, _copies = built
        facts = sweep_exec.sweep_facts(tmp_path / "facts.json", font_path, spec, None, None)
        result = sweep_exec.sweep_font(spec, facts, font_path, "ss10", conform.SWEEP_MAX_LENGTH)
        assert result.divergences_by_kind == {}
        assert result.exemplars == []
        alphabet = len(conform.spec_alphabet(spec))
        assert result.sequences == alphabet + alphabet**2


def _feature_record(font, table_tag, feature_tag):
    for record in font[table_tag].table.FeatureList.FeatureRecord:
        if record.FeatureTag == feature_tag:
            return record
    raise AssertionError(f"{table_tag} registers no {feature_tag} feature")


def _stage_index(font, plan, stage):
    calt = _feature_record(font, "GSUB", "calt")
    return calt.Feature.LookupListIndex[plan.calt_stages.index(stage)]


def _inner(subtable):
    return getattr(subtable, "ExtSubTable", subtable)


def _compiled_size(font, table):
    from fontTools.ttLib.tables.otBase import OTTableWriter

    writer = OTTableWriter()
    table.compile(writer, font)
    return len(writer.getAllData())


def _rule_tables_size(font, subtable):
    return sum(
        _compiled_size(font, rule)
        for class_set in subtable.ChainSubClassSet or []
        if class_set is not None
        for rule in class_set.ChainSubClassRule
    )


def _corrupted_report(built, tmp_path, name, mutate):
    from fontTools.ttLib import TTFont

    font_path, plan, cursive, _copies = built
    out_path = tmp_path / f"{name}.otf"
    font = TTFont(str(font_path))
    try:
        mutate(font, plan)
        font.save(str(out_path))
    finally:
        font.close()
    return readback.verify_font(out_path, plan, cursive)


def _named(report, needle):
    return [line for line in report["divergences"] if needle in line]


def _settle_buckets(font, plan):
    """The settlement's outer lookup index and its dispatch decompiled per input glyph (`pack_gsub.per_glyph_buckets`)."""
    index = _stage_index(font, plan, "qs_settle")
    return index, pack_gsub.per_glyph_buckets(list(font["GSUB"].table.LookupList.Lookup), index)


def _nested_indices(buckets):
    """The nested lookups the outer rules of `buckets` name, in index order."""
    return sorted(
        {nested for glyph_buckets in buckets.values() for _followers, nested, _rules in glyph_buckets}
    )


def _glyph_rules(plan, glyph):
    """The plan's settlement rules for one input glyph, in the plan's order."""
    return [rule for rule in plan.settle_rules if rule.input_glyph == glyph]


def _plan_buckets(plan):
    """What the plan alone says each input glyph's dispatch holds, as indices among the glyph's plan rules: for each follower that a first lookahead slot of the glyph's rules names, the rules it allows (those whose first slot holds it and those with no lookahead), and the rules with no lookahead."""
    out = {}
    for glyph in sorted({rule.input_glyph for rule in plan.settle_rules}):
        rules = _glyph_rules(plan, glyph)
        named = set().union(*(rule.lookahead[0] for rule in rules if rule.lookahead))
        allowed = {
            follower: tuple(
                index
                for index, rule in enumerate(rules)
                if not rule.lookahead or follower in rule.lookahead[0]
            )
            for follower in named
        }
        out[glyph] = (allowed, tuple(index for index, rule in enumerate(rules) if not rule.lookahead))
    return out


def _rule_count(lookup):
    """How many rules a chained-context lookup's subtables hold, counted off the tables: one for a format-3 subtable and one for each ChainSubClassRule of a format-2 subtable. It is the count over input glyphs when each rule's input is one glyph, as in a nested lookup of the dispatch."""
    count = 0
    for subtable in lookup.SubTable:
        inner = _inner(subtable)
        if inner.Format == 3:
            count += 1
            continue
        count += sum(
            len(class_set.ChainSubClassRule)
            for class_set in inner.ChainSubClassSet or []
            if class_set is not None
        )
    return count


def _plan_shapes(plan, glyph, followers):
    """The slot shapes of the plan rules for `glyph` that a bucket with these followers holds, in the plan's order: those whose first lookahead slot holds one of the followers and those with no lookahead, or those alone for the bucket with no lookahead (`followers` None)."""
    return [
        ((rule.backtrack,) if rule.backtrack else (), rule.lookahead)
        for rule in plan.settle_rules
        if rule.input_glyph == glyph
        and (not rule.lookahead or (followers is not None and bool(rule.lookahead[0] & followers)))
    ]


def _whole_rule_site(buckets, plan):
    """The first bucket, by input glyph in sorted order and then by the glyph's own order, whose nested rules are the plan rules its followers allow, unsplit, with a rule followed by another and holding a slot of two or more glyphs: its glyph, its position among the glyph's buckets, the nested lookup it names, `where` as read-back names the bucket, the rule's index in the bucket, `backtrack` or `lookahead`, and the slot's index."""
    for glyph in sorted(buckets):
        for position, (followers, nested, rules) in enumerate(buckets[glyph]):
            if [(rule.backtrack, rule.lookahead) for rule in rules] != _plan_shapes(plan, glyph, followers):
                continue
            for index, rule in enumerate(rules[:-1]):
                for side in ("backtrack", "lookahead"):
                    for slot, members in enumerate(getattr(rule, side)):
                        if len(members) > 1:
                            return SimpleNamespace(
                                glyph=glyph,
                                position=position,
                                nested=nested,
                                where=f"{glyph} bucket {position} (lookup {nested})",
                                index=index,
                                side=side,
                                slot=slot,
                            )
    raise AssertionError(
        "no bucket of the fixture's settlement dispatch holds an unsplit rule with a slot of two or more glyphs"
    )


def _with_slot(rule, side, slot, members):
    slots = list(getattr(rule, side))
    slots[slot] = members
    return dataclasses.replace(rule, **{side: tuple(slots)})


def _write_format3(font, lookup, sequences):
    """Replace the chained-context lookup's subtables with one format-3 subtable per rule of `sequences`, input glyph by input glyph in sorted order, each over the rule's own input set and Extension-wrapped when the lookup is an Extension lookup."""
    ot = pack_gsub._ot()

    def coverage(glyphs):
        table = ot.Coverage()
        table.glyphs = sorted(glyphs, key=font.getGlyphID)
        return table

    subtables = []
    for glyph in sorted(sequences):
        for rule in sequences[glyph]:
            subtable = ot.ChainContextSubst()
            subtable.Format = 3
            subtable.BacktrackCoverage = [coverage(members) for members in rule.backtrack]
            subtable.BacktrackGlyphCount = len(rule.backtrack)
            subtable.InputCoverage = [coverage(rule.input)]
            subtable.InputGlyphCount = 1
            subtable.LookAheadCoverage = [coverage(members) for members in rule.lookahead]
            subtable.LookAheadGlyphCount = len(rule.lookahead)
            subtable.SubstLookupRecord = []
            for sequence_index, lookup_index in rule.records:
                record = ot.SubstLookupRecord()
                record.SequenceIndex = sequence_index
                record.LookupListIndex = lookup_index
                subtable.SubstLookupRecord.append(record)
            subtable.SubstCount = len(subtable.SubstLookupRecord)
            if lookup.LookupType == 7:
                wrapper = ot.ExtensionSubst()
                wrapper.Format = 1
                wrapper.ExtensionLookupType = 6
                wrapper.ExtSubTable = subtable
                subtable = wrapper
            subtables.append(subtable)
    lookup.SubTable = subtables
    lookup.SubTableCount = len(subtables)


def _rewrite_settlement(font, plan, edit):
    """Rewrite each nested lookup of the settlement's dispatch as `_write_format3` writes it, from its decompiled per-glyph sequences once `edit` has changed them in place. `edit` takes those sequences keyed by nested lookup index and the buckets they were decompiled from (`_settle_buckets`); the outer lookup keeps its packed subtables."""
    lookups = font["GSUB"].table.LookupList.Lookup
    _index, buckets = _settle_buckets(font, plan)
    sequences = {
        nested: pack_gsub.per_glyph_sequences(lookups[nested]) for nested in _nested_indices(buckets)
    }
    edit(sequences, buckets)
    for nested, rules in sequences.items():
        _write_format3(font, lookups[nested], rules)


def _rewrite_outer(font, plan, edit):
    """Rewrite the settlement's outer lookup as `_write_format3` writes it, one rule for each bucket of each input glyph (`_settle_buckets`, which joins the pieces of a refined outer rule), once `edit` has changed those rules in place. Each is a `pack_gsub.LogicalRule` with no backtrack, the bucket's followers as its one lookahead slot or no lookahead for the bucket with none, and one record at sequence index 0 that names the bucket's nested lookup."""
    index, buckets = _settle_buckets(font, plan)
    sequences = {
        glyph: [
            pack_gsub.LogicalRule(
                (), frozenset({glyph}), () if followers is None else (followers,), ((0, nested),)
            )
            for followers, nested, _rules in glyph_buckets
        ]
        for glyph, glyph_buckets in buckets.items()
    }
    edit(sequences)
    _write_format3(font, font["GSUB"].table.LookupList.Lookup[index], sequences)


def _outer_where(glyph, position, rule):
    """How read-back names the bucket an outer rule written by `_rewrite_outer` stands for."""
    return f"{glyph} bucket {position} (lookup {rule.records[0][1]})"


def _rewrite_whole(font, plan, edit):
    """Rewrite an undispatched settlement lookup as `_write_format3` writes it, from its decompiled per-glyph sequences, each rule's input narrowed to the one glyph, once `edit` has changed them in place."""
    lookup = font["GSUB"].table.LookupList.Lookup[_stage_index(font, plan, "qs_settle")]
    sequences = {
        glyph: [dataclasses.replace(rule, input=frozenset({glyph})) for rule in rules]
        for glyph, rules in pack_gsub.per_glyph_sequences(lookup).items()
    }
    edit(sequences)
    _write_format3(font, lookup, sequences)


def _differing_neighbors(plan):
    """The first input glyph in sorted order with two consecutive plan rules of different outcomes: the glyph, the first of the two rules' index among the glyph's plan rules, and the second one's outcome."""
    for glyph in sorted({rule.input_glyph for rule in plan.settle_rules}):
        rules = _glyph_rules(plan, glyph)
        for index, (rule, after) in enumerate(zip(rules, rules[1:])):
            if rule.outcome != after.outcome:
                return glyph, index, after.outcome
    raise AssertionError("no input glyph of the plan has two consecutive rules of different outcomes")


def _pad_group(font, lookup):
    """Pad the lookup's first format-2 subtable that has lookahead classes with copies of one of its rules, each with a longer lookahead than the last, so every copy is a distinct table the serializer cannot share, and stop once its rule tables pass `GROUP_RULE_BYTES_CEILING`, well under the size hb.repack can serialize. Returns the subtable's index in the lookup and the size of its rule tables."""
    from copy import copy

    index, inner = next(
        (index, _inner(subtable))
        for index, subtable in enumerate(lookup.SubTable)
        if _inner(subtable).Format == 2 and _inner(subtable).LookAheadClassDef.classDefs
    )
    class_set = next(class_set for class_set in inner.ChainSubClassSet if class_set is not None)
    rule = class_set.ChainSubClassRule[0]
    pad = min(inner.LookAheadClassDef.classDefs.values())
    size = _rule_tables_size(font, inner)
    while size <= readback.GROUP_RULE_BYTES_CEILING:
        padded = copy(rule)
        padded.LookAhead = list(rule.LookAhead or []) + [pad] * len(class_set.ChainSubClassRule)
        padded.LookAheadGlyphCount = len(padded.LookAhead)
        class_set.ChainSubClassRule.append(padded)
        size += _compiled_size(font, padded)
    class_set.ChainSubClassRuleCount = len(class_set.ChainSubClassRule)
    return index, size


class TestReadback:
    def test_a_clean_build_verifies(self, built):
        font_path, plan, cursive, _copies = built
        report = readback.verify_font(font_path, plan, cursive)
        assert report["divergences"] == []
        assert report["pass"]
        assert report["checked"]["settle_rules"] == plan.rule_count
        assert report["checked"]["settle_font_rules"] > plan.rule_count
        assert report["checked"]["guarded_rows"] == len(plan.formation_guarded_rows) > 0
        assert report["checked"]["cursive_anchors"]

    def test_the_isolation_claim_is_recorded_off_the_bytes(self, built):
        """The isolation record: every letter cmap glyph has a copy, no copy appears at any position of another GSUB lookup except the namer-dot stage, and no copy has a cursive anchor. The record counts the positions it checked."""
        from fontTools.ttLib import TTFont

        font_path, plan, cursive, copies = built
        report = readback.verify_font(font_path, plan, cursive)
        isolation = report["checked"]["isolation"]
        font = TTFont(str(font_path))
        try:
            letters = {
                name
                for name in (font.getBestCmap() or {}).values()
                if name not in ("space", "uni200C", "periodcentered")
            }
        finally:
            font.close()
        assert letters == set(copies)
        assert isolation == {
            "cmap_letters": len(letters),
            "copies": len(copies),
            "positions_checked": isolation["positions_checked"],
        }
        assert isolation["positions_checked"] > report["checked"]["settle_rules"]
        assert report["checked"]["anchorless_copies"] == len(copies)

    def test_the_plan_carries_every_stage_in_definition_order(self, built):
        _font_path, plan, _cursive, copies = built
        assert plan.calt_stages == (
            "qs_formation_guarded",
            "qs_formation",
            "qs_zwnj",
            "qs_settle",
            "qs_namer_dot_word_start",
        )
        assert len(plan.settle_rules) == plan.rule_count > 0
        assert plan.ss10_input == dict(copies)
        assert sorted(plan.marker_lines) == ["ss02", "ss03", "ss04", "ss05"]
        assert plan.formation_plain == ((("qsTea", "qsOy"), "qsTea_qsOy"),)
        assert plan.namer_dot_stage is not None and plan.namer_dot_stage[0] == "periodcentered"

    def test_settlement_resolves_through_lookups_between_the_zwnj_lock_and_settlement(self, built):
        """Every settlement rule, as the nested lookups of the dispatch hold it, takes its outcome from a single-substitution lookup that the emitter defines after the ZWNJ lock and before the settlement's outer lookup. The lookups between those two stages are these, plus the one feaLib creates for the ZWNJ lock's inline `by`, directly after the ZWNJ lock. The k-th of them maps each input glyph to the k-th distinct outcome its planned rules name, so there are as many as the most outcomes any input glyph takes."""
        from fontTools.ttLib import TTFont

        font_path, plan, _cursive, _copies = built
        font = TTFont(str(font_path))
        try:
            lookups = font["GSUB"].table.LookupList.Lookup
            zwnj_lock = _stage_index(font, plan, "qs_zwnj")
            settlement, buckets = _settle_buckets(font, plan)
            assert zwnj_lock + 1 < settlement
            assert buckets
            reached: set[int] = set()
            for glyph_buckets in buckets.values():
                for _followers, _nested, rules in glyph_buckets:
                    for rule in rules:
                        assert len(rule.records) == 1 and rule.records[0][0] == 0
                        reached.add(rule.records[0][1])
            outcome_lookups = range(zwnj_lock + 2, settlement)
            assert reached == set(outcome_lookups)
            assert readback._single_mapping(lookups[zwnj_lock + 1]) is not None
            for index in outcome_lookups:
                assert lookups[index].LookupType == 1 and lookups[index].SubTableCount == 1
            mappings = [readback._single_mapping(lookups[index]) or {} for index in outcome_lookups]
        finally:
            font.close()
        first_seen: dict[str, list[str]] = {}
        for rule in plan.settle_rules:
            outcomes = first_seen.setdefault(rule.input_glyph, [])
            if rule.outcome not in outcomes:
                outcomes.append(rule.outcome)
        assert len(mappings) == max(len(outcomes) for outcomes in first_seen.values()) > 1
        for glyph, outcomes in first_seen.items():
            assert [mapping[glyph] for mapping in mappings if glyph in mapping] == outcomes
            assert all(glyph in mapping for mapping in mappings[: len(outcomes)])
        assert set().union(*mappings) == set(first_seen)

    def test_the_offset_budget_is_read_off_the_raw_table(self, built):
        """The lookup and subtable counts from the raw GSUB byte walk match the decoded table's counts, which checks that the walk reads the right uint16 fields. The LookupList headroom is the room past the farthest lookup: the LookupList's count and offset array and every other lookup table, each six bytes and an offset for each subtable, lie between the LookupList's start and that lookup, so the headroom is at most what they leave. The same parse records how many subtables of the settlement's outer and nested lookups use formats 2 and 3."""
        from fontTools.ttLib import TTFont

        font_path, plan, cursive, _copies = built
        report = readback.verify_font(font_path, plan, cursive)
        budget = report["checked"]["gsub_budget"]
        font = TTFont(str(font_path))
        try:
            lookup_list = font["GSUB"].table.LookupList
            assert budget["lookups"] == lookup_list.LookupCount
            assert budget["subtables"] == sum(lookup.SubTableCount for lookup in lookup_list.Lookup)
            outer, buckets = _settle_buckets(font, plan)
            settle_subtables = sum(
                lookup_list.Lookup[index].SubTableCount for index in [outer, *_nested_indices(buckets)]
            )
            lookup_tables = [6 + 2 * lookup.SubTableCount for lookup in lookup_list.Lookup]
        finally:
            font.close()
        assert 0 < budget["subtable_offset_headroom"] <= 65_535
        before_the_farthest = 2 + 2 * len(lookup_tables) + sum(lookup_tables) - max(lookup_tables)
        assert 0 < budget["lookuplist_offset_headroom"] <= 65_535 - before_the_farthest
        assert budget["floor"] == readback.SUBTABLE_OFFSET_HEADROOM_FLOOR
        formats = report["checked"]["settle_subtable_formats"]
        assert formats["format2"] >= 1
        assert formats["format3"] == 0
        assert formats["format2"] + formats["format3"] == settle_subtables

    def test_the_largest_group_is_measured_in_serialized_rule_bytes(self, built):
        """The largest-group figure is the serialized size of that subtable's ChainSubClassRule tables, which each rule's own compile measures independently of read-back's count arithmetic, and it names the largest format-2 subtable of the settlement's outer and nested lookups and the lookup that holds it."""
        from fontTools.ttLib import TTFont

        font_path, plan, cursive, _copies = built
        budget = readback.verify_font(font_path, plan, cursive)["checked"]["gsub_budget"]
        font = TTFont(str(font_path))
        try:
            lookups = font["GSUB"].table.LookupList.Lookup
            outer, buckets = _settle_buckets(font, plan)
            sizes = {
                (lookup_index, index): _rule_tables_size(font, _inner(subtable))
                for lookup_index in [outer, *_nested_indices(buckets)]
                for index, subtable in enumerate(lookups[lookup_index].SubTable)
                if _inner(subtable).Format == 2
            }
        finally:
            font.close()
        assert budget["largest_group_rule_bytes"] == max(sizes.values()) > 0
        located = (budget["largest_group_lookup_index"], budget["largest_group_subtable_index"])
        assert sizes[located] == max(sizes.values())
        assert budget["group_rule_bytes_ceiling"] == readback.GROUP_RULE_BYTES_CEILING == 49_151

    def test_the_report_counts_the_dispatch(self, built):
        """The report says the settlement lookup is dispatched, confirms every plan rule, and counts the dispatch beside it. The counts the buckets ought to hold follow from the plan alone (`_plan_buckets`): the followers of a glyph that allow the same plan rules share a bucket, the rules with no lookahead have one of their own, a bucket holds each rule it allows once, and there are as many nested lookups as the most buckets any glyph has. The nested lookups hold each of those rules whole or in pieces, counted here off their subtables. The nested lookups the report counts are those the outer lookup's rules name, all of them after it in the LookupList, and its subtable formats cover the outer lookup and those nested lookups together."""
        from fontTools.ttLib import TTFont

        font_path, plan, cursive, _copies = built
        checked = readback.verify_font(font_path, plan, cursive)["checked"]
        font = TTFont(str(font_path))
        try:
            lookups = font["GSUB"].table.LookupList.Lookup
            outer = _stage_index(font, plan, "qs_settle")
            named = sorted(set(readback._invoked(lookups[outer])))
            formats = [
                _inner(subtable).Format for index in [outer, *named] for subtable in lookups[index].SubTable
            ]
            held = sum(_rule_count(lookups[index]) for index in named)
        finally:
            font.close()
        most_buckets = bucketed = 0
        for allowed, bare in _plan_buckets(plan).values():
            lists = set(allowed.values())
            most_buckets = max(most_buckets, len(lists) + bool(bare))
            bucketed += sum(len(rules) for rules in lists) + len(bare)
        assert checked["settle_dispatched"] is True
        assert checked["settle_rules"] == plan.rule_count
        assert checked["settle_input_glyphs"] == len({rule.input_glyph for rule in plan.settle_rules})
        assert checked["settle_bucketed_rules"] == bucketed > checked["settle_rules"]
        assert checked["settle_font_rules"] == held > checked["settle_bucketed_rules"]
        assert checked["settle_nested_lookups"] == len(named) == most_buckets > 0
        assert all(index > outer for index in named)
        assert checked["settle_subtable_formats"] == {
            "format2": formats.count(2),
            "format3": formats.count(3),
        }
        assert sum(checked["settle_subtable_formats"].values()) == len(formats)

    def test_the_boundary_glyphs_are_inert_on_the_bytes(self, built):
        """Checked once on the written font instead of at every shaped ZWNJ slot: no substituted position of any lookup admits a boundary glyph, `uni200C` has zero advance, and neither boundary glyph draws an outline."""
        font_path, plan, cursive, _copies = built
        report = readback.verify_font(font_path, plan, cursive)
        boundary = report["checked"]["boundary_glyphs"]
        assert boundary["substituted_positions"] > 0
        assert boundary["uni200C"]["advance"] == 0
        assert boundary["uni200C"]["inked"] is False
        assert boundary["space"]["inked"] is False
        assert report["pass"]

    def test_the_budget_figures_are_the_reports_own_under_the_names_the_journal_reads(self, built):
        """`budget_figures` hands the timings journal the report's own figures, under exactly the names `cycle_timings.READBACK_TOKENS` reads, so a renamed report key cannot drop a figure from the journal unnoticed. A report with no settlement lookup gives no figure."""
        font_path, plan, cursive, _copies = built
        report = readback.verify_font(font_path, plan, cursive)
        checked = report["checked"]
        figures = readback.budget_figures(report)
        assert figures == {
            "settle_format2": checked["settle_subtable_formats"]["format2"],
            "settle_format3": checked["settle_subtable_formats"]["format3"],
            "subtable_offset_headroom": checked["gsub_budget"]["subtable_offset_headroom"],
            "gsub_lookups": checked["gsub_budget"]["lookups"],
            "settle_rules": checked["settle_rules"],
            "largest_group_rule_bytes": checked["gsub_budget"]["largest_group_rule_bytes"],
        }
        assert tuple(figures) == ct.READBACK_FIGURES
        assert readback.budget_figures({"pass": False, "checked": {}}) == {}

    def test_verification_is_deterministic(self, built):
        font_path, plan, cursive, _copies = built
        assert readback.verify_font(font_path, plan, cursive) == readback.verify_font(
            font_path, plan, cursive
        )


class TestCorruptions:
    def test_unregistering_settlement_from_calt(self, built, tmp_path):
        def mutate(font, plan):
            calt = _feature_record(font, "GSUB", "calt").Feature
            del calt.LookupListIndex[plan.calt_stages.index("qs_settle")]
            calt.LookupCount = len(calt.LookupListIndex)

        report = _corrupted_report(built, tmp_path, "unregistered-settle", mutate)
        assert not report["pass"]
        assert _named(report, "calt registration:")

    def test_permuting_the_calt_stage_order(self, built, tmp_path):
        def mutate(font, _plan):
            calt = _feature_record(font, "GSUB", "calt").Feature
            calt.LookupListIndex[0], calt.LookupListIndex[1] = (
                calt.LookupListIndex[1],
                calt.LookupListIndex[0],
            )

        report = _corrupted_report(built, tmp_path, "permuted-calt", mutate)
        assert not report["pass"]
        assert _named(report, "lookup order:")

    def test_a_nonzero_lookup_flag(self, built, tmp_path):
        def mutate(font, plan):
            index = _stage_index(font, plan, "qs_settle")
            font["GSUB"].table.LookupList.Lookup[index].LookupFlag = 8

        report = _corrupted_report(built, tmp_path, "flagged-settle", mutate)
        assert not report["pass"]
        flagged = _named(report, "lookupFlag:")
        assert flagged and "LookupFlag 8" in flagged[0]

    def test_retargeting_a_settlement_outcome(self, built, tmp_path):
        """A single substitution that maps an input glyph to another outcome settles the glyph wrongly under every rule that names it. The test remaps the glyph in the outcome lookup that the first rule of its first bucket names, and read-back reports that rule, with the outcome it reads, as no piece of the bucket's first plan rule."""
        site: dict[str, Any] = {}

        def mutate(font, plan):
            lookups = font["GSUB"].table.LookupList.Lookup
            _index, buckets = _settle_buckets(font, plan)
            glyph = sorted(buckets)[0]
            _followers, nested, rules = buckets[glyph][0]
            inner = _inner(lookups[rules[0].records[0][1]].SubTable[0])
            assert inner.mapping[glyph] != "qsPea"
            inner.mapping[glyph] = "qsPea"
            site.update(where=f"{glyph} bucket 0 (lookup {nested})")

        report = _corrupted_report(built, tmp_path, "retargeted-settle", mutate)
        assert not report["pass"]
        settled = _named(report, "settle:")
        assert settled[0].startswith(f"settle: {site['where']} font rule 0 is ")
        assert " -> qsPea, expected a piece of plan rule 0, " in settled[0]

    def test_dropping_a_guarded_formation_subtable(self, built, tmp_path):
        def mutate(font, plan):
            lookup = font["GSUB"].table.LookupList.Lookup[_stage_index(font, plan, "qs_formation_guarded")]
            lookup.SubTable = lookup.SubTable[:-1]
            lookup.SubTableCount = len(lookup.SubTable)

        report = _corrupted_report(built, tmp_path, "short-formation", mutate)
        assert not report["pass"]
        assert _named(report, "formation guarded:")

    def test_reordering_packed_settlement_rules(self, built, tmp_path):
        """First match wins, so a bucket that holds its planned rules in the wrong order shapes differently. The test reverses the rules of one input class in a packed subtable of a nested lookup, among them two with different outcomes, or else swaps two kept format-3 rules of one glyph with different outcomes. The font holds the same rules as the clean build and only their order is wrong, so read-back reports a run that does not reassemble into its plan rule. The packing could produce this corruption, and read-back's decompile through `per_glyph_buckets` is there to catch it."""

        def outcomes(rules):
            return {rule.SubstLookupRecord[0].LookupListIndex for rule in rules}

        def mutate(font, plan):
            lookups = font["GSUB"].table.LookupList.Lookup
            _index, buckets = _settle_buckets(font, plan)
            for nested in _nested_indices(buckets):
                subtables = lookups[nested].SubTable
                for subtable in subtables:
                    inner = _inner(subtable)
                    if inner.Format != 2:
                        continue
                    for class_set in inner.ChainSubClassSet or []:
                        if class_set is not None and len(outcomes(class_set.ChainSubClassRule)) > 1:
                            class_set.ChainSubClassRule.reverse()
                            return
                format3 = [index for index, subtable in enumerate(subtables) if _inner(subtable).Format == 3]
                for position, first in enumerate(format3):
                    for second in format3[position + 1 :]:
                        one, other = _inner(subtables[first]), _inner(subtables[second])
                        if set(one.InputCoverage[0].glyphs) & set(other.InputCoverage[0].glyphs) and (
                            len(outcomes([one, other])) > 1
                        ):
                            subtables[first], subtables[second] = subtables[second], subtables[first]
                            return
            pytest.fail(
                "the fixture's nested settlement lookups hold no two rules of one glyph with different outcomes"
            )

        report = _corrupted_report(built, tmp_path, "reordered-settle", mutate)
        font_path, plan, cursive, _copies = built
        assert not report["pass"]
        settled = _named(report, "settle:")
        assert settled and "of plan rule" in settled[0]
        clean = readback.verify_font(font_path, plan, cursive)
        assert report["checked"]["settle_font_rules"] == clean["checked"]["settle_font_rules"]

    @pytest.mark.parametrize(
        ("arrangement", "expected"),
        [
            ("consecutive", None),
            ("overlapping", "overlaps"),
            ("partial", "cover"),
            ("out of order", "cover"),
        ],
    )
    def test_split_pieces_reassemble_only_into_the_rule_they_partition(
        self, built, tmp_path, arrangement, expected
    ):
        """Read-back reassembles a plan rule from a run of consecutive font rules that lie inside it, miss each other, and cover it. The test rewrites the nested lookups of the settlement's dispatch as one format-3 subtable per rule and, in a bucket that holds its plan rules whole, splits one with a slot of two or more glyphs into the rest of that slot and one glyph of it. Consecutive pieces verify. Pieces that overlap, that leave a glyph of the slot uncovered, or whose second piece sits after the next planned rule are each a divergence."""
        site: dict[str, Any] = {}

        def mutate(font, plan):
            def split(sequences, buckets):
                found = _whole_rule_site(buckets, plan)
                rules = sequences[found.nested][found.glyph]
                rule, after = rules[found.index], rules[found.index + 1]
                members = getattr(rule, found.side)[found.slot]
                single = frozenset({min(members)})
                rest, alone = _with_slot(rule, found.side, found.slot, members - single), _with_slot(
                    rule, found.side, found.slot, single
                )
                pieces = {
                    "consecutive": [rest, alone, after],
                    "overlapping": [rest, rule, after],
                    "partial": [rest, after],
                    "out of order": [rest, after, alone],
                }[arrangement]
                rules[found.index : found.index + 2] = pieces
                site.update(
                    where=found.where,
                    index=found.index,
                    contexts=math.prod(len(member) for member in rule.backtrack + rule.lookahead),
                    remaining=math.prod(len(member) for member in rest.backtrack + rest.lookahead),
                )

            outer = font["GSUB"].table.LookupList.Lookup[_stage_index(font, plan, "qs_settle")]
            formats = [_inner(subtable).Format for subtable in outer.SubTable]
            site.update(outer_format2=formats.count(2), outer_format3=formats.count(3))
            _rewrite_settlement(font, plan, split)

        report = _corrupted_report(built, tmp_path, f"split-{arrangement.replace(' ', '-')}", mutate)
        _font_path, plan, _cursive, _copies = built
        where, index = site["where"], site["index"]
        settled = _named(report, "settle:")
        if expected is None:
            assert report["divergences"] == []
            assert report["checked"]["settle_rules"] == plan.rule_count
            assert report["checked"]["settle_subtable_formats"] == {
                "format2": site["outer_format2"],
                "format3": site["outer_format3"] + report["checked"]["settle_font_rules"],
            }
            return
        assert not report["pass"]
        if expected == "overlaps":
            assert settled[0].startswith(
                f"settle: {where} font rule {index + 1} overlaps font rule {index}, both pieces of plan rule {index}, "
            )
        else:
            assert settled[0].startswith(
                f"settle: {where} font rule {index} covers {site['remaining']:,} of the {site['contexts']:,} contexts of plan rule {index}, "
            )

    def test_a_piece_that_drops_zwnj_from_a_nearer_slot_does_not_reassemble(self):
        """HarfBuzz skips a ZWNJ that a context slot does not hold, so a piece without `uni200C` in a slot where its plan rule holds it, short of the farthest on its side, can match a buffer the plan rule does not, though the pieces partition its glyph tuples. Without it in the farthest slot it cannot."""
        zwnj_or_b, wide = frozenset({"B", "uni200C"}), frozenset({"B", "C", "uni200C"})
        rest, after = frozenset({"C"}), frozenset({"D"})

        count, problem = readback._reassemble(
            "A",
            [((), (zwnj_or_b, wide, after), "A.alt1")],
            [((), (zwnj_or_b, rest, after), "A.alt1"), ((), (zwnj_or_b, zwnj_or_b, after), "A.alt1")],
        )

        assert count == 2
        assert problem is not None and problem.startswith("A font rule 0, a piece of plan rule 0, ")
        assert "lacks uni200C in its lookahead slot 2 of 3" in problem
        assert readback._reassemble(
            "A",
            [((), (zwnj_or_b, wide), "A.alt1")],
            [((), (zwnj_or_b, rest), "A.alt1"), ((), (zwnj_or_b, zwnj_or_b), "A.alt1")],
        ) == (1, None)

    def test_the_outer_lookup_rewritten_one_rule_a_bucket_verifies(self, built, tmp_path):
        """The outer-lookup corruptions below start from the outer lookup rewritten as one format-3 rule for each bucket (`_rewrite_outer`), so that rewrite must verify on its own, as must a bucket's outer rule cut into two consecutive rules that name its nested lookup, which read-back joins as the pieces of one refined rule. The test cuts in two each glyph's first outer rule that has several followers and checks that the report counts what the clean build's does."""
        cuts: list[str] = []

        def mutate(font, plan):
            def cut(sequences):
                for glyph, rules in sequences.items():
                    first = rules[0]
                    if not first.lookahead or len(first.lookahead[0]) < 2:
                        continue
                    followers = first.lookahead[0]
                    one = frozenset({min(followers)})
                    rules[0:1] = [
                        dataclasses.replace(first, lookahead=(followers - one,)),
                        dataclasses.replace(first, lookahead=(one,)),
                    ]
                    cuts.append(glyph)

            _rewrite_outer(font, plan, cut)

        report = _corrupted_report(built, tmp_path, "outer-format3", mutate)
        font_path, plan, cursive, _copies = built
        assert cuts
        assert report["divergences"] == []
        clean = readback.verify_font(font_path, plan, cursive)["checked"]
        for figure in (
            "settle_rules",
            "settle_input_glyphs",
            "settle_font_rules",
            "settle_bucketed_rules",
            "settle_nested_lookups",
        ):
            assert report["checked"][figure] == clean[figure]

    def test_two_buckets_of_a_glyph_that_share_a_follower(self, built, tmp_path):
        """A glyph's buckets must have disjoint follower sets. A shaper takes the first outer rule whose set holds the follower, so a follower in two buckets never reaches the second one's rules, and the font does not say which bucket holds the rules it allows. The test adds the followers of a glyph's second outer rule to its third."""
        site: dict[str, Any] = {}

        def mutate(font, plan):
            def overlap(sequences):
                glyph = next(
                    glyph
                    for glyph in sorted(sequences)
                    if sum(bool(rule.lookahead) for rule in sequences[glyph]) > 2
                )
                rules = sequences[glyph]
                shared = rules[1].lookahead[0]
                rules[2] = dataclasses.replace(rules[2], lookahead=(rules[2].lookahead[0] | shared,))
                site.update(where=_outer_where(glyph, 2, rules[2]), shared=sorted(shared))

            _rewrite_outer(font, plan, overlap)

        report = _corrupted_report(built, tmp_path, "overlapping-buckets", mutate)
        assert not report["pass"]
        assert _named(
            report, f"settle: {site['where']} dispatches on {site['shared']}, which an earlier bucket holds"
        )

    def test_a_bucket_missing_a_rule_its_followers_allow(self, built, tmp_path):
        """A bucket must hold every plan rule its followers allow: a rule left out of it never fires before those followers, and the glyph settles by a later rule there instead. The test drops a whole rule from a bucket that holds its plan rules unsplit. Read-back names the bucket and confirms none of that glyph's plan rules, so the one other line of the report counts the plan rules of the other glyphs as confirmed."""
        site: dict[str, Any] = {}

        def mutate(font, plan):
            def drop(sequences, buckets):
                found = _whole_rule_site(buckets, plan)
                del sequences[found.nested][found.glyph][found.index]
                site.update(vars(found))

            _rewrite_settlement(font, plan, drop)

        report = _corrupted_report(built, tmp_path, "bucket-missing-rule", mutate)
        _font_path, plan, _cursive, _copies = built
        assert not report["pass"]
        settled = _named(report, "settle:")
        assert settled[0].startswith(f"settle: {site['where']} font rule {site['index']} is ")
        assert f", expected a piece of plan rule {site['index']}, " in settled[0]
        confirmed = plan.rule_count - len(_glyph_rules(plan, site["glyph"]))
        assert 0 < confirmed < plan.rule_count
        assert report["divergences"] == [
            settled[0],
            f"settle: {confirmed} plan rules confirmed in the font, expected the plan's {plan.rule_count}",
        ]
        assert report["checked"]["settle_rules"] == confirmed

    def test_a_bucket_holding_its_rules_out_of_the_plans_order(self, built, tmp_path):
        """First match wins in a bucket as in the plan, so a bucket must hold its rules in the plan's order: two rules swapped make the later one fire first where both match. The test swaps two whole rules of a bucket that holds its plan rules unsplit."""
        site: dict[str, Any] = {}

        def mutate(font, plan):
            def swap(sequences, buckets):
                found = _whole_rule_site(buckets, plan)
                rules = sequences[found.nested][found.glyph]
                rules[found.index], rules[found.index + 1] = rules[found.index + 1], rules[found.index]
                site.update(vars(found))

            _rewrite_settlement(font, plan, swap)

        report = _corrupted_report(built, tmp_path, "bucket-out-of-order", mutate)
        assert not report["pass"]
        settled = _named(report, "settle:")
        assert settled[0].startswith(f"settle: {site['where']} font rule {site['index']} is ")
        assert f", expected a piece of plan rule {site['index']}, " in settled[0]

    def test_a_follower_moved_to_a_bucket_whose_followers_allow_other_rules(self, built, tmp_path):
        """Every follower of a bucket must allow the same plan rules, since the bucket's nested lookup holds one rule list for all of them: a follower moved to a bucket that holds another follower's list settles the glyph by rules the plan does not give it there. The test moves one follower of an outer rule with several to the outer rule before it."""
        site: dict[str, Any] = {}

        def mutate(font, plan):
            def move(sequences):
                glyph, position = next(
                    (glyph, position)
                    for glyph in sorted(sequences)
                    for position, rule in enumerate(sequences[glyph])
                    if position and rule.lookahead and len(rule.lookahead[0]) > 1
                )
                rules = sequences[glyph]
                moved = max(rules[position].lookahead[0])
                rules[position] = dataclasses.replace(
                    rules[position], lookahead=(rules[position].lookahead[0] - {moved},)
                )
                before = rules[position - 1]
                rules[position - 1] = dataclasses.replace(before, lookahead=(before.lookahead[0] | {moved},))
                site.update(
                    where=_outer_where(glyph, position - 1, before),
                    followers=sorted(rules[position - 1].lookahead[0]),
                )

            _rewrite_outer(font, plan, move)

        report = _corrupted_report(built, tmp_path, "moved-follower", mutate)
        assert not report["pass"]
        assert _named(
            report,
            f"settle: {site['where']} dispatches on {site['followers']}, which do not allow the same plan rules",
        )

    def test_a_follower_the_plan_names_with_no_bucket(self, built, tmp_path):
        """A follower that a plan rule's first lookahead slot names must have a bucket. Without one, the glyph before it reaches only the rules with no lookahead, through the outer rule that serves the end of the text. The test drops one follower from an outer rule with several, past the glyph's first, which holds `uni200C`."""
        site: dict[str, Any] = {}

        def mutate(font, plan):
            def drop(sequences):
                glyph, position = next(
                    (glyph, position)
                    for glyph in sorted(sequences)
                    for position, rule in enumerate(sequences[glyph])
                    if position and rule.lookahead and len(rule.lookahead[0]) > 1
                )
                rule = sequences[glyph][position]
                dropped = max(rule.lookahead[0])
                sequences[glyph][position] = dataclasses.replace(
                    rule, lookahead=(rule.lookahead[0] - {dropped},)
                )
                site.update(glyph=glyph, dropped=dropped)

            _rewrite_outer(font, plan, drop)

        report = _corrupted_report(built, tmp_path, "unbucketed-follower", mutate)
        assert not report["pass"]
        assert _named(
            report,
            f"settle: {site['glyph']} has no bucket for ['{site['dropped']}'], which its plan rules' first lookahead slots name",
        )

    def test_a_follower_no_plan_rule_names_in_a_bucket(self, built, tmp_path):
        """A follower that no plan rule's first lookahead slot names allows only the rules with no lookahead, so a bucket that dispatches on it hands the glyph before it rules the plan does not give it there. The test adds such a glyph, another settlement input, to a glyph's second outer rule."""
        site: dict[str, Any] = {}

        def mutate(font, plan):
            def add(sequences):
                glyph = sorted(sequences)[0]
                named = {
                    follower
                    for rule in plan.settle_rules
                    if rule.input_glyph == glyph and rule.lookahead
                    for follower in rule.lookahead[0]
                }
                stray = min(set(sequences) - named)
                rules = sequences[glyph]
                rules[1] = dataclasses.replace(rules[1], lookahead=(rules[1].lookahead[0] | {stray},))
                site.update(where=_outer_where(glyph, 1, rules[1]), stray=stray)

            _rewrite_outer(font, plan, add)

        report = _corrupted_report(built, tmp_path, "unnamed-follower", mutate)
        assert not report["pass"]
        assert _named(
            report,
            f"settle: {site['where']} dispatches on ['{site['stray']}'], which no plan rule's first lookahead slot names",
        )

    def test_the_bucket_that_holds_zwnj_after_another(self, built, tmp_path):
        """HarfBuzz skips a ZWNJ that a context slot does not hold, so an outer rule tried before the one whose followers hold `uni200C` can read past a ZWNJ after the input and send the glyph to the bucket of the glyph beyond it (the `pack_gsub` module docstring), which can hold rules that do not match through a ZWNJ. The test swaps a glyph's first two outer rules."""
        site: dict[str, Any] = {}

        def mutate(font, plan):
            def swap(sequences):
                glyph = next(
                    glyph
                    for glyph in sorted(sequences)
                    if sequences[glyph][0].lookahead
                    and "uni200C" in sequences[glyph][0].lookahead[0]
                    and sequences[glyph][1].lookahead
                )
                rules = sequences[glyph]
                rules[0], rules[1] = rules[1], rules[0]
                site.update(where=_outer_where(glyph, 1, rules[1]))

            _rewrite_outer(font, plan, swap)

        report = _corrupted_report(built, tmp_path, "zwnj-bucket-second", mutate)
        assert not report["pass"]
        assert _named(
            report, f"settle: {site['where']} holds uni200C and is not the glyph's first outer rule"
        )

    def test_the_outer_rule_with_no_lookahead_before_another(self, built, tmp_path):
        """The outer rule with no lookahead matches whatever follows the glyph, so no outer rule after it is ever tried, and it must be the glyph's last. The test swaps a glyph's last two outer rules."""
        site: dict[str, Any] = {}

        def mutate(font, plan):
            def swap(sequences):
                glyph = next(
                    glyph
                    for glyph in sorted(sequences)
                    if len(sequences[glyph]) > 1 and not sequences[glyph][-1].lookahead
                )
                rules = sequences[glyph]
                rules[-2], rules[-1] = rules[-1], rules[-2]
                site.update(where=_outer_where(glyph, len(rules) - 2, rules[-2]))

            _rewrite_outer(font, plan, swap)

        report = _corrupted_report(built, tmp_path, "bare-bucket-early", mutate)
        assert not report["pass"]
        assert _named(
            report, f"settle: {site['where']} has no lookahead and is not the glyph's last outer rule"
        )

    def test_no_outer_rule_with_no_lookahead_where_the_plan_has_rules_with_none(self, built, tmp_path):
        """The outer rule with no lookahead serves the end of the text and every follower no plan rule names, so a glyph with plan rules that have no lookahead must have one, or those rules never fire there. The test drops a glyph's last outer rule, the one with no lookahead."""
        site: dict[str, Any] = {}

        def mutate(font, plan):
            def drop(sequences):
                glyph = next(glyph for glyph in sorted(sequences) if not sequences[glyph][-1].lookahead)
                del sequences[glyph][-1]
                bare = sum(
                    1 for rule in plan.settle_rules if rule.input_glyph == glyph and not rule.lookahead
                )
                site.update(glyph=glyph, bare=bare)

            _rewrite_outer(font, plan, drop)

        report = _corrupted_report(built, tmp_path, "no-bare-bucket", mutate)
        assert not report["pass"]
        assert _named(
            report,
            f"settle: {site['glyph']} has no outer rule without lookahead for its {site['bare']} plan rules with none",
        )

    def test_one_nested_lookup_named_by_two_outer_rules_of_a_glyph(self, built, tmp_path):
        """A nested lookup holds one bucket of each glyph that reaches it, so two outer rules of one glyph that name it reach the same rules, and the bucket one of them stands for is missing. The test points a glyph's fourth outer rule at the nested lookup its second names; read-back joins only consecutive outer rules that name one nested lookup, as the pieces of one refined rule."""
        site: dict[str, Any] = {}

        def mutate(font, plan):
            def repoint(sequences):
                glyph = next(
                    glyph
                    for glyph in sorted(sequences)
                    if sum(bool(rule.lookahead) for rule in sequences[glyph]) > 3
                )
                rules = sequences[glyph]
                rules[3] = dataclasses.replace(rules[3], records=rules[1].records)
                site.update(where=_outer_where(glyph, 3, rules[3]))

            _rewrite_outer(font, plan, repoint)

        report = _corrupted_report(built, tmp_path, "nested-named-twice", mutate)
        assert not report["pass"]
        assert _named(
            report, f"settle: {site['where']} is a nested lookup an earlier outer rule of the glyph names"
        )

    @pytest.mark.parametrize(
        "shape", ["a backtrack", "two records", "two lookahead slots", "a single substitution"]
    )
    def test_an_outer_rule_that_is_not_a_dispatch(self, built, tmp_path, shape):
        """Each outer rule must read only the glyph after the input and name one nested lookup at sequence index 0, or read-back cannot tell which rules a follower reaches. An outer rule with a backtrack, a second record, a second lookahead slot, or a record that names a single substitution where a nested lookup belongs is reported as a lookup that does not decompile as a dispatch."""
        site: dict[str, Any] = {}

        def mutate(font, plan):
            outcome = _stage_index(font, plan, "qs_settle") - 1

            def reshape(sequences):
                glyph = sorted(sequences)[0]
                rule = sequences[glyph][0]
                sequences[glyph][0] = {
                    "a backtrack": dataclasses.replace(rule, backtrack=(frozenset({glyph}),)),
                    "two records": dataclasses.replace(rule, records=rule.records * 2),
                    "two lookahead slots": dataclasses.replace(rule, lookahead=rule.lookahead * 2),
                    "a single substitution": dataclasses.replace(rule, records=((0, outcome),)),
                }[shape]
                site.update(glyph=glyph, outcome=outcome)

            _rewrite_outer(font, plan, reshape)

        report = _corrupted_report(built, tmp_path, f"not-a-dispatch-{shape.replace(' ', '-')}", mutate)
        assert not report["pass"]
        problem = (
            f"an outer rule names lookup {site['outcome']}, which is no nested lookup"
            if shape == "a single substitution"
            else "an outer rule is not a dispatch on the glyph after the input"
        )
        assert _named(report, "settle:") == [
            f"settle: the lookup does not decompile as a dispatch — {site['glyph']}: {problem}"
        ]

    @pytest.mark.parametrize("feature", ["ss02", "ccmp"])
    def test_a_nested_lookup_a_feature_registers(self, built, tmp_path, feature):
        """A nested lookup holds only the rules its buckets' followers allow, so it may be applied only through the outer rules that dispatch on those followers. A feature that registers it applies it at every glyph whatever follows, after the settlement has run. The test registers the first nested lookup under a stylistic set beside that set's own lookup, which the feature list's count of the set's lookups reports before the stage checks run, and under a `ccmp` feature, whose lookups the feature list does not count, so the settlement stage reports it."""
        site: dict[str, Any] = {}

        def mutate(font, plan):
            _index, buckets = _settle_buckets(font, plan)
            nested = _nested_indices(buckets)[0]
            table = font["GSUB"].table
            records = table.FeatureList.FeatureRecord
            if feature == "ccmp":
                ot = pack_gsub._ot()
                record = ot.FeatureRecord()
                record.FeatureTag = "ccmp"
                record.Feature = ot.Feature()
                record.Feature.FeatureParams = None
                record.Feature.LookupListIndex = []
                records.append(record)
                records.sort(key=lambda record: record.FeatureTag)
                table.FeatureList.FeatureCount = len(records)
                for script in table.ScriptList.ScriptRecord:
                    script.Script.DefaultLangSys.FeatureIndex = list(range(len(records)))
                    script.Script.DefaultLangSys.FeatureCount = len(records)
            registered = _feature_record(font, "GSUB", feature).Feature
            registered.LookupListIndex.append(nested)
            registered.LookupCount = len(registered.LookupListIndex)
            site.update(nested=nested, lookups=list(registered.LookupListIndex))

        report = _corrupted_report(built, tmp_path, f"registered-nested-{feature}", mutate)
        assert not report["pass"]
        if feature == "ss02":
            assert _named(
                report, f"feature list: ss02 carries lookups {site['lookups']}, expected exactly one"
            )
        else:
            assert _named(
                report,
                f"settle: feature ccmp registers the nested lookups [{site['nested']}], which only the outer lookup may reach",
            )

    def test_a_nested_lookup_another_lookups_rule_names(self, built, tmp_path):
        """A nested lookup belongs to the outer lookup alone: a rule of another lookup that names it applies a bucket's rules wherever that rule matches, whatever follows the glyph. The test adds a record that names a nested lookup to the namer dot lookup's first rule."""
        site: dict[str, Any] = {}

        def mutate(font, plan):
            _index, buckets = _settle_buckets(font, plan)
            nested = _nested_indices(buckets)[0]
            namer = _stage_index(font, plan, "qs_namer_dot_word_start")
            subtable = _inner(font["GSUB"].table.LookupList.Lookup[namer].SubTable[0])
            record = pack_gsub._ot().SubstLookupRecord()
            record.SequenceIndex = 0
            record.LookupListIndex = nested
            subtable.SubstLookupRecord.append(record)
            subtable.SubstCount = len(subtable.SubstLookupRecord)
            site.update(namer=namer, nested=nested)

        report = _corrupted_report(built, tmp_path, "shared-nested", mutate)
        assert not report["pass"]
        assert _named(
            report,
            f"settle: lookup {site['namer']} names the nested lookups [{site['nested']}], which belong to the outer lookup alone",
        )

    def test_a_nested_lookup_holding_rules_for_a_glyph_its_outer_rules_do_not_name(self, built, tmp_path):
        """A nested lookup must hold rules only for the glyphs whose outer rules name it: rules for another glyph are never reached through the dispatch and stand for no bucket, so they are dead or a bucket the packing put in the wrong lookup. The test copies a glyph's first bucket into a nested lookup that none of its outer rules name."""
        site: dict[str, Any] = {}

        def mutate(font, plan):
            def stray(sequences, buckets):
                glyph = min(buckets, key=lambda glyph: (len(buckets[glyph]), glyph))
                named = {nested for _followers, nested, _rules in buckets[glyph]}
                target = max(set(sequences) - named)
                sequences[target][glyph] = list(buckets[glyph][0][2])
                site.update(glyph=glyph, target=target)

            _rewrite_settlement(font, plan, stray)

        report = _corrupted_report(built, tmp_path, "stray-nested-rules", mutate)
        assert not report["pass"]
        assert _named(
            report,
            f"settle: nested lookup {site['target']} holds rules for ['{site['glyph']}'], which no outer rule of theirs names",
        )

    def test_a_nested_lookup_no_outer_rule_names(self, built, tmp_path):
        """Every lookup must be reached from a feature, a nested one through the outer lookup's rules, so a nested lookup that no outer rule names is reported with every other lookup that nothing reaches. The test appends a copy of a nested lookup to the LookupList."""
        from copy import deepcopy

        site: dict[str, Any] = {}

        def mutate(font, plan):
            _index, buckets = _settle_buckets(font, plan)
            lookup_list = font["GSUB"].table.LookupList
            lookup_list.Lookup.append(deepcopy(lookup_list.Lookup[_nested_indices(buckets)[-1]]))
            lookup_list.LookupCount = len(lookup_list.Lookup)
            site.update(orphan=len(lookup_list.Lookup) - 1)

        report = _corrupted_report(built, tmp_path, "orphan-nested", mutate)
        assert not report["pass"]
        assert _named(report, f"foreign lookups: GSUB lookups [{site['orphan']}] are reached by no feature")

    def test_a_nested_rule_retargeted_to_another_outcome(self, built, tmp_path):
        """A nested rule's record names the single substitution that gives its outcome, so a record that names another outcome lookup settles the glyph as some other plan rule does. The test points a whole rule of a bucket at another outcome lookup that maps the glyph to a different outcome."""
        site: dict[str, Any] = {}

        def mutate(font, plan):
            lookups = font["GSUB"].table.LookupList.Lookup

            def retarget(sequences, buckets):
                found = _whole_rule_site(buckets, plan)
                rules = sequences[found.nested][found.glyph]
                rule = rules[found.index]
                current = (readback._single_mapping(lookups[rule.records[0][1]]) or {})[found.glyph]
                outcomes = sorted(
                    {
                        nested_rule.records[0][1]
                        for glyph_buckets in buckets.values()
                        for _followers, _nested, nested_rules in glyph_buckets
                        for nested_rule in nested_rules
                    }
                )
                other, outcome = next(
                    (index, mapping[found.glyph])
                    for index in outcomes
                    for mapping in [readback._single_mapping(lookups[index]) or {}]
                    if mapping.get(found.glyph, current) != current
                )
                rules[found.index] = dataclasses.replace(rule, records=((0, other),))
                site.update(vars(found), outcome=outcome)

            _rewrite_settlement(font, plan, retarget)

        report = _corrupted_report(built, tmp_path, "retargeted-nested-rule", mutate)
        assert not report["pass"]
        settled = _named(report, "settle:")
        assert settled[0].startswith(f"settle: {site['where']} font rule {site['index']} is ")
        assert f" -> {site['outcome']}, expected a piece of plan rule {site['index']}, " in settled[0]

    def test_a_nested_rule_whose_input_is_widened_to_two_glyphs(self, built, tmp_path):
        """Each nested rule's input is the one glyph whose bucket holds it, so a rule that also matches another glyph applies one glyph's bucket to the other wherever that glyph's outer rules reach the nested lookup. The test widens a whole rule's input to another glyph whose outer rules name the same nested lookup."""
        site: dict[str, Any] = {}

        def mutate(font, plan):
            def widen(sequences, buckets):
                found = _whole_rule_site(buckets, plan)
                other = min(set(sequences[found.nested]) - {found.glyph})
                rules = sequences[found.nested][found.glyph]
                rules[found.index] = dataclasses.replace(
                    rules[found.index], input=frozenset({found.glyph, other})
                )
                site.update(vars(found), widened=sorted({found.glyph, other}))

            _rewrite_settlement(font, plan, widen)

        report = _corrupted_report(built, tmp_path, "widened-nested-input", mutate)
        assert not report["pass"]
        assert _named(
            report,
            f"settle: {site['where']} rule {site['index']} matches the input class {site['widened']}, expected the single glyph",
        )

    @pytest.mark.parametrize("records", ["two records", "no record", "a record at sequence index 1"])
    def test_a_nested_rule_that_does_not_carry_one_record_at_sequence_index_0(self, built, tmp_path, records):
        """A nested rule settles its input glyph through one record at sequence index 0. A rule with a second record substitutes the settled glyph again, one with no record settles nothing, and one whose record names a later sequence index substitutes no glyph of its one input slot, which the boundary-glyph stage reports too. Read-back names the records the rule carries and reads no outcome from it, so the rule is also no piece of its plan rule. The test changes the records of a whole rule of a bucket."""
        site: dict[str, Any] = {}

        def mutate(font, plan):
            def carry(sequences, buckets):
                found = _whole_rule_site(buckets, plan)
                rules = sequences[found.nested][found.glyph]
                (record,) = rules[found.index].records
                carried = {
                    "two records": (record, record),
                    "no record": (),
                    "a record at sequence index 1": ((1, record[1]),),
                }[records]
                rules[found.index] = dataclasses.replace(rules[found.index], records=carried)
                site.update(vars(found), carried=list(carried))

            _rewrite_settlement(font, plan, carry)

        report = _corrupted_report(built, tmp_path, f"nested-records-{records.replace(' ', '-')}", mutate)
        where, index = site["where"], site["index"]
        settled = _named(report, "settle:")
        assert settled[0] == (
            f"settle: {where} rule {index} carries substitutions {site['carried']}, expected one at sequence index 0"
        )
        assert settled[1].startswith(f"settle: {where} font rule {index} is ")
        assert f" -> None, expected a piece of plan rule {index}, " in settled[1]
        past = [line for line in report["divergences"] if line not in settled]
        if records == "a record at sequence index 1":
            assert len(past) == 1 and past[0].startswith(f"boundary glyphs: lookup {site['nested']} row ")
            assert past[0].endswith(" substitutes sequence index 1 past its 1 input slots")
        else:
            assert past == []

    @pytest.mark.parametrize(
        "named", ["a ligature lookup", "a single substitution without the glyph", "no lookup of the list"]
    )
    def test_a_nested_rule_whose_record_names_no_substitution_of_its_glyph(self, built, tmp_path, named):
        """A nested rule's outcome is what the single substitution its record names maps the input glyph to, so a record that names a lookup of another kind, a single substitution that does not map the glyph, or an index past the end of the LookupList gives the rule no outcome. Read-back reports the lookup as substituting nothing for the glyph and does not raise. The test repoints the record of a whole rule of a bucket at the plain formation lookup, at the first single substitution that lacks the glyph, or one past the last lookup."""
        site: dict[str, Any] = {}

        def mutate(font, plan):
            lookups = font["GSUB"].table.LookupList.Lookup

            def repoint(sequences, buckets):
                found = _whole_rule_site(buckets, plan)
                other = {
                    "a ligature lookup": _stage_index(font, plan, "qs_formation"),
                    "a single substitution without the glyph": next(
                        index
                        for index, lookup in enumerate(lookups)
                        if lookup.LookupType == 1
                        and all(found.glyph not in subtable.mapping for subtable in lookup.SubTable)
                    ),
                    "no lookup of the list": len(lookups),
                }[named]
                rules = sequences[found.nested][found.glyph]
                rules[found.index] = dataclasses.replace(rules[found.index], records=((0, other),))
                site.update(vars(found), other=other)

            _rewrite_settlement(font, plan, repoint)

        report = _corrupted_report(built, tmp_path, f"nested-names-{named.replace(' ', '-')}", mutate)
        where, index = site["where"], site["index"]
        settled = _named(report, "settle:")
        assert settled[0] == (
            f"settle: {where} rule {index} resolves through lookup {site['other']}, which substitutes nothing for {site['glyph']}"
        )
        assert settled[1].startswith(f"settle: {where} font rule {index} is ")
        assert f" -> None, expected a piece of plan rule {index}, " in settled[1]
        assert report["divergences"] == settled

    @pytest.mark.parametrize("lookup", ["the outer lookup", "a nested lookup"])
    @pytest.mark.parametrize(
        ("shape", "problem"),
        [
            ("a second input slot in format 3", "format-3 rule has 2 input slots, expected one"),
            ("no input slot in format 3", "format-3 rule has 0 input slots, expected one"),
            ("a second input slot in format 2", "format-2 rule has 2 input slots, expected one"),
        ],
    )
    def test_a_rule_without_exactly_one_input_slot(self, built, tmp_path, lookup, shape, problem):
        """Read-back reads a rule of the dispatch as a backtrack, one input set and a lookahead. A second input slot reads the glyph after the input as a lookahead slot does, so a reader that ignored it would take the rule to match whatever follows the input, and a rule with no input slot has no input glyph to be read for. `pack_gsub` raises `PackError` for either, in the outer lookup or a nested one, and read-back reports a settlement lookup that does not decompile as a dispatch and does not raise. The test moves the first lookahead slot of a format-3 rule into its input; empties a format-3 rule's input, which the boundary-glyph stage reports too, since the rule's record then names no input slot; or gives a packed format-2 rule a second input class."""
        site: dict[str, Any] = {}

        def mutate(font, plan):
            lookups = font["GSUB"].table.LookupList.Lookup
            index, buckets = _settle_buckets(font, plan)
            target = index if lookup == "the outer lookup" else _nested_indices(buckets)[0]
            site.update(target=target)
            if shape.endswith("format 2"):
                inner = next(inner for inner in map(_inner, lookups[target].SubTable) if inner.Format == 2)
                class_set = next(class_set for class_set in inner.ChainSubClassSet if class_set is not None)
                rule = class_set.ChainSubClassRule[0]
                rule.Input = [min(inner.InputClassDef.classDefs.values())]
                rule.InputGlyphCount = 2
                return
            if lookup == "the outer lookup":
                _rewrite_outer(font, plan, lambda sequences: None)
            else:
                _rewrite_settlement(font, plan, lambda sequences, buckets: None)
            row, inner = next(
                (row, inner)
                for row, inner in enumerate(map(_inner, lookups[target].SubTable))
                if inner.LookAheadCoverage
            )
            if shape.startswith("a second"):
                inner.InputCoverage.append(inner.LookAheadCoverage.pop(0))
                inner.LookAheadGlyphCount = len(inner.LookAheadCoverage)
            else:
                inner.InputCoverage = []
            inner.InputGlyphCount = len(inner.InputCoverage)
            site.update(row=row)

        name = f"input-slots-{lookup}-{shape}".replace(" ", "-")
        report = _corrupted_report(built, tmp_path, name, mutate)
        unslotted = (
            [
                f"boundary glyphs: lookup {site['target']} row {site['row']} substitutes sequence index 0 past its 0 input slots"
            ]
            if shape.startswith("no input")
            else []
        )
        assert report["divergences"] == unslotted + [
            f"settle: the lookup does not decompile as a dispatch — {problem}"
        ]

    def test_an_outer_rule_for_a_glyph_the_plan_does_not_settle(self, built, tmp_path):
        """A glyph's outer rule with no lookahead is present exactly when the plan has a rule with none for the glyph, so an outer rule for a glyph the plan gives no settlement rule is reported, though the nested lookup it names holds nothing for that glyph. The test adds an outer rule with no lookahead for the namer dot, which settlement leaves alone, and that one line is the whole report: every plan rule is still confirmed."""
        site: dict[str, Any] = {}

        def mutate(font, plan):
            def add(sequences):
                dot = plan.namer_dot_stage[0]
                assert dot not in sequences
                records = sequences[sorted(sequences)[0]][0].records
                sequences[dot] = [pack_gsub.LogicalRule((), frozenset({dot}), (), records)]
                site.update(where=_outer_where(dot, 0, sequences[dot][0]), dot=dot)

            _rewrite_outer(font, plan, add)

        report = _corrupted_report(built, tmp_path, "unplanned-outer-rule", mutate)
        _font_path, plan, _cursive, _copies = built
        assert report["divergences"] == [
            f"settle: {site['where']} has no lookahead, and the plan has no rule for {site['dot']} with none"
        ]
        assert report["checked"]["settle_rules"] == plan.rule_count

    def test_a_bucket_of_followers_no_plan_rule_names(self, built, tmp_path):
        """A glyph's follower sets together are the glyphs its plan rules' first lookahead slots name and no others, since the outer rule with no lookahead serves every other follower. A bucket of such a follower alone is reported even when its nested lookup holds the rules that follower allows, those with no lookahead. The test adds, before a glyph's last outer rule, one that dispatches on another settlement input that no plan rule of the glyph names, to the nested lookup the last rule names."""
        site: dict[str, Any] = {}

        def mutate(font, plan):
            def add(sequences):
                glyph = sorted(sequences)[0]
                named = set(_plan_buckets(plan)[glyph][0])
                stray = min(set(sequences) - named)
                rules = sequences[glyph]
                assert not rules[-1].lookahead
                rules.insert(len(rules) - 1, dataclasses.replace(rules[-1], lookahead=(frozenset({stray}),)))
                site.update(where=_outer_where(glyph, len(rules) - 2, rules[-2]), stray=stray, glyph=glyph)

            _rewrite_outer(font, plan, add)

        report = _corrupted_report(built, tmp_path, "unnamed-bucket", mutate)
        _font_path, plan, _cursive, _copies = built
        confirmed = plan.rule_count - len(_glyph_rules(plan, site["glyph"]))
        assert report["divergences"] == [
            f"settle: {site['where']} dispatches on ['{site['stray']}'], which no plan rule's first lookahead slot names",
            f"settle: {confirmed} plan rules confirmed in the font, expected the plan's {plan.rule_count}",
        ]

    def test_a_glyph_the_plan_settles_with_no_outer_rule(self, built, tmp_path):
        """A glyph the plan settles must be dispatched: with no outer rule none of its rules is reached, though the nested lookups still hold them. The test drops every outer rule of one glyph. Read-back reports every follower its plan rules name as lacking a bucket, confirms none of its plan rules, and reports each nested lookup those outer rules named as holding rules no outer rule of the glyph names."""
        site: dict[str, Any] = {}

        def mutate(font, plan):
            def drop(sequences):
                glyph = sorted(sequences)[0]
                site.update(glyph=glyph, nested=sorted(rule.records[0][1] for rule in sequences[glyph]))
                del sequences[glyph]

            _rewrite_outer(font, plan, drop)

        report = _corrupted_report(built, tmp_path, "undispatched-glyph", mutate)
        _font_path, plan, _cursive, _copies = built
        glyph = site["glyph"]
        followers = sorted(_plan_buckets(plan)[glyph][0])
        confirmed = plan.rule_count - len(_glyph_rules(plan, glyph))
        assert followers and len(site["nested"]) > 1
        assert report["divergences"] == [
            f"settle: {glyph} has no bucket for {followers}, which its plan rules' first lookahead slots name",
            f"settle: {confirmed} plan rules confirmed in the font, expected the plan's {plan.rule_count}",
            *(
                f"settle: nested lookup {nested} holds rules for ['{glyph}'], which no outer rule of theirs names"
                for nested in site["nested"]
            ),
        ]

    def test_a_glyph_whose_plan_rules_all_lack_a_lookahead_with_no_outer_rule(self):
        """A glyph whose plan rules all lack a lookahead names no follower, so with no outer rule at all it lacks only the outer rule with no lookahead, and that is what read-back reports. Every glyph of the fixture has a rule with a lookahead, so the test hands `_check_glyph_buckets` two plan rules with none and no bucket."""
        divergences: list[str] = []
        want = [((frozenset({"B"}),), (), "A.alt1"), ((), (), "A.alt2")]
        assert readback._check_glyph_buckets("settle", "A", want, [], [], divergences) == (
            "A has no outer rule without lookahead for its 2 plan rules with none",
            0,
            0,
        )
        assert divergences == []

    def test_read_back_names_ten_glyphs_whose_dispatch_diverges_and_counts_the_rest(self, built, tmp_path):
        """Read-back names the first ten input glyphs, in sorted order, whose dispatch diverges, and the count of plan rules it confirms accounts for the others. The test drops the outer rule with no lookahead from every glyph, more glyphs than ten, so no plan rule is confirmed."""

        def mutate(font, plan):
            def drop(sequences):
                for rules in sequences.values():
                    assert not rules[-1].lookahead
                    del rules[-1]

            _rewrite_outer(font, plan, drop)

        report = _corrupted_report(built, tmp_path, "no-bare-bucket-anywhere", mutate)
        _font_path, plan, _cursive, _copies = built
        bare = {glyph: len(rules) for glyph, (_allowed, rules) in _plan_buckets(plan).items()}
        assert len(bare) > 10 and all(bare.values())
        assert _named(report, "has no outer rule without lookahead") == [
            f"settle: {glyph} has no outer rule without lookahead for its {bare[glyph]} plan rules with none"
            for glyph in sorted(bare)[:10]
        ]
        assert f"settle: 0 plan rules confirmed in the font, expected the plan's {plan.rule_count}" in (
            report["divergences"]
        )
        assert report["checked"]["settle_rules"] == 0

    def test_a_headroom_under_the_floor_is_a_divergence(self, built, monkeypatch):
        """Raising the floor above the uint16 range makes a clean font fall under it, both in the subtable offsets and in the LookupList's offsets to its lookups. Each must be reported as one named divergence, not raised as an exception."""
        font_path, plan, cursive, _copies = built
        monkeypatch.setattr(readback, "SUBTABLE_OFFSET_HEADROOM_FLOOR", 65_536)
        report = readback.verify_font(font_path, plan, cursive)
        assert not report["pass"]
        breached = _named(report, "gsub budget:")
        assert len(breached) == 2 and all("65,536-byte floor" in line for line in breached)
        assert breached[0].startswith("gsub budget: subtable offset headroom ")
        assert breached[1].startswith("gsub budget: lookup offset headroom ")
        assert report["divergences"] == breached

    def test_a_lookup_offset_headroom_under_the_floor(self, built, tmp_path):
        """The LookupList reaches each lookup through a uint16 offset, and the dispatch appends its nested lookups to the LookupList, so read-back holds the room left under those offsets to the floor as it holds the subtable offsets. The test appends to the LookupList references to one of the settlement's outcome lookups until its own offset array passes `65,535 - SUBTABLE_OFFSET_HEADROOM_FLOOR` bytes; the serializer writes the lookup they share once, so only the array grows, and every lookup lies past it. No feature reaches the appended entries, which the report says under the foreign lookups."""
        floor = readback.SUBTABLE_OFFSET_HEADROOM_FLOOR

        def mutate(font, plan):
            lookup_list = font["GSUB"].table.LookupList
            outcome = lookup_list.Lookup[_stage_index(font, plan, "qs_settle") - 1]
            assert outcome.LookupType == 1
            appended = (65_535 - floor) // 2 + 1 - len(lookup_list.Lookup)
            lookup_list.Lookup = list(lookup_list.Lookup) + [outcome] * appended
            lookup_list.LookupCount = len(lookup_list.Lookup)

        report = _corrupted_report(built, tmp_path, "lookup-headroom", mutate)
        assert not report["pass"]
        headroom = report["checked"]["gsub_budget"]["lookuplist_offset_headroom"]
        assert headroom < floor
        assert report["checked"]["gsub_budget"]["subtable_offset_headroom"] >= floor
        assert _named(report, "gsub budget:") == [
            f"gsub budget: lookup offset headroom {headroom:,} bytes, under the 16,384-byte floor"
        ]

    def test_a_packed_group_over_the_ceiling_is_a_divergence(self, built, tmp_path):
        """A format-2 subtable of the settlement's outer lookup whose rule tables pass `GROUP_RULE_BYTES_CEILING` is reported under the gsub budget, naming the subtable and the lookup. The test pads one group of the outer lookup (`_pad_group`). The padding rules have several lookahead slots, so the settlement stage also reports an outer lookup that does not decompile as a dispatch, and the outer lookup's groups are the only ones measured."""
        grown: dict[str, int] = {}

        def mutate(font, plan):
            outer = _stage_index(font, plan, "qs_settle")
            index, size = _pad_group(font, font["GSUB"].table.LookupList.Lookup[outer])
            grown.update(lookup=outer, index=index, size=size)

        report = _corrupted_report(built, tmp_path, "oversize-group", mutate)
        assert not report["pass"]
        budget = report["checked"]["gsub_budget"]
        assert budget["largest_group_rule_bytes"] == grown["size"]
        assert budget["largest_group_lookup_index"] == grown["lookup"]
        assert budget["largest_group_subtable_index"] == grown["index"]
        assert _named(report, "gsub budget:") == [
            f"gsub budget: subtable {grown['index']} of settlement lookup {grown['lookup']} holds {grown['size']:,} bytes of format-2 rules, over the 49,151-byte ceiling"
        ]

    def test_a_packed_group_over_the_ceiling_in_a_nested_lookup(self, built, tmp_path):
        """The group ceiling holds in every nested lookup of the dispatch as in the outer lookup, since hb.repack cannot split a chained-context subtable of either, and the report names the nested lookup that holds the group. The test pads one group of the first nested lookup (`_pad_group`). The padding rules are pieces of no plan rule, which the settlement stage reports beside the group."""
        grown: dict[str, int] = {}

        def mutate(font, plan):
            _index, buckets = _settle_buckets(font, plan)
            nested = _nested_indices(buckets)[0]
            index, size = _pad_group(font, font["GSUB"].table.LookupList.Lookup[nested])
            grown.update(lookup=nested, index=index, size=size)

        report = _corrupted_report(built, tmp_path, "oversize-nested-group", mutate)
        assert not report["pass"]
        budget = report["checked"]["gsub_budget"]
        assert budget["largest_group_rule_bytes"] == grown["size"]
        assert budget["largest_group_lookup_index"] == grown["lookup"]
        assert budget["largest_group_subtable_index"] == grown["index"]
        assert _named(report, "gsub budget:") == [
            f"gsub budget: subtable {grown['index']} of settlement lookup {grown['lookup']} holds {grown['size']:,} bytes of format-2 rules, over the 49,151-byte ceiling"
        ]

    def test_the_report_counts_every_divergence_past_the_trimmed_list(self, built, monkeypatch):
        """When more divergences are found than `MAX_DIVERGENCES`, `divergences` holds the first ones and one line saying how many more, and `divergence_count` holds the total."""
        font_path, plan, cursive, _copies = built
        displaced = {
            y: {glyph: ((-1, -1), (-1, -1)) for glyph in registrations}
            for y, registrations in cursive.items()
        }
        monkeypatch.setattr(readback, "MAX_DIVERGENCES", 10_000)
        total = len(readback.verify_font(font_path, plan, displaced)["divergences"])
        assert total > 2
        monkeypatch.setattr(readback, "MAX_DIVERGENCES", 1)
        report = readback.verify_font(font_path, plan, displaced)
        assert report["divergence_count"] == total
        assert len(report["divergences"]) == 2
        assert report["divergences"][-1] == f"… and {total - 1} more"

    def test_a_single_substitution_of_the_zwnj(self, built, tmp_path):
        """An ss10 input substitution that substitutes the ZWNJ would replace a word boundary with a drawn letter. Read-back reports it without a shaping sweep."""

        def mutate(font, _plan):
            index = _feature_record(font, "GSUB", "ss10").Feature.LookupListIndex[0]
            _inner(font["GSUB"].table.LookupList.Lookup[index].SubTable[0]).mapping["uni200C"] = "qsPea"

        report = _corrupted_report(built, tmp_path, "zwnj-single-subst", mutate)
        assert not report["pass"]
        named = _named(report, "boundary glyphs:")
        assert named and any("uni200C" in line for line in named)

    @pytest.mark.parametrize("lookup", ["the outer lookup", "a nested lookup"])
    def test_a_settlement_input_class_admitting_space(self, built, tmp_path, lookup):
        """A packed rule of the settlement dispatch whose input class includes a space would match on a word boundary, where nothing may substitute: a nested rule substitutes there, and an outer rule applies a nested lookup there. The test classes the space with a populated input class of the outer lookup or of a nested one and adds it to the subtable's coverage, and every boundary line of the report names that lookup and the space."""
        site: dict[str, Any] = {}

        def mutate(font, plan):
            index, buckets = _settle_buckets(font, plan)
            target = index if lookup == "the outer lookup" else _nested_indices(buckets)[0]
            inner = next(
                candidate
                for candidate in map(_inner, font["GSUB"].table.LookupList.Lookup[target].SubTable)
                if candidate.Format == 2
            )
            populated = next(
                index
                for index, class_set in enumerate(inner.ChainSubClassSet)
                if index > 0 and class_set is not None
            )
            inner.InputClassDef.classDefs["space"] = populated
            inner.Coverage.glyphs = sorted(set(inner.Coverage.glyphs) | {"space"}, key=font.getGlyphID)
            site.update(target=target)

        report = _corrupted_report(built, tmp_path, f"space-in-input-of-{lookup.replace(' ', '-')}", mutate)
        assert not report["pass"]
        named = _named(report, "boundary glyphs:")
        assert named
        for line in named:
            assert line.startswith(f"boundary glyphs: lookup {site['target']} row ")
            assert line.endswith(" substitutes input slot 0, whose class admits ['space']")

    @pytest.mark.parametrize("lookup", ["the outer lookup", "a nested lookup"])
    def test_a_format2_class_zero_lead_admitting_the_zwnj(self, built, tmp_path, lookup):
        """Class 0 of a ClassDef is every glyph it does not name, so a format-2 rule set on class 0 can substitute a lead slot that admits the ZWNJ. The test copies rules onto class 0 of a subtable of the outer lookup or of a nested one and adds the ZWNJ to the subtable's coverage, and every boundary line of the report names that lookup and the ZWNJ. `uni200C` is absent from the InputClassDef, so it is in class 0."""
        site: dict[str, Any] = {}

        def mutate(font, plan):
            index, buckets = _settle_buckets(font, plan)
            target = index if lookup == "the outer lookup" else _nested_indices(buckets)[0]
            inner = next(
                candidate
                for candidate in map(_inner, font["GSUB"].table.LookupList.Lookup[target].SubTable)
                if candidate.Format == 2
            )
            assert "uni200C" not in inner.InputClassDef.classDefs
            populated = next(
                index
                for index, class_set in enumerate(inner.ChainSubClassSet)
                if index > 0 and class_set is not None
            )
            inner.ChainSubClassSet[0] = inner.ChainSubClassSet[populated]
            inner.Coverage.glyphs = sorted(set(inner.Coverage.glyphs) | {"uni200C"}, key=font.getGlyphID)
            site.update(target=target)

        report = _corrupted_report(built, tmp_path, f"class-zero-lead-of-{lookup.replace(' ', '-')}", mutate)
        assert not report["pass"]
        named = _named(report, "boundary glyphs:")
        assert named
        for line in named:
            assert line.startswith(f"boundary glyphs: lookup {site['target']} row ")
            assert line.endswith(" substitutes input slot 0, whose class admits ['uni200C']")

    def test_a_zwnj_with_an_advance(self, built, tmp_path):
        """The ZWNJ has to occupy no width, or every word boundary in the font moves the letters after it."""

        def mutate(font, _plan):
            font["hmtx"]["uni200C"] = (100, 0)

        report = _corrupted_report(built, tmp_path, "wide-zwnj", mutate)
        assert not report["pass"]
        named = _named(report, "boundary glyphs:")
        assert named and any("advance" in line for line in named)

    def test_an_inked_zwnj(self, built, tmp_path):
        """The ZWNJ has to draw nothing, or a word boundary shows up on the page as a letter."""

        def mutate(font, _plan):
            charstrings = font["CFF "].cff[0].CharStrings
            charstrings["uni200C"] = charstrings["qsPea"]

        report = _corrupted_report(built, tmp_path, "inked-zwnj", mutate)
        assert not report["pass"]
        named = _named(report, "boundary glyphs:")
        assert named and any("ink" in line for line in named)

    def test_dropping_the_ss10_feature(self, built, tmp_path):
        def mutate(font, _plan):
            table = font["GSUB"].table
            records = table.FeatureList.FeatureRecord
            index = [record.FeatureTag for record in records].index("ss10")
            del records[index]
            table.FeatureList.FeatureCount = len(records)
            for script in table.ScriptList.ScriptRecord:
                langsys = script.Script.DefaultLangSys
                langsys.FeatureIndex = [value for value in langsys.FeatureIndex if value != index]
                langsys.FeatureCount = len(langsys.FeatureIndex)

        report = _corrupted_report(built, tmp_path, "no-ss10", mutate)
        assert not report["pass"]
        assert _named(report, "feature list:")

    def test_a_letter_the_ss10_input_leaves_in_the_join_pipeline(self, built, tmp_path):
        """A cmap letter with no copy would still form, settle and attach under ss10. The isolation stage finds it from the cmap and the ss10 input substitution's mapping, independent of the plan."""

        def mutate(font, plan):
            stray = next(iter(plan.marker_lines["ss03"].values()))
            for table in font["cmap"].tables:
                table.cmap[0xE6FF] = stray

        report = _corrupted_report(built, tmp_path, "uncovered-letter", mutate)
        assert not report["pass"]
        named = _named(report, "isolation:")
        assert named and any("stay in the join pipeline" in line for line in named)

    def test_a_copy_with_a_cmap_entry(self, built, tmp_path):
        def mutate(font, plan):
            copy = next(iter(plan.ss10_input.values()))
            for table in font["cmap"].tables:
                table.cmap[0xE6FF] = copy

        report = _corrupted_report(built, tmp_path, "encoded-copy", mutate)
        assert not report["pass"]
        named = _named(report, "isolation:")
        assert named and any("cmap entries of their own" in line for line in named)

    def test_a_copy_in_a_formation_sequence(self, built, tmp_path):
        def mutate(font, plan):
            lookup = font["GSUB"].table.LookupList.Lookup[_stage_index(font, plan, "qs_formation")]
            subtable = _inner(lookup.SubTable[0])
            subtable.ligatures[plan.ss10_input["qsTea"]] = subtable.ligatures["qsTea"]

        report = _corrupted_report(built, tmp_path, "copy-forms", mutate)
        assert not report["pass"]
        named = _named(report, "isolation:")
        assert named and any("forms" in line and "names a copy" in line for line in named)

    def test_a_copy_in_a_marker_line(self, built, tmp_path):
        def mutate(font, plan):
            index = _feature_record(font, "GSUB", "ss03").Feature.LookupListIndex[0]
            mapping = _inner(font["GSUB"].table.LookupList.Lookup[index].SubTable[0]).mapping
            mapping[plan.ss10_input["qsTea"]] = next(iter(plan.marker_lines["ss03"].values()))

        report = _corrupted_report(built, tmp_path, "copy-marker", mutate)
        assert not report["pass"]
        named = _named(report, "isolation:")
        assert named and any("substitutes a copy" in line for line in named)

    def test_a_copy_in_the_zwnj_lock_class(self, built, tmp_path):
        def mutate(font, plan):
            lookup = font["GSUB"].table.LookupList.Lookup[_stage_index(font, plan, "qs_zwnj")]
            inner = next(
                candidate
                for candidate in (_inner(subtable) for subtable in lookup.SubTable)
                if candidate.Format == 3
            )
            glyphs = inner.InputCoverage[0].glyphs
            glyphs.append(plan.ss10_input["qsTea"])
            glyphs.sort(key=font.getGlyphID)

        report = _corrupted_report(built, tmp_path, "copy-zwnj-lock", mutate)
        assert not report["pass"]
        named = _named(report, "isolation:")
        assert named and any("input slot" in line and "admits a copy" in line for line in named)

    def test_a_copy_with_a_cursive_anchor(self, built, tmp_path):
        def mutate(font, plan):
            index = _feature_record(font, "GPOS", "curs").Feature.LookupListIndex[0]
            subtable = _inner(font["GPOS"].table.LookupList.Lookup[index].SubTable[0])
            copy = plan.ss10_input["qsTea"]
            subtable.Coverage.glyphs = sorted(set(subtable.Coverage.glyphs) | {copy}, key=font.getGlyphID)
            record = subtable.EntryExitRecord[0]
            subtable.EntryExitRecord.insert(subtable.Coverage.glyphs.index(copy), record)
            subtable.EntryExitCount = len(subtable.EntryExitRecord)

        report = _corrupted_report(built, tmp_path, "anchored-copy", mutate)
        assert not report["pass"]
        named = _named(report, "isolation:")
        assert named and any("cursive anchors on copies" in line for line in named)

    def test_moving_a_cursive_anchor(self, built, tmp_path):
        def mutate(font, _plan):
            index = _feature_record(font, "GPOS", "curs").Feature.LookupListIndex[0]
            subtable = _inner(font["GPOS"].table.LookupList.Lookup[index].SubTable[0])
            anchor = next(
                record.EntryAnchor for record in subtable.EntryExitRecord if record.EntryAnchor is not None
            )
            anchor.XCoordinate += 50

        report = _corrupted_report(built, tmp_path, "moved-anchor", mutate)
        assert not report["pass"]
        assert _named(report, "cursive y0:")

    def test_dropping_a_cursive_registration(self, built, tmp_path):
        def mutate(font, _plan):
            index = _feature_record(font, "GPOS", "curs").Feature.LookupListIndex[0]
            subtable = _inner(font["GPOS"].table.LookupList.Lookup[index].SubTable[0])
            del subtable.Coverage.glyphs[0]
            del subtable.EntryExitRecord[0]
            subtable.EntryExitCount = len(subtable.EntryExitRecord)

        report = _corrupted_report(built, tmp_path, "short-coverage", mutate)
        assert not report["pass"]
        assert _named(report, "cursive y0:")


class TestTheUndispatchedLookup:
    """Read-back over a settlement lookup too small for `pack_gsub.pack_font` to dispatch, which holds its rules itself and is compared as one lookup (`readback._check_settle_whole`)."""

    def test_a_lookup_too_small_to_dispatch_verifies_whole(self, undispatched):
        """The narrowed build's settlement lookup has fewer subtables than `pack_gsub.MIN_SUBTABLES` and its rules name single substitutions alone, so nothing dispatches it. Read-back verifies it clean, reports it undispatched with no nested lookup, counts each plan rule once in every rule count, and measures its formats and largest group on the lookup itself."""
        from fontTools.ttLib import TTFont

        font_path, plan, cursive, _copies = undispatched
        report = readback.verify_font(font_path, plan, cursive)
        font = TTFont(str(font_path))
        try:
            lookups = font["GSUB"].table.LookupList.Lookup
            index = _stage_index(font, plan, "qs_settle")
            subtables = [_inner(subtable) for subtable in lookups[index].SubTable]
            named = {
                lookups[record[1]].LookupType
                for rules in pack_gsub.per_glyph_sequences(lookups[index]).values()
                for rule in rules
                for record in rule.records
            }
            sizes = [
                _rule_tables_size(font, subtable) if subtable.Format == 2 else 0 for subtable in subtables
            ]
        finally:
            font.close()
        assert len(subtables) < pack_gsub.MIN_SUBTABLES
        assert named == {1}
        assert report["divergences"] == []
        checked = report["checked"]
        assert checked["settle_dispatched"] is False
        assert checked["settle_nested_lookups"] == 0
        assert checked["settle_rules"] == checked["settle_bucketed_rules"] == plan.rule_count > 0
        assert checked["settle_font_rules"] == plan.rule_count
        assert checked["settle_input_glyphs"] == len({rule.input_glyph for rule in plan.settle_rules})
        assert checked["settle_subtable_formats"] == {
            "format2": sum(subtable.Format == 2 for subtable in subtables),
            "format3": sum(subtable.Format == 3 for subtable in subtables),
        }
        assert sum(checked["settle_subtable_formats"].values()) == len(subtables)
        budget = checked["gsub_budget"]
        assert budget["largest_group_rule_bytes"] == max(sizes) > 0
        assert budget["largest_group_lookup_index"] == index
        assert sizes[budget["largest_group_subtable_index"]] == max(sizes)

    def test_pieces_of_a_rule_in_an_undispatched_lookup_reassemble(self, undispatched, tmp_path):
        """The corruptions below start from the lookup rewritten as one format-3 subtable for each rule of each input glyph (`_rewrite_whole`), so that rewrite must verify on its own. The test also splits one rule that has a slot of several glyphs into two consecutive pieces. Read-back reassembles them, so the font holds one rule more than the plan and every other count is the plan's: an undispatched lookup has no bucket, and the report counts each plan rule once where a dispatch counts it once a bucket."""

        def mutate(font, plan):
            def split(sequences):
                glyph, index, slot = next(
                    (glyph, index, slot)
                    for glyph in sorted(sequences)
                    for index, rule in enumerate(sequences[glyph])
                    for slot, members in enumerate(rule.lookahead)
                    if len(members) > 1 and slot == len(rule.lookahead) - 1
                )
                rule = sequences[glyph][index]
                single = frozenset({min(rule.lookahead[slot])})
                sequences[glyph][index : index + 1] = [
                    _with_slot(rule, "lookahead", slot, rule.lookahead[slot] - single),
                    _with_slot(rule, "lookahead", slot, single),
                ]

            _rewrite_whole(font, plan, split)

        report = _corrupted_report(undispatched, tmp_path, "whole-split", mutate)
        _font_path, plan, _cursive, _copies = undispatched
        assert report["divergences"] == []
        checked = report["checked"]
        assert checked["settle_dispatched"] is False
        assert checked["settle_nested_lookups"] == 0
        assert checked["settle_rules"] == checked["settle_bucketed_rules"] == plan.rule_count
        assert checked["settle_font_rules"] == plan.rule_count + 1
        assert checked["settle_subtable_formats"] == {"format2": 0, "format3": plan.rule_count + 1}

    @pytest.mark.parametrize("corruption", ["a retargeted outcome", "two rules swapped", "a dropped rule"])
    def test_a_corrupted_undispatched_lookup_is_reported(self, undispatched, tmp_path, corruption):
        """An undispatched lookup is held to the plan rule by rule, in the plan's order. The test takes a glyph with two consecutive plan rules of different outcomes and points the first one's record at the second one's outcome lookup, swaps the two, or drops the first, each of which puts a rule with the second one's outcome where the first belongs. Read-back names that rule and confirms none of that glyph's plan rules, so the one other line of the report counts the plan rules of the other glyphs as confirmed."""
        _font_path, plan, _cursive, _copies = undispatched
        glyph, index, outcome = _differing_neighbors(plan)

        def mutate(font, plan):
            def edit(sequences):
                rules = sequences[glyph]
                assert len(rules) == len(_glyph_rules(plan, glyph))
                if corruption == "a retargeted outcome":
                    rules[index] = dataclasses.replace(rules[index], records=rules[index + 1].records)
                elif corruption == "two rules swapped":
                    rules[index], rules[index + 1] = rules[index + 1], rules[index]
                else:
                    del rules[index]

            _rewrite_whole(font, plan, edit)

        report = _corrupted_report(undispatched, tmp_path, f"whole-{corruption.replace(' ', '-')}", mutate)
        assert not report["pass"]
        assert report["checked"]["settle_dispatched"] is False
        settled = _named(report, "settle:")
        assert settled[0].startswith(f"settle: {glyph} font rule {index} is ")
        assert f" -> {outcome}, expected a piece of plan rule {index}, " in settled[0]
        confirmed = plan.rule_count - len(_glyph_rules(plan, glyph))
        assert 0 < confirmed < plan.rule_count
        assert report["divergences"] == [
            settled[0],
            f"settle: {confirmed} plan rules confirmed in the font, expected the plan's {plan.rule_count}",
        ]
        assert report["checked"]["settle_rules"] == report["checked"]["settle_bucketed_rules"] == confirmed
        assert report["checked"]["settle_nested_lookups"] == 0

    @pytest.mark.parametrize("size", ["one subtable under the minimum", "the minimum"])
    def test_a_lookup_that_holds_its_rules_itself_at_the_size_the_build_dispatches(
        self, undispatched, tmp_path, size
    ):
        """The build dispatches a settlement lookup of `pack_gsub.MIN_SUBTABLES` subtables or more, so one that size holding its rules itself is a lookup the dispatch was skipped for, and read-back reports it though every rule reassembles. The test rewrites the fixture's lookup one format-3 subtable a rule and splits rules into consecutive pieces, one glyph of a farthest slot at a time, until the lookup has one subtable fewer than the minimum, which verifies clean, or the minimum, which is reported in one line. Either way every plan rule is confirmed."""
        wanted = pack_gsub.MIN_SUBTABLES - (size != "the minimum")

        def mutate(font, plan):
            def split(sequences):
                held = sum(len(rules) for rules in sequences.values())
                assert held < wanted
                for glyph in sorted(sequences):
                    rules = sequences[glyph]
                    position = 0
                    while position < len(rules) and held < wanted:
                        rule = rules[position]
                        side = next(
                            (
                                side
                                for side in ("lookahead", "backtrack")
                                if getattr(rule, side) and len(getattr(rule, side)[-1]) > 1
                            ),
                            None,
                        )
                        if side is None:
                            position += 1
                            continue
                        slot = len(getattr(rule, side)) - 1
                        members = getattr(rule, side)[slot]
                        single = frozenset({min(members)})
                        rules[position : position + 1] = [
                            _with_slot(rule, side, slot, single),
                            _with_slot(rule, side, slot, members - single),
                        ]
                        held += 1
                assert held == wanted, f"the fixture's rules split into {held} pieces, short of {wanted}"

            _rewrite_whole(font, plan, split)

        report = _corrupted_report(undispatched, tmp_path, f"whole-{wanted}-subtables", mutate)
        _font_path, plan, _cursive, _copies = undispatched
        assert report["divergences"] == (
            [
                f"settle: the lookup holds its {wanted} subtables itself, where one of {wanted} or more is dispatched"
            ]
            if size == "the minimum"
            else []
        )
        checked = report["checked"]
        assert checked["settle_dispatched"] is False
        assert checked["settle_rules"] == checked["settle_bucketed_rules"] == plan.rule_count
        assert checked["settle_font_rules"] == wanted
        assert checked["settle_subtable_formats"] == {"format2": 0, "format3": wanted}

    def test_an_undispatched_lookup_without_the_rules_of_a_glyph(self, undispatched, tmp_path):
        """A glyph the plan settles and the lookup holds no rule for is reported, not skipped for want of font rules to compare. The test drops every rule of one glyph."""
        _font_path, plan, _cursive, _copies = undispatched
        glyph = sorted({rule.input_glyph for rule in plan.settle_rules})[0]
        dropped = len(_glyph_rules(plan, glyph))

        def mutate(font, plan):
            def drop(sequences):
                del sequences[glyph]

            _rewrite_whole(font, plan, drop)

        report = _corrupted_report(undispatched, tmp_path, "whole-glyph-dropped", mutate)
        settled = _named(report, "settle:")
        assert settled[0].startswith(
            f"settle: {glyph} has no more font rules, expected a piece of plan rule 0, "
        )
        assert report["divergences"] == [
            settled[0],
            f"settle: {plan.rule_count - dropped} plan rules confirmed in the font, expected the plan's {plan.rule_count}",
        ]
        assert report["checked"]["settle_rules"] == plan.rule_count - dropped

    def test_an_undispatched_lookup_with_rules_for_a_glyph_the_plan_does_not_settle(
        self, undispatched, tmp_path
    ):
        """Rules for a glyph the plan gives no settlement rule are reported, not skipped for want of plan rules to compare. The test copies one glyph's rules to the namer dot, which no outcome lookup substitutes, so read-back reports each copy as resolving to nothing and the copies as rules past the dot's plan rules, of which there are none. Every plan rule is still confirmed, so the report has no count line."""
        _font_path, plan, _cursive, _copies = undispatched
        glyph = sorted({rule.input_glyph for rule in plan.settle_rules})[0]
        dot = plan.namer_dot_stage[0]
        copied = len(_glyph_rules(plan, glyph))

        def mutate(font, plan):
            def copy(sequences):
                assert dot not in sequences
                sequences[dot] = [
                    dataclasses.replace(rule, input=frozenset({dot})) for rule in sequences[glyph]
                ]

            _rewrite_whole(font, plan, copy)

        report = _corrupted_report(undispatched, tmp_path, "whole-unplanned-glyph", mutate)
        settled = _named(report, "settle:")
        assert copied > 0 and len(settled) == copied + 1
        for index, line in enumerate(settled[:copied]):
            assert line.startswith(f"settle: {dot} font rule {index} resolves through lookup ")
            assert line.endswith(f", which substitutes nothing for {dot}")
        assert (
            settled[copied]
            == f"settle: {dot} carries {copied} font rules past the pieces of its 0 plan rules"
        )
        assert report["divergences"] == settled
        assert report["checked"]["settle_rules"] == plan.rule_count
        assert report["checked"]["settle_font_rules"] == plan.rule_count + copied

    def test_a_second_input_slot_in_an_undispatched_lookup(self, undispatched, tmp_path):
        """A rule with a second input slot reads the glyph after the input as a lookahead slot does, and `pack_gsub` raises `PackError` for it. In an undispatched lookup too, read-back reports a lookup that does not decompile and does not raise, and confirms no rule. The test gives a format-2 rule of the compiled lookup a second input class."""

        def mutate(font, plan):
            lookup = font["GSUB"].table.LookupList.Lookup[_stage_index(font, plan, "qs_settle")]
            inner = next(inner for inner in map(_inner, lookup.SubTable) if inner.Format == 2)
            class_set = next(class_set for class_set in inner.ChainSubClassSet if class_set is not None)
            rule = class_set.ChainSubClassRule[0]
            rule.Input = [min(inner.InputClassDef.classDefs.values())]
            rule.InputGlyphCount = 2

        report = _corrupted_report(undispatched, tmp_path, "whole-second-input-slot", mutate)
        _font_path, plan, _cursive, _copies = undispatched
        assert report["divergences"] == [
            "settle: the lookup does not decompile — format-2 rule has 2 input slots, expected one",
            f"settle: 0 plan rules confirmed in the font, expected the plan's {plan.rule_count}",
        ]
        assert report["checked"]["settle_dispatched"] is False


KERN_RECORDS = {
    "qsPea": (KernRecord(rune="qsPea", right=KernFollower(family=("qsIt", "qsLow", "qsDay")), by=-1),),
    "qsIt": (KernRecord(rune="qsIt", right=KernFollower(family=("qsPea",)), by=-1),),
}
IT, PEA, ZWNJ = chr(0xE670), chr(0xE650), "‌"


@pytest.fixture(scope="module")
def kerned(tmp_path_factory):
    """The mini fixture with two kern records, compiled twice from one set of tables: with the kern lookup and without it. The mini ·May's isolated cell keeps an exit, which the kern stage refuses for an ss10 copy, so only the letters whose isolated cells have no live side take part in the overlay's pairs here."""
    base = fixtures.mini_spec()
    runes = {
        name: (
            dataclasses.replace(rune, kern=KernBlock(records=KERN_RECORDS[name], inherits=rune.kern.inherits))
            if name in KERN_RECORDS
            else rune
        )
        for name, rune in base.runes.items()
    }
    spec = dataclasses.replace(base, runes=runes)
    tables: dict[str, tuple] = {
        config: kernel_exec.build_tables(spec, conform.features_for_config(config)) for config in CONFIGS
    }
    cell_glyphs = run_build.mint_cell_glyphs(spec, tables)
    bare, copies, ss10_copies = run_build.mint_raw_glyphs(spec)
    dots = run_build.namer_dot_glyphs()
    sources = {
        name: copy
        for name, copy in ss10_copies.items()
        if geometry.isolated_cell(spec, name).entry is None
        and geometry.isolated_cell(spec, name).exit is None
    }
    resolution = kern.resolve(spec, tables, cell_glyphs, sources)
    plan = emit_gpos.kern_plan(resolution, cell_glyphs)
    curs_glyphs = {**cell_glyphs, **bare, **copies}
    gsub_plan = emit_gsub.emit_gsub(spec, tables, glyphs={**cell_glyphs, **bare}, ss10_copies=ss10_copies)
    directory = tmp_path_factory.mktemp("senior-kern")
    fonts = {}
    for name, kern_plan in (("kerned", plan), ("plain", None)):
        fonts[name] = compile_font.build_font(
            {**curs_glyphs, **dots},
            gsub_plan.fea_text + "\n" + emit_gpos.emit_gpos(curs_glyphs, spec=spec, kern=kern_plan),
            directory / f"Senior{name.title()}.otf",
        )
    kern.write_classes(resolution, cell_glyphs, directory)
    return SimpleNamespace(
        spec=spec,
        plan=plan,
        gsub_plan=gsub_plan,
        cursive=emit_gpos.cursive_registrations(curs_glyphs, spec=spec),
        fonts=fonts,
        cell_glyphs=cell_glyphs,
        sides=conform.load_kern_sides(directory / kern.KERN_CLASSES_JSON),
    )


class TestTheKernLookup:
    def test_a_kerned_build_reads_back_clean_in_both_rule_shapes(self, kerned):
        report = readback.verify_font(
            kerned.fonts["kerned"], kerned.gsub_plan, kerned.cursive, kern=kerned.plan
        )
        assert report["pass"], report["divergences"]
        checked = report["checked"]["kern"]
        assert checked["pairs"] == len(kerned.plan.relation()) > 0
        assert checked["adjacent_rules"] == checked["one_zwnj_rules"] == len(kerned.plan.rules)

    def test_read_back_expects_the_kern_feature_exactly_when_the_plan_has_a_rule(self, kerned):
        plain = readback.verify_font(
            kerned.fonts["plain"], kerned.gsub_plan, kerned.cursive, kern=kerned.plan
        )
        assert any("expected curs and kern" in line for line in plain["divergences"])
        unexpected = readback.verify_font(kerned.fonts["kerned"], kerned.gsub_plan, kerned.cursive)
        assert any("but the plan has no kern rule" in line for line in unexpected["divergences"])
        clean = readback.verify_font(
            kerned.fonts["plain"], kerned.gsub_plan, kerned.cursive, kern=emit_gpos.KernPlan()
        )
        assert clean["pass"], clean["divergences"]

    def test_a_wrong_value_is_reported_for_both_rule_shapes(self, kerned, tmp_path):
        from fontTools.ttLib import TTFont

        font = TTFont(str(kerned.fonts["kerned"]))
        for lookup in font["GPOS"].table.LookupList.Lookup:
            for subtable in lookup.SubTable:
                subtable = getattr(subtable, "ExtSubTable", subtable)
                if type(subtable).__name__ == "SinglePos" and subtable.Format == 1:
                    subtable.Value.XAdvance -= 50
        corrupted = tmp_path / "corrupted.otf"
        font.save(str(corrupted))
        report = readback.verify_font(corrupted, kerned.gsub_plan, kerned.cursive, kern=kerned.plan)
        assert not report["pass"]
        assert any(line.startswith("kern (adjacent)") for line in report["divergences"])
        assert any(line.startswith("kern (one-zwnj)") for line in report["divergences"])

    def test_harfbuzz_kerns_a_break_once_adjacent_across_one_zwnj_and_under_ss10(self, kerned):
        shaper = Shaper(kerned.fonts["kerned"])
        none = frozenset()
        plain = shaper.shape(IT + PEA, none, kern=False)[0]["x_advance"]
        assert shaper.shape(IT + PEA, none)[0]["x_advance"] == plain - 50
        assert shaper.shape(IT + ZWNJ + PEA, none)[0]["x_advance"] == plain - 50
        assert shaper.shape(IT + ZWNJ + " " + PEA, none)[0]["x_advance"] == plain
        assert shaper.shape(IT + ZWNJ, none)[0]["x_advance"] == plain
        ss10 = frozenset({"ss10"})
        copy = shaper.shape(IT + PEA, ss10, kern=False)[0]["x_advance"]
        assert shaper.shape(IT + PEA, ss10)[0]["x_advance"] == copy - 50
        assert shaper.shape(IT + ZWNJ + PEA, ss10)[0]["x_advance"] == copy - 50

    def test_the_sweep_checks_every_break_against_the_compiled_assignment(self, kerned, tmp_path):
        """The sweep binary over the kerned font finds nothing under the assignment the font was compiled from, and diverges by kern and split with every value zero, and by kern side with no leading sides or with one facing pair dropped."""
        spec = kerned.spec
        font = kerned.fonts["kerned"]

        def sweep(sides):
            facts = sweep_exec.sweep_facts(tmp_path / "facts.json", font, spec, kerned.cell_glyphs, sides)
            return sweep_exec.sweep_font(spec, facts, font, "default", 3)

        assert sweep(kerned.sides).divergences_by_kind == {}
        unkerned = conform.KernSides(
            kerned.sides.leading, kerned.sides.following, {pair: 0 for pair in kerned.sides.values}
        )
        assert set(sweep(unkerned).divergences_by_kind) >= {"kern", "split"}
        uncovered = conform.KernSides({}, kerned.sides.following, kerned.sides.values)
        assert "kern-side" in sweep(uncovered).divergences_by_kind
        dropped = min(pair for pair, value in kerned.sides.values.items() if value == 0)
        missing = conform.KernSides(
            kerned.sides.leading,
            kerned.sides.following,
            {pair: value for pair, value in kerned.sides.values.items() if pair != dropped},
        )
        assert set(missing.leading.values()) >= {dropped[0]} and set(missing.following.values()) >= {
            dropped[1]
        }
        assert "kern-side" in sweep(missing).divergences_by_kind

    def test_the_kern_lookup_moves_the_font_content_digest(self, kerned):
        plain, kerned_font = kerned.fonts["plain"], kerned.fonts["kerned"]
        assert fingerprint.font_content_digest(plain) != fingerprint.font_content_digest(kerned_font)


@pytest.fixture(scope="module")
def full(tmp_path_factory):
    """The mini fixture with two kern records and a variation sequence, compiled as run_build compiles the shipped font: with the non-Quikscript part of glyph_data/ (`compile_font.load_font_sources`), the namer dot's mid-word glyphs, the variation glyphs, and Bold beside Regular."""
    base = fixtures.mini_spec()
    runes = {
        name: (
            dataclasses.replace(rune, kern=KernBlock(records=KERN_RECORDS[name], inherits=rune.kern.inherits))
            if name in KERN_RECORDS
            else rune
        )
        for name, rune in base.runes.items()
    }
    registry = dataclasses.replace(
        base.registry,
        variation_sequences={0xFE01: VariationSelector(fonts=("senior",), runes={"qsTea": "half"})},
    )
    spec = dataclasses.replace(base, runes=runes, registry=registry)
    tables: dict[str, tuple] = {
        config: kernel_exec.build_tables(spec, conform.features_for_config(config)) for config in CONFIGS
    }
    cell_glyphs = run_build.mint_cell_glyphs(spec, tables)
    bare, copies, ss10_copies = run_build.mint_raw_glyphs(spec)
    variation = run_build.mint_variation_glyphs(spec, cell_glyphs)
    dots = run_build.namer_dot_glyphs()
    sources = compile_font.load_font_sources()
    eligible = {
        name: copy
        for name, copy in ss10_copies.items()
        if geometry.isolated_cell(spec, name).entry is None
        and geometry.isolated_cell(spec, name).exit is None
    }
    kern_plan = emit_gpos.kern_plan(kern.resolve(spec, tables, cell_glyphs, eligible), cell_glyphs)
    curs_glyphs = {**cell_glyphs, **bare, **copies}
    gsub_plan = emit_gsub.emit_gsub(
        spec,
        tables,
        glyphs={**cell_glyphs, **bare, **variation.glyphs},
        ss10_copies=ss10_copies,
        namer_midword=sources.midword_glyphs(),
    )
    directory = tmp_path_factory.mktemp("senior-full")
    font_path = compile_font.build_font(
        {**curs_glyphs, **variation.glyphs, **dots},
        gsub_plan.fea_text + "\n" + emit_gpos.emit_gpos(curs_glyphs, spec=spec, kern=kern_plan),
        directory / "Senior-Regular.otf",
        sources=sources,
        variation_sequences=variation.sequences,
        bold_path=directory / "Senior-Bold.otf",
    )
    return SimpleNamespace(
        font=font_path,
        bold=directory / "Senior-Bold.otf",
        plan=gsub_plan,
        kern=kern_plan,
        cursive=emit_gpos.cursive_registrations(curs_glyphs, spec=spec),
        variation=variation,
    )


def _full_report(full, font=None, **overrides):
    arguments = {
        "kern": full.kern,
        "variation_sequences": full.variation.sequences,
        "bold_path": full.bold,
        **overrides,
    }
    return readback.verify_font(font or full.font, full.plan, full.cursive, **arguments)


def _full_corrupted(full, tmp_path, mutate, **overrides):
    from fontTools.ttLib import TTFont

    font = TTFont(str(full.font))
    try:
        mutate(font)
        out_path = tmp_path / "Senior-Regular.otf"
        font.save(str(out_path))
    finally:
        font.close()
    return _full_report(full, out_path, **{"bold_path": None, **overrides})


def _feature_lookups(font, table, tag):
    return list(_feature_record(font, table, tag).Feature.LookupListIndex)


class TestTheFullFont:
    """Read-back over a font that carries the Latin features the plan does not own (`readback._check_foreign`), the namer dot's mid-word row and the lowering row after a ZWNJ that comes with it, a variation sequence, and Bold."""

    def test_a_clean_full_build_verifies_and_records_the_foreign_lookups(self, full):
        report = _full_report(full)
        assert report["divergences"] == []
        checked = report["checked"]
        foreign = checked["foreign_lookups"]
        assert foreign["gsub_lookups"] > 0 and foreign["ccmp"] > 0
        assert (
            foreign["kern"] > 0
            and foreign["mark"] > 0
            and foreign["gpos_lookups"] >= foreign["kern"] + foreign["mark"]
        )
        assert checked["namer_rows"] == 4
        assert checked["kern"]["pairs"] == len(full.kern.relation()) > 0
        assert checked["variation_sequences"] == {"sequences": 1, "glyphs": 1}
        assert checked["bold"]["overstruck"] > 0
        assert checked["isolation"]["cmap_letters"] == len(full.plan.ss10_input)

    def test_the_mini_font_carries_no_foreign_lookup(self, built):
        font_path, plan, cursive, _copies = built
        report = readback.verify_font(font_path, plan, cursive)
        assert report["checked"]["foreign_lookups"] == {"gsub_lookups": 0, "gpos_lookups": 0, "kern": 0}

    def test_the_namer_dot_keeps_its_height_after_a_latin_letter_or_digit(self, full):
        """At a word start a `·` before a Short letter is lowered; after a Latin letter or digit it is a mid-word middot and keeps its height, as in the shipped font. A ZWNJ after the dot still keeps it from lowering."""
        shaper = Shaper(full.font)
        none = frozenset()
        it = chr(0xE670)

        def dot(text):
            return [
                glyph["name"]
                for glyph in shaper.shape(text, none)
                if glyph["name"].startswith("periodcentered")
            ]

        assert dot("\u00b7" + it) == ["periodcentered.lowered"]
        assert dot(" \u00b7" + it) == ["periodcentered.lowered"]
        assert dot("a\u00b7" + it) == ["periodcentered"]
        assert dot("3\u00b7" + it) == ["periodcentered"]
        assert dot("\u00e9\u00b7" + it) == ["periodcentered"]
        assert dot("\u00b7\u200c" + it) == ["periodcentered"]

    def test_the_namer_dot_lowers_after_a_zwnj_that_follows_a_latin_letter(self, full):
        """A ZWNJ ends the word, so a `\u00b7` after one is at a word start and lowers before a Short letter even when a Latin letter comes before the ZWNJ, as it does after a space. HarfBuzz skips default-ignorables in a backtrack unless the rule names them, so the mid-word row alone would read the `l` through the ZWNJ. The ZWNJ still counts when another default-ignorable HarfBuzz skips comes between it and the dot, a joiner alone ends no word, and a ZWNJ after the dot still keeps it from lowering."""
        shaper = Shaper(full.font)
        none = frozenset()
        it = chr(0xE670)

        def dot(text):
            return [
                glyph["name"]
                for glyph in shaper.shape(text, none)
                if glyph["name"].startswith("periodcentered")
            ]

        assert dot("l\u200c\u00b7" + it) == ["periodcentered.lowered"]
        assert dot("l \u00b7" + it) == ["periodcentered.lowered"]
        assert dot("3\u200c\u00b7" + it) == ["periodcentered.lowered"]
        assert dot("l\u200c\u200c\u00b7" + it) == ["periodcentered.lowered"]
        assert dot("l\u200c\u2060\u00b7" + it) == ["periodcentered.lowered"]
        assert dot("l\u200d\u00b7" + it) == ["periodcentered"]
        assert dot("l\u2060\u00b7" + it) == ["periodcentered"]
        assert dot("l\u200c\u00b7\u200c" + it) == ["periodcentered"]
        assert dot("l\u200c\u00b7l") == ["periodcentered"]

    def test_a_dropped_midword_row_is_a_divergence(self, full):
        plan = dataclasses.replace(full.plan, namer_midword=frozenset())
        report = readback.verify_font(
            full.font, plan, full.cursive, kern=full.kern, variation_sequences=full.variation.sequences
        )
        assert _named(report, "namer dot: 4 rows, expected the guard row, and the lowering row")

    def test_a_foreign_lookup_that_substitutes_a_rune_glyph(self, full, tmp_path):
        def mutate(font):
            lookups = font["GSUB"].table.LookupList.Lookup
            for index in _feature_lookups(font, "GSUB", "ccmp"):
                for inner in readback._invoked(lookups[index]):
                    for subtable in lookups[inner].SubTable:
                        _inner(subtable).mapping["qsIt"] = "dotlessi"

        report = _full_corrupted(full, tmp_path, mutate)
        assert _named(report, "substitutes rune-owned glyphs ['qsIt']")

    def test_a_foreign_kern_between_two_rune_glyphs(self, full, tmp_path):
        """The Latin rule that kerns every glyph before `j` passes; the same rule with ·It added beside `j` kerns rune-owned pairs."""

        def mutate(font):
            lookups = font["GPOS"].table.LookupList.Lookup
            curs = _feature_lookups(font, "GPOS", "curs")
            for index in _feature_lookups(font, "GPOS", "kern"):
                if index > min(curs):
                    continue
                for subtable in lookups[index].SubTable:
                    subtable = _inner(subtable)
                    if subtable.Format == 2 and "j" in subtable.ClassDef2.classDefs:
                        subtable.ClassDef2.classDefs["qsIt"] = subtable.ClassDef2.classDefs["j"]

        report = _full_corrupted(full, tmp_path, mutate)
        assert _named(report, "kerns rune-owned pairs")

    def test_a_foreign_lookup_after_the_plans_lookups(self, full, tmp_path):
        """Registering ccmp's lookups under calt's last lookup too reaches them from a planned feature, and the plan's lookups no longer all follow the foreign ones."""

        def mutate(font):
            ccmp = _feature_lookups(font, "GSUB", "ccmp")
            _feature_record(font, "GSUB", "calt").Feature.LookupListIndex.append(ccmp[0])

        report = _full_corrupted(full, tmp_path, mutate)
        assert _named(report, "are reached by both a planned and a foreign feature")

    def test_a_variation_sequence_the_cmap_does_not_carry(self, full, tmp_path):
        def mutate(font):
            font["cmap"].tables = [table for table in font["cmap"].tables if table.format != 14]

        report = _full_corrupted(full, tmp_path, mutate)
        assert _named(report, "variation sequences: cmap format 14 maps {}")

    def test_a_variation_glyph_settlement_names(self, full):
        (glyph,) = {name for mapping in full.variation.sequences.values() for name in mapping.values()}
        rule = full.plan.settle_rules[0]
        plan = dataclasses.replace(
            full.plan, settle_rules=(dataclasses.replace(rule, outcome=glyph), *full.plan.settle_rules[1:])
        )
        report = readback.verify_font(
            full.font, plan, full.cursive, kern=full.kern, variation_sequences=full.variation.sequences
        )
        assert _named(report, f"the plan's settlement, formation or substitutions name ['{glyph}']")

    def test_a_bold_whose_layout_is_not_regulars(self, full, tmp_path):
        from fontTools.ttLib import TTFont

        bold = TTFont(str(full.bold))
        bold["GPOS"].table.LookupList.Lookup[0].LookupFlag = 8
        corrupted = tmp_path / "Senior-Bold.otf"
        bold.save(str(corrupted))
        report = _full_report(full, bold_path=corrupted)
        assert _named(report, "bold: Bold's GPOS is not byte for byte Regular's")
