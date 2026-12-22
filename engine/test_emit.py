"""Tests of the Python emitters (`emit_gsub`, `emit_gpos`) over the fixture spec with duck-typed decision tables. The build emits through the build crate (`engine/build-rs/src/emit.rs`), whose own tests hold its texts, its plan, its behavior classes and its shipped order; the Python emitters are what the scratch build (`engine/tools/scratch_build.py`), the review app's kern routes and the tests that compile a font of their own run, and engine/test_python_emitters.py holds their texts to the crate's."""

import re
from collections import Counter, defaultdict
from dataclasses import dataclass, replace

import pytest

from engine.pipeline import emit_gpos, emit_gsub, geometry, kernel_exec
from engine.pipeline.fixtures import mini_spec
from engine.pipeline.model import (
    CellId,
    CellPlan,
    locked_glyph_name,
    marker_glyph_name,
    relevant_marker_features,
)
from engine.pipeline.settle import EDGE, NAMER_DOT, SPACE, ZWNJ, RightToken


@dataclass(frozen=True)
class FakeRule:
    input_glyph: str
    backtrack: tuple | None
    look1: tuple | None
    look2: tuple | None
    outcome: str
    joint: bool = False
    provenance: tuple = ()
    look3: tuple | None = None
    look4: tuple | None = None


@dataclass
class FakeDecision:
    rules: list

    def reachable_cells(self):
        return frozenset()


@pytest.fixture(scope="module")
def spec():
    return mini_spec()


@pytest.fixture(scope="module")
def glyphs(spec):
    cells = [
        CellId("qsIt", "sole", None, None, ()),
        CellId("qsIt", "sole", None, "baseline", ()),
        CellId("qsIt", "sole", "x-height", "baseline", ()),
        CellId("qsTea", "full", None, None, ()),
        CellId("qsTea", "half", None, "x-height", ()),
        CellId("qsMay", "loop", None, "x-height", ()),
        CellId("qsMay", "loop", "baseline", "x-height", ()),
        CellId("qsOy", "sole", None, None, ()),
        CellId("qsTea_qsOy", "sole", None, "baseline", ()),
        CellId("qsTea", "full", None, None, ("locked",)),
        CellId("qsPea", "full", "y6", None, ()),
    ]
    records = {}
    for cell in cells:
        plan = CellPlan(cell=cell)
        if cell == CellId("qsTea", "half", None, "x-height", ()):
            plan = CellPlan(cell=cell, entry_curs_only=(0, 8))
        records[cell] = geometry.realize(spec, plan)
    return records


@pytest.fixture(scope="module")
def guard_verdicts(spec):
    return kernel_exec.guard_sweep(spec)


_OUTCOME_BLOCK = re.compile(r"lookup (\S+) \{\n((?:    sub \S+ by \S+;\n)+)\} \1;")
_OUTCOME_SUB = re.compile(r"    sub (\S+) by (\S+);")


def _outcome_blocks(fea):
    """The settlement outcome lookups as {name: [(input glyph, outcome), ...]} in definition order, parsed from the FEA text between the ZWNJ lock lookup and the settlement lookup."""
    region = fea.split("} qs_zwnj;")[1].split("lookup qs_settle useExtension {")[0]
    return {name: _OUTCOME_SUB.findall(body) for name, body in _OUTCOME_BLOCK.findall(region)}


def _outcome_lookups(fea):
    """The settlement outcome lookups as {(input glyph, outcome): name}."""
    return {pair: name for name, pairs in _outcome_blocks(fea).items() for pair in pairs}


def _settle_block(fea):
    return fea.split("lookup qs_settle useExtension {")[1].split("} qs_settle;")[0]


def _rules(spec, glyphs):
    names = {cell: record.name for cell, record in glyphs.items()}
    it_ex = names[CellId("qsIt", "sole", None, "baseline", ())]
    may_en = names[CellId("qsMay", "loop", "baseline", "x-height", ())]
    tea_half = names[CellId("qsTea", "half", None, "x-height", ())]
    return [
        FakeRule("qsIt", None, ("qsMay",), ("uni200C", "space"), it_ex, provenance=("p1",)),
        FakeRule("qsIt", None, ("qsMay",), None, it_ex, provenance=("p1",)),
        FakeRule("qsMay", (it_ex,), None, None, may_en, joint=True, provenance=("p2",)),
        FakeRule("qsTea.ss03", (may_en,), None, None, tea_half, provenance=("p3",)),
    ]


class TestMarkers:
    def test_relevant_features(self, spec):
        assert relevant_marker_features(spec, "qsTea") == ("ss02", "ss03", "ss05")
        assert relevant_marker_features(spec, "qsIt") == ("ss04",)
        assert relevant_marker_features(spec, "qsMay") == ()

    def test_a_policy_only_set_marks_the_owners_of_its_gated_records(self, spec):
        """The fixture registers ss08 and no unlock row names it, so gating ·Pea's refuse on ss08 makes ·Pea, the record's owner, carry its marker. Gated on ss03 instead, a set unlock rows name, the record reads ·Tea's marker, so ·Pea carries none."""
        assert relevant_marker_features(spec, "qsPea") == ()
        pea = spec.runes["qsPea"]
        record = pea.policy.refuse[0]
        assert record.when.feature is None

        def gated(feature):
            when = replace(record.when, feature=feature)
            policy = replace(pea.policy, refuse=(replace(record, when=when), *pea.policy.refuse[1:]))
            return replace(spec, runes={**spec.runes, "qsPea": replace(pea, policy=policy)})

        assert relevant_marker_features(gated("ss08"), "qsPea") == ("ss08",)
        assert relevant_marker_features(gated("ss03"), "qsPea") == ()

    def test_marker_names(self):
        assert marker_glyph_name("qsTea", frozenset()) == "qsTea"
        assert marker_glyph_name("qsTea", {"ss03"}) == "qsTea.ss03"
        assert marker_glyph_name("qsTea", {"ss03", "ss02"}) == "qsTea.ss02_ss03"


class TestEmitGsub:
    def test_stage_order_fixed_by_definition_order(self, spec, glyphs):
        plan = emit_gsub.emit_gsub(spec, {frozenset(): FakeDecision(_rules(spec, glyphs))}, glyphs=glyphs)
        fea = plan.fea_text
        order = [
            fea.index("lookup qs_formation {"),
            fea.index("lookup qs_ss02_marker {"),
            fea.index("lookup qs_zwnj {"),
            fea.index("lookup qs_settle useExtension {"),
        ]
        assert order == sorted(order)

    def test_formation_is_type_four_over_the_sequence(self, spec, glyphs):
        plan = emit_gsub.emit_gsub(spec, {frozenset(): FakeDecision(_rules(spec, glyphs))}, glyphs=glyphs)
        assert "sub qsTea qsOy by qsTea_qsOy;" in plan.fea_text

    def test_composite_marker_staging(self, spec, glyphs):
        plan = emit_gsub.emit_gsub(spec, {frozenset(): FakeDecision(_rules(spec, glyphs))}, glyphs=glyphs)
        fea = plan.fea_text
        assert "sub qsTea by qsTea.ss03;" in fea
        assert "sub qsTea.ss02 by qsTea.ss02_ss03;" in fea
        assert "sub qsTea.ss02_ss03 by qsTea.ss02_ss03_ss05;" in fea

    def test_zwnj_lock_classes(self, spec, glyphs):
        plan = emit_gsub.emit_gsub(spec, {frozenset(): FakeDecision(_rules(spec, glyphs))}, glyphs=glyphs)
        fea = plan.fea_text
        assert "sub uni200C @qs_lock_input' by @qs_lock_output;" in fea
        inputs = fea.split("@qs_lock_input = [")[1].split("]")[0].split()
        outputs = fea.split("@qs_lock_output = [")[1].split("]")[0].split()
        assert set(spec.runes) <= set(inputs)  # every rune, the ligature without an entry among them
        assert {"qsTea_qsOy", "qsTea.ss03", "qsIt.ss04"} <= set(inputs)
        assert outputs == [locked_glyph_name(name) for name in inputs]
        assert plan.locked_glyphs == dict(zip(outputs, inputs))

    def test_subtable_breaks_between_families(self, spec, glyphs):
        plan = emit_gsub.emit_gsub(spec, {frozenset(): FakeDecision(_rules(spec, glyphs))}, glyphs=glyphs)
        settle_block = plan.fea_text.split("lookup qs_settle useExtension {")[1].split("} qs_settle;")[0]
        assert settle_block.count("subtable;") == 2  # qsIt | qsMay | qsTea.ss03

    def test_provenance_comments_are_included(self, spec, glyphs):
        plan = emit_gsub.emit_gsub(spec, {frozenset(): FakeDecision(_rules(spec, glyphs))}, glyphs=glyphs)
        assert "# joint row | p2" in plan.fea_text

    def test_three_slot_rule_emits_a_third_lookahead_class(self, spec, glyphs):
        names = {cell: record.name for cell, record in glyphs.items()}
        it_ex = names[CellId("qsIt", "sole", None, "baseline", ())]
        rules = [
            FakeRule(
                "qsIt", None, ("qsMay",), ("qsTea",), it_ex, provenance=("p9",), look3=("qsOy", "qsPea")
            ),
            FakeRule("qsIt", None, ("qsMay",), ("qsTea",), "qsIt", provenance=("p9",)),
        ]
        plan = emit_gsub.emit_gsub(spec, {frozenset(): FakeDecision(rules)}, glyphs=glyphs)
        name = _outcome_lookups(plan.fea_text)[("qsIt", it_ex)]
        three_slot_line = next(line for line in _settle_block(plan.fea_text).splitlines() if name in line)
        assert f"sub qsIt' lookup {name} qsMay qsTea @s_qsIt_la3_0;" in three_slot_line
        assert "@s_qsIt_la3_0 = [qsOy qsPea];" in plan.class_definitions

    def test_four_slot_rule_emits_a_fourth_lookahead_class(self, spec, glyphs):
        names = {cell: record.name for cell, record in glyphs.items()}
        it_ex = names[CellId("qsIt", "sole", None, "baseline", ())]
        rules = [
            FakeRule(
                "qsIt",
                None,
                ("qsMay",),
                ("qsTea",),
                it_ex,
                provenance=("p9",),
                look3=("qsOy", "qsPea"),
                look4=("qsPea", "qsTea"),
            ),
            FakeRule("qsIt", None, ("qsMay",), ("qsTea",), "qsIt", provenance=("p9",)),
        ]
        plan = emit_gsub.emit_gsub(spec, {frozenset(): FakeDecision(rules)}, glyphs=glyphs)
        name = _outcome_lookups(plan.fea_text)[("qsIt", it_ex)]
        four_slot_line = next(line for line in _settle_block(plan.fea_text).splitlines() if name in line)
        assert f"sub qsIt' lookup {name} qsMay qsTea @s_qsIt_la3_0 @s_qsIt_la4_0;" in four_slot_line
        assert "@s_qsIt_la4_0 = [qsPea qsTea];" in plan.class_definitions
        assert four_slot_line.index("@s_qsIt_la3_0") < four_slot_line.index("@s_qsIt_la4_0")

    def test_every_settlement_outcome_is_emitted_in_a_named_lookup_defined_before_the_settle_lookup(
        self, spec, glyphs
    ):
        plan = emit_gsub.emit_gsub(spec, {frozenset(): FakeDecision(_rules(spec, glyphs))}, glyphs=glyphs)
        fea = plan.fea_text
        lookups = _outcome_lookups(fea)
        assert lookups
        rows = [line.split("#")[0].strip() for line in _settle_block(fea).splitlines()]
        rows = [row for row in rows if row and row != "subtable;"]
        assert len(rows) == plan.rule_count
        row_shape = re.compile(r"^sub (?:\S+ )?(\S+)' lookup (\S+)(?: \S+)*;$")
        for row, rule in zip(rows, plan.settle_rules):
            assert " by " not in row
            match = row_shape.match(row)
            assert match, row
            assert match.groups() == (rule.input_glyph, lookups[(rule.input_glyph, rule.outcome)])
        zwnj_lock = fea.index("lookup qs_zwnj {")
        settlement = fea.index("lookup qs_settle useExtension {")
        blocks = _outcome_blocks(fea)
        assert sum(len(pairs) for pairs in blocks.values()) == len(lookups)
        for name in blocks:
            assert fea.count(f"lookup {name} {{") == 1
            assert zwnj_lock < fea.index(f"lookup {name} {{") < settlement

    def test_each_input_glyph_s_kth_outcome_is_in_the_kth_outcome_lookup(self, spec, glyphs):
        """The outcome lookups hold every distinct (input glyph, outcome) pair once, the k-th outcome an input glyph takes, in first-seen order, in the k-th lookup. No lookup maps an input glyph twice, and there are as many lookups as the most outcomes any input glyph takes, however many input glyphs there are."""
        extra = FakeRule("qsIt", None, ("qsTea",), None, "qsIt", provenance=("p4",))
        plan = emit_gsub.emit_gsub(
            spec, {frozenset(): FakeDecision([*_rules(spec, glyphs), extra])}, glyphs=glyphs
        )
        first_seen: dict[str, list[str]] = {}
        for rule in plan.settle_rules:
            outcomes = first_seen.setdefault(rule.input_glyph, [])
            if rule.outcome not in outcomes:
                outcomes.append(rule.outcome)
        assert len(first_seen) > 2 and max(len(outcomes) for outcomes in first_seen.values()) == 2
        blocks = _outcome_blocks(plan.fea_text)
        assert list(blocks) == ["qs_settle_outcome_0", "qs_settle_outcome_1"]
        for pairs in blocks.values():
            inputs = [glyph for glyph, _outcome in pairs]
            assert len(inputs) == len(set(inputs))
        for glyph, outcomes in first_seen.items():
            assert [dict(pairs).get(glyph) for pairs in blocks.values()][: len(outcomes)] == outcomes
            assert all(glyph not in dict(pairs) for pairs in list(blocks.values())[len(outcomes) :])
        assert sum(line.startswith("lookup qs_settle_") for line in plan.fea_text.splitlines()) == 2

    def test_rules_that_share_an_outcome_name_one_lookup(self, spec, glyphs):
        plan = emit_gsub.emit_gsub(spec, {frozenset(): FakeDecision(_rules(spec, glyphs))}, glyphs=glyphs)
        pairs = {(rule.input_glyph, rule.outcome) for rule in plan.settle_rules}
        assert len(pairs) < len(plan.settle_rules)
        lookups = _outcome_lookups(plan.fea_text)
        assert set(lookups) == pairs
        it_rules = [rule for rule in plan.settle_rules if rule.input_glyph == "qsIt"]
        assert len(it_rules) == 2 and len({rule.outcome for rule in it_rules}) == 1
        it_rows = [line for line in _settle_block(plan.fea_text).splitlines() if "sub qsIt' " in line]
        assert len(it_rows) == 2
        assert {line.split("lookup ")[1].split()[0] for line in it_rows} == {
            lookups[("qsIt", it_rules[0].outcome)]
        }

    def test_the_outcome_lookups_are_not_calt_stages(self, spec, glyphs):
        plan = emit_gsub.emit_gsub(spec, {frozenset(): FakeDecision(_rules(spec, glyphs))}, glyphs=glyphs)
        assert plan.calt_stages == (
            "qs_formation_guarded",
            "qs_formation",
            "qs_zwnj",
            "qs_settle",
            "qs_namer_dot_word_start",
        )
        calt = plan.fea_text.split("feature calt {")[1].split("} calt;")[0]
        assert [line.strip() for line in calt.strip().splitlines()] == [
            f"lookup {name};" for name in plan.calt_stages
        ]
        assert "qs_settle_" not in calt

    def test_locked_copy_in_look3_raises(self, spec, glyphs):
        bad = [FakeRule("qsIt", None, ("qsMay",), None, "qsIt", provenance=(), look3=("qsTea.noentry",))]
        with pytest.raises(emit_gsub.EmitError):
            emit_gsub.emit_gsub(spec, {frozenset(): FakeDecision(bad)}, glyphs=glyphs)

    def test_locked_copy_in_look4_raises(self, spec, glyphs):
        bad = [FakeRule("qsIt", None, ("qsMay",), None, "qsIt", provenance=(), look4=("qsTea.noentry",))]
        with pytest.raises(emit_gsub.EmitError):
            emit_gsub.emit_gsub(spec, {frozenset(): FakeDecision(bad)}, glyphs=glyphs)

    def test_locked_copy_in_lookahead_raises(self, spec, glyphs):
        bad = [FakeRule("qsIt", None, ("qsTea.noentry",), None, "qsIt", provenance=())]
        with pytest.raises(emit_gsub.EmitError):
            emit_gsub.emit_gsub(spec, {frozenset(): FakeDecision(bad)}, glyphs=glyphs)

    def test_unknown_glyph_raises(self, spec, glyphs):
        bad = [FakeRule("qsIt", None, ("qsNotARune",), None, "qsIt", provenance=())]
        with pytest.raises(emit_gsub.EmitError):
            emit_gsub.emit_gsub(spec, {frozenset(): FakeDecision(bad)}, glyphs=glyphs)

    def test_fold_conflict_raises(self, spec, glyphs):
        names = {cell: record.name for cell, record in glyphs.items()}
        it_ex = names[CellId("qsIt", "sole", None, "baseline", ())]
        a = FakeRule("qsIt", None, ("qsMay",), None, it_ex, provenance=())
        b = FakeRule("qsIt", None, ("qsMay",), None, "qsIt", provenance=())
        with pytest.raises(emit_gsub.EmitError):
            emit_gsub.emit_gsub(
                spec,
                {frozenset(): FakeDecision([a]), frozenset({"ss03"}): FakeDecision([b])},
                glyphs=glyphs,
            )

    def test_folded_rows_carry_their_sources(self, spec, glyphs):
        names = {cell: record.name for cell, record in glyphs.items()}
        it_ex = names[CellId("qsIt", "sole", None, "baseline", ())]
        shared = FakeRule("qsIt", None, ("qsMay",), None, it_ex, provenance=("p1",))
        default_only = FakeRule(
            "qsMay", (it_ex,), None, None, names[CellId("qsMay", "loop", "baseline", "x-height", ())]
        )
        ss03_only = FakeRule(
            "qsTea.ss03", (it_ex,), None, None, names[CellId("qsTea", "half", None, "x-height", ())]
        )
        plan = emit_gsub.emit_gsub(
            spec,
            {
                frozenset(): FakeDecision([default_only, shared]),
                frozenset({"ss03"}): FakeDecision([shared, ss03_only]),
            },
            glyphs=glyphs,
        )
        by_input = {rule.input_glyph: rule for rule in plan.settle_rules}
        assert by_input["qsIt"].sources == (("default", 1), ("ss03", 0))
        assert by_input["qsMay"].sources == (("default", 0),)
        assert by_input["qsTea.ss03"].sources == (("ss03", 1),)
        sourced = Counter(source for rule in plan.settle_rules for source in rule.sources)
        assert sourced == Counter([("default", 0), ("default", 1), ("ss03", 0), ("ss03", 1)])
        assert emit_gsub._config_name(frozenset()) == "default"
        assert emit_gsub._config_name(frozenset({"ss03", "ss05"})) == "ss03+ss05"
        assert emit_gsub._config_name("ss10") == "ss10"

    def test_backtrack_rules_and_boundary_rows_stay_ahead_of_the_rows_their_tables_put_after_them(self, spec):
        """The sort keeps the rules with a backtrack ahead of those without, and inside each block a boundary row ahead of the marker-naming row its table puts after it. A `uni200C` in a backtrack moves nothing: no table rule carries one, since every input after a ZWNJ is a lock output."""
        boundary = ("uni200C", "space", "periodcentered")
        table = FakeDecision(
            [
                FakeRule("qsTea", ("qsMay.loop",), ("qsMay",), boundary, "qsTea.full"),
                FakeRule("qsTea", ("qsMay.loop",), None, None, "qsTea.half"),
                FakeRule("qsTea", None, ("qsMay",), boundary, "qsTea.full"),
                FakeRule("qsTea", None, ("qsMay",), ("qsIt", "qsOy"), "qsTea.half"),
                FakeRule("qsTea", None, ("qsMay",), None, "qsTea.full"),
            ]
        )
        tables = {frozenset(): table, frozenset({"ss04"}): table}
        order = emit_gsub._ordered_settle_rules(
            emit_gsub._fold_rules(tables, spec), emit_gsub._marker_names(spec)
        )
        at = [(rule.backtrack, rule.look1, rule.look2) for rule in order].index
        assert at((("qsMay.loop",), None, None)) < at((None, ("qsMay",), boundary))
        assert at((None, ("qsMay",), boundary)) < at((None, ("qsMay",), ("qsIt.ss04", "qsOy")))
        key = emit_gsub._settle_sort_key
        guard = FakeRule("qsTea", ("uni200C",), None, None, "qsTea")
        assert key(guard, frozenset()) == key(replace(guard, backtrack=("qsMay.loop",)), frozenset())

    def test_ss10_input_defined_before_formation(self, spec, glyphs):
        copies = {"qsIt": "qsIt.ss10", "qsMay": "qsMay.ss10", "qsTea": "qsTea.ss10", "qsOy": "qsOy.ss10"}
        plan = emit_gsub.emit_gsub(
            spec, {frozenset(): FakeDecision(_rules(spec, glyphs))}, glyphs=glyphs, ss10_copies=copies
        )
        fea = plan.fea_text
        assert fea.index("lookup qs_ss10_isolated_input {") < fea.index("lookup qs_formation {")
        ss10_input = fea.split("lookup qs_ss10_isolated_input {")[1].split("} qs_ss10_isolated_input;")[0]
        for raw_name, copy_name in copies.items():
            assert f"sub {raw_name} by {copy_name};" in ss10_input
        assert "feature ss10 {\n    lookup qs_ss10_isolated_input;\n} ss10;" in fea

    def test_ss10_copies_stay_out_of_the_join_pipeline(self, spec, glyphs):
        copies = {"qsIt": "qsIt.ss10", "qsMay": "qsMay.ss10", "qsTea": "qsTea.ss10", "qsOy": "qsOy.ss10"}
        plan = emit_gsub.emit_gsub(
            spec, {frozenset(): FakeDecision(_rules(spec, glyphs))}, glyphs=glyphs, ss10_copies=copies
        )
        fea = plan.fea_text
        assert "qs_ss10_unligate" not in fea
        assert "lookup qs_ss10_isolated {" not in fea
        assert "qsTea_qsOy.ss10" not in fea  # ligature runes never appear in a cmap buffer, so no copy
        formation = fea.split("lookup qs_formation {")[1].split("} qs_formation;")[0]
        assert ".ss10" not in formation
        assert ".ss10" not in fea.split("@qs_lock_input = [")[1].split("]")[0]
        assert ".ss10" not in _settle_block(fea)
        assert ".ss10" not in fea.split("} qs_zwnj;")[1].split("lookup qs_settle useExtension {")[0]
        followers = fea.split("@qs_namer_short_followers = [")[1].split("]")[0].split()
        assert "qsIt.ss10" in followers  # the namer dot still lowers before a Short letter under ss10

    def test_namer_dot_stage_targets_short_cells(self, spec, glyphs):
        plan = emit_gsub.emit_gsub(spec, {frozenset(): FakeDecision(_rules(spec, glyphs))}, glyphs=glyphs)
        fea = plan.fea_text
        assert "lookup qs_namer_dot_word_start {" in fea
        followers = fea.split("@qs_namer_short_followers = [")[1].split("]")[0].split()
        assert all(name.startswith(("qsIt", "qsOy")) for name in followers)
        lookup_body = fea.split("lookup qs_namer_dot_word_start {")[1].split("}")[0]
        assert lookup_body.index("ignore sub periodcentered' uni200C;") < lookup_body.index(
            "sub periodcentered' @qs_namer_short_followers by periodcentered.lowered;"
        )
        assert "@qs_namer_midword" not in fea
        assert (
            "uni200C periodcentered'" not in lookup_body
        )  # without a mid-word row, nothing reads a ZWNJ before the dot
        assert plan.namer_midword == frozenset()

    def test_the_namer_dot_keeps_its_height_after_a_midword_glyph(self, spec, glyphs):
        """After a Latin letter or digit a `·` is a mid-word middot, so the namer-dot stage ignores it there before a Short letter, between the ZWNJ guard and the lowering row, as the old font does. A ZWNJ ends the word, and HarfBuzz reads the mid-word row's backtrack through one, so a lowering row that names the ZWNJ comes between the guard and the mid-word row. The plan records the class, so read-back checks the rows, and the deep sweep's key gains a token for each backtrack shape."""
        plan = emit_gsub.emit_gsub(
            spec,
            {frozenset(): FakeDecision(_rules(spec, glyphs))},
            glyphs=glyphs,
            namer_midword=("zero", "a", "a"),
        )
        fea = plan.fea_text
        assert "@qs_namer_midword = [a zero];" in fea
        lookup_body = fea.split("lookup qs_namer_dot_word_start {")[1].split("}")[0]
        rows = [line.strip() for line in lookup_body.strip().splitlines()]
        assert rows == [
            "ignore sub periodcentered' uni200C;",
            "sub uni200C periodcentered' @qs_namer_short_followers by periodcentered.lowered;",
            "ignore sub @qs_namer_midword periodcentered' @qs_namer_short_followers;",
            "sub periodcentered' @qs_namer_short_followers by periodcentered.lowered;",
        ]
        assert plan.namer_midword == frozenset({"a", "zero"})


class TestNoMatchAcrossZwnj:
    """`emit_gsub._assert_no_match_across_zwnj` over the fixture spec, whose ZWNJ lock replaces every rune and marker copy, qsTea_qsOy, the ligature without an entry, among them. HarfBuzz skips a ZWNJ at a context slot whose class does not name `uni200C`, so each check fails a rule that could match across one: a rule that reads a glyph the lock does not replace, a lock output's rule with a backtrack, and a boundary class without the ZWNJ."""

    @pytest.fixture
    def check(self, spec):
        lock_inputs = frozenset(emit_gsub._lock_input_members(spec))
        lock_outputs = frozenset(locked_glyph_name(name) for name in lock_inputs)
        assert {"qsTea", "qsTea.ss03", "qsTea_qsOy"} <= lock_inputs
        assert set(spec.runes) <= lock_inputs

        def run(*rules):
            emit_gsub._assert_no_match_across_zwnj(rules, lock_inputs, lock_outputs)

        return run

    def test_the_fixture_rules_pass(self, check, spec, glyphs):
        check(*_rules(spec, glyphs))

    @pytest.mark.parametrize("slot", ["look1", "look2", "look3", "look4"])
    @pytest.mark.parametrize("raw", ["qsTea.ss10", "qsTea.full", "a"])
    def test_a_lookahead_that_names_a_glyph_the_lock_does_not_replace_raises(self, check, slot, raw):
        """An ss10 copy, a settled cell and a Latin letter are not lock inputs, so each could follow a ZWNJ raw. A rune without an entry is a lock input like any other."""
        rule = replace(FakeRule("qsIt", None, None, None, "qsIt.sole"), **{slot: ("qsTea", raw)})
        with pytest.raises(
            emit_gsub.EmitError,
            match=f"lookahead slot {slot[-1]} names {re.escape(raw)}, which the ZWNJ lock does not replace.*fault in the emitter or the crate",
        ):
            check(rule)
        members = ("qsTea", "qsTea.ss03", "qsTea_qsOy", "periodcentered", "space", "uni200C")
        check(replace(rule, **{slot: members}))

    def test_a_backtrack_on_a_lock_output_raises_unless_it_names_the_zwnj(self, check):
        for lock_output in ("qsTea.noentry", "qsTea.ss03.noentry", "qsTea_qsOy.noentry"):
            rule = FakeRule(lock_output, ("qsMay.loop",), ("qsIt",), None, "qsTea.full.locked")
            with pytest.raises(
                emit_gsub.EmitError, match="its input is a ZWNJ lock output.*fault in the crate"
            ):
                check(rule)
            for backtrack in (None, ("uni200C",), ("qsMay.loop", "uni200C")):
                check(replace(rule, backtrack=backtrack))

    def test_a_backtrack_on_a_lock_input_passes(self, check):
        """A lock input is its lock output after a ZWNJ, so its own rules never meet a ZWNJ before it, with or without an entry on its rune."""
        rule = FakeRule("qsTea", ("qsMay.loop",), ("qsIt",), None, "qsTea.full")
        check(rule, replace(rule, input_glyph="qsTea.ss03"), replace(rule, input_glyph="qsTea_qsOy"))

    @pytest.mark.parametrize("backtrack", [None, ("qsMay.loop",), ("uni200C",)])
    @pytest.mark.parametrize("raw", ["qsTea.ss10", "qsTea.full", "a"])
    def test_an_input_the_lock_does_not_replace_raises(self, check, raw, backtrack):
        """No rune edit makes such an input: the lock's input class is every rune and marker copy. A rule for one means the class and the tables disagree."""
        rule = FakeRule(raw, backtrack, ("qsIt",), None, "qsTea.full")
        with pytest.raises(
            emit_gsub.EmitError,
            match="its input is neither a ZWNJ lock input nor a lock output.*fault in the emitter or the crate",
        ):
            check(rule)

    @pytest.mark.parametrize("glyph", ["space", "periodcentered"])
    @pytest.mark.parametrize("slot", ["backtrack", "look1", "look2", "look3", "look4"])
    def test_a_class_that_names_a_boundary_glyph_without_the_zwnj_raises(self, check, slot, glyph):
        rule = replace(FakeRule("qsMay", None, None, None, "qsMay.loop"), **{slot: (glyph,)})
        with pytest.raises(emit_gsub.EmitError, match=f"names {glyph} but not uni200C"):
            check(rule)
        check(replace(rule, **{slot: (glyph, "uni200C")}))

    def test_emit_gsub_refuses_a_rule_that_could_match_across_a_zwnj(self, spec, glyphs, monkeypatch):
        """The emitter checks the rows it ships. A lookahead class that names the rune without an entry passes, since the lock replaces it; one that names a settled cell, which the lock does not replace, is refused. The guard sweep is stubbed to block no ligature, which keeps the crate out of the test; settlement does not read it."""
        monkeypatch.setattr(kernel_exec, "guard_sweep", lambda _spec: defaultdict(bool))
        rules = _rules(spec, glyphs)
        it_ex = glyphs[CellId("qsIt", "sole", None, "baseline", ())].name
        entryless = FakeRule("qsIt", None, ("qsTea_qsOy",), None, it_ex)
        emit_gsub.emit_gsub(spec, {frozenset(): FakeDecision([*rules, entryless])}, glyphs=glyphs)
        across = FakeRule("qsIt", None, (it_ex,), None, it_ex)
        with pytest.raises(emit_gsub.EmitError, match=f"lookahead slot 1 names {re.escape(it_ex)}"):
            emit_gsub.emit_gsub(spec, {frozenset(): FakeDecision([*rules, across])}, glyphs=glyphs)


class TestNoLookaheadGap:
    """`emit_gsub._assert_no_lookahead_gap`: a rule's line lists the classes of its set slots one after another, so a rule with a free slot before a set one would ship reading the wrong letter."""

    @pytest.mark.parametrize(
        ("slots", "refusal"),
        [
            ({"look2": ("qsTea",)}, "slot 2 is set and slot 1 is free"),
            ({"look1": ("qsTea",), "look3": ("qsTea",)}, "slot 3 is set and slot 2 is free"),
            (
                {"look1": ("qsTea",), "look2": ("qsTea",), "look4": ("qsTea",)},
                "slot 4 is set and slot 3 is free",
            ),
        ],
    )
    def test_a_free_slot_before_a_set_one_raises(self, spec, glyphs, slots, refusal):
        it_ex = glyphs[CellId("qsIt", "sole", None, "baseline", ())].name
        rule = replace(FakeRule("qsIt", None, None, None, it_ex), **slots)
        with pytest.raises(emit_gsub.EmitError, match=refusal):
            emit_gsub.emit_gsub(spec, {frozenset(): FakeDecision([rule])}, glyphs=glyphs)
        filled = replace(rule, look1=("qsTea",), look2=("qsTea",), look3=("qsTea",))
        emit_gsub.emit_gsub(spec, {frozenset(): FakeDecision([filled])}, glyphs=glyphs)


class TestEmitGpos:
    def test_the_gpos_text_is_the_curs_feature_then_the_kern_lookup(self, spec, glyphs):
        """The kern recompile reads the kern lookup apart from the `curs` feature it follows (engine/build-rs/src/kern_compile.rs), and no kern plan reaches the `curs` feature."""
        curs = emit_gpos.emit_curs(glyphs, spec=spec)
        assert emit_gpos.emit_gpos(glyphs, spec=spec) == curs
        assert emit_gpos.emit_gpos(glyphs, spec=spec, kern=emit_gpos.KernPlan()) == curs
        assert emit_gpos.join_gpos(curs, "kerned\n") == curs + "\nkerned\n"

    def test_four_height_lookups_emitted(self, spec, glyphs):
        curs = emit_gpos.emit_gpos(glyphs, spec=spec)
        for y in (0, 5, 6, 8):
            assert f"lookup qs_cursive_y{y} {{" in curs

    def test_a_height_with_no_curs_lookup_is_refused(self, spec, glyphs):
        """An anchor at a height `CURS_HEIGHT_YS` does not list would get no lookup, so the emitter refuses it."""
        cell = CellId("qsMay", "loop", None, "x-height", ())
        raised = replace(glyphs[cell], exit=(5, 7))
        with pytest.raises(
            emit_gsub.EmitError, match=r"a cursive exit at \(5, 7\): CURS_HEIGHT_YS lists 0, 5"
        ):
            emit_gpos.cursive_registrations({**glyphs, cell: raised}, spec=spec)

    def test_anchor_coordinates_in_the_drawn_frame(self, spec, glyphs):
        curs = emit_gpos.emit_gpos(glyphs, spec=spec)
        record = glyphs[CellId("qsMay", "loop", None, "x-height", ())]
        assert f"pos cursive {record.name} <anchor NULL> <anchor 300 250>;" in curs

    def test_cross_height_cells_get_null_anchors(self, spec, glyphs):
        curs = emit_gpos.emit_gpos(glyphs, spec=spec)
        record = glyphs[CellId("qsIt", "sole", "x-height", "baseline", ())]
        y0 = curs.split("lookup qs_cursive_y0 {")[1].split("}")[0]
        y5 = curs.split("lookup qs_cursive_y5 {")[1].split("}")[0]
        assert f"pos cursive {record.name} <anchor NULL> <anchor 100 0>;" in y0
        assert f"pos cursive {record.name} <anchor 50 250> <anchor NULL>;" in y5

    def test_entry_curs_only_gets_a_coverage_only_registration(self, spec, glyphs):
        curs = emit_gpos.emit_gpos(glyphs, spec=spec)
        record = glyphs[CellId("qsTea", "half", None, "x-height", ())]
        y8 = curs.split("lookup qs_cursive_y8 {")[1].split("}")[0]
        assert f"pos cursive {record.name} <anchor 50 400> <anchor NULL>;" in y8

    def test_locked_copy_gets_a_null_null_registration(self, spec, glyphs):
        curs = emit_gpos.emit_gpos(glyphs, spec=spec)
        record = glyphs[CellId("qsTea", "full", None, None, ("locked",))]
        for y in (0, 5, 8):
            block = curs.split(f"lookup qs_cursive_y{y} {{")[1].split("}")[0]
            assert f"pos cursive {record.name} <anchor NULL> <anchor NULL>;" in block


class TestLateFormationGuardLines:
    """The FEA for the late-formation guard over the mini fixture spec, whose qsDay_qsUtter ligature is the guard's worked example. qsTea_qsOy is never blocked there, so it stays in the plain type-4 lookup."""

    def test_guarded_ligature_moves_to_its_own_contextual_lookup(self, spec, guard_verdicts):
        registry = emit_gsub._ClassRegistry()
        guarded, plain, ignores, _rows, _pairs = emit_gsub._formation_lines(spec, registry, guard_verdicts)
        assert "    sub qsTea qsOy by qsTea_qsOy;" in plain
        assert all("qsDay" not in line for line in plain)
        assert all("qsUtter" not in line for line in plain)
        assert "    sub qsDay' qsUtter' by qsDay_qsUtter;" in guarded
        assert guarded[-1] == "    sub qsDay' qsUtter' by qsDay_qsUtter;"
        letters = sorted(name for name, rune in spec.runes.items() if not rune.sequence)
        seconds = [RightToken("letter", name) for name in letters] + [EDGE, SPACE, ZWNJ, NAMER_DOT]
        full_followers = [
            follower
            for follower in letters
            if all(
                guard_verdicts[("qsDay_qsUtter", RightToken("letter", follower), second)]
                for second in seconds
            )
        ]
        assert full_followers == ["qsLow"]
        one_slot = f"    ignore sub qsDay' qsUtter' {' '.join(full_followers)};"
        assert one_slot in guarded
        assert one_slot.strip() in ignores
        # A one-member guard set is inlined by _ClassRegistry.ref, so the mini spec defines no class for it.
        assert not [line for line in registry.definitions if "qs_form_guard" in line]
        assert guarded.index("    sub qsDay' qsUtter' uni200C by qsDay_qsUtter;") < guarded.index(one_slot)
        see_partly_blocked = [
            "    ignore sub qsDay' qsUtter' qsSee uni200C;",
            "    sub qsDay' qsUtter' qsSee qsLow by qsDay_qsUtter;",
        ]
        for line in see_partly_blocked:
            assert line in guarded
        assert guarded.index(see_partly_blocked[0]) < guarded.index(see_partly_blocked[1])
        assert guarded.index(see_partly_blocked[1]) < guarded.index(one_slot)
        blanket = "    ignore sub qsDay' qsUtter' qsSee;"
        assert blanket in guarded
        assert guarded.index(blanket) > guarded.index(see_partly_blocked[1])
        assert guarded.index(blanket) < guarded.index("    sub qsDay' qsUtter' by qsDay_qsUtter;")
        assert "ignore sub qsDay' qsUtter' qsSee;" in ignores
        assert "ignore sub qsDay' qsUtter' qsSee uni200C;" in ignores

    def test_letter_blocked_follower_gets_a_two_slot_ignore(self, spec, guard_verdicts):
        """A following ·Tea blocks the ligature only when a second ·Tea follows it, so it compiles to the two-slot ignore `qsTea qsTea` instead of joining the one-slot guard class. The shipped alphabet does not reach this branch."""
        registry = emit_gsub._ClassRegistry()
        guarded, _plain, ignores, _rows, _pairs = emit_gsub._formation_lines(spec, registry, guard_verdicts)
        letters = sorted(name for name, rune in spec.runes.items() if not rune.sequence)
        blocked_seconds = [
            second
            for second in letters
            if guard_verdicts[
                (
                    "qsDay_qsUtter",
                    RightToken("letter", "qsTea"),
                    RightToken("letter", second),
                )
            ]
        ]
        assert blocked_seconds == ["qsTea"]
        assert "    ignore sub qsDay' qsUtter' qsTea qsTea;" in guarded
        assert "ignore sub qsDay' qsUtter' qsTea qsTea;" in ignores
        assert not [line for line in guarded if line == "    ignore sub qsDay' qsUtter' qsTea;"]
        assert guarded.index("    sub qsDay' qsUtter' qsTea uni200C by qsDay_qsUtter;") < guarded.index(
            "    ignore sub qsDay' qsUtter' qsTea qsTea;"
        )

    @pytest.mark.parametrize(
        ("plain", "refused"),
        [
            (("qsIt", "qsDay"), True),
            (("qsIt", "qsPea", "qsDay"), True),
            (("qsUtter", "qsIt"), False),
            (("qsTea", "qsOy"), False),
            (("qsDay", "qsEat"), False),
        ],
    )
    def test_a_guarded_ligature_that_starts_inside_a_plain_one_raises(self, spec, plain, refused):
        """The guarded lookup runs over the whole text before the plain one, so it would take the plain ligature's letters first, where settlement forms the two from the left."""
        name = "_".join(plain)
        guarded = [emit_gsub.FormationRow(("qsDay", "qsUtter"), (), "qsDay_qsUtter")]
        if not refused:
            emit_gsub._check_formation_order(spec, [(plain, name)], guarded)
            return
        with pytest.raises(
            emit_gsub.EmitError,
            match=f"the guarded formation of qsDay_qsUtter .* starts at qsDay inside the plain formation of {name} ",
        ):
            emit_gsub._check_formation_order(spec, [(plain, name)], guarded)

    @pytest.mark.parametrize(
        ("lookahead", "refused"),
        [
            ((("qsLow", "qsTea"),), True),
            ((("qsTea",), ("qsSee",)), True),
            ((("qsLow",),), False),
            ((("uni200C",),), False),
        ],
    )
    def test_a_guarded_ligature_that_starts_where_a_guard_blocks_another_raises(
        self, spec, lookahead, refused
    ):
        """The `ignore sub` row that blocks ·Day+Utter takes both its letters, so the font would never try ·Utter+Tea at the ·Utter, where settlement leaves ·Day bare and forms it."""
        slots = tuple(frozenset(members) for members in lookahead)
        guarded = [
            emit_gsub.FormationRow(("qsDay", "qsUtter"), slots, None),
            emit_gsub.FormationRow(("qsDay", "qsUtter"), (), "day"),
            emit_gsub.FormationRow(("qsUtter", "qsTea"), (), "tea"),
        ]
        if not refused:
            emit_gsub._check_formation_order(spec, [], guarded)
            return
        with pytest.raises(
            emit_gsub.EmitError, match="the guard of day .* blocks it where tea .* starts at the qsUtter"
        ):
            emit_gsub._check_formation_order(spec, [], guarded)

    def test_a_doubled_guarded_ligature_that_blocks_before_its_own_letter_raises(self, spec):
        def check(follower):
            blocked = emit_gsub.FormationRow(("qsTea", "qsTea"), (frozenset({follower}),), None)
            forms = emit_gsub.FormationRow(("qsTea", "qsTea"), (), "double")
            emit_gsub._check_formation_order(spec, [], [blocked, forms])

        check("qsLow")
        with pytest.raises(emit_gsub.EmitError, match="the guard of double .* blocks it where double "):
            check("qsTea")

    def test_a_ligature_whose_sequence_takes_a_ligature_raises(self, spec, glyphs):
        nested = replace(spec.runes["qsTea_qsOy"], sequence=("qsDay_qsUtter", "qsOy"))
        fed = replace(spec, runes={**spec.runes, "qsTea_qsOy": nested})
        with pytest.raises(
            emit_gsub.EmitError, match="the formation of qsTea_qsOy takes qsDay_qsUtter, which is itself"
        ):
            emit_gsub.emit_gsub(fed, {frozenset(): FakeDecision(_rules(spec, glyphs))}, glyphs=glyphs)

    def test_the_emitter_checks_the_ligatures_it_forms(self, spec, glyphs):
        """·Tea+Oy respelled to end in the letter ·Day+Utter begins with."""
        respelled = replace(spec.runes["qsTea_qsOy"], sequence=("qsTea", "qsDay"))
        overlapping = replace(spec, runes={**spec.runes, "qsTea_qsOy": respelled})
        with pytest.raises(
            emit_gsub.EmitError, match="starts at qsDay inside the plain formation of qsTea_qsOy"
        ):
            emit_gsub.emit_gsub(overlapping, {frozenset(): FakeDecision(_rules(spec, glyphs))}, glyphs=glyphs)

    def test_utter_second_slot_releases_uniformly(self, spec, guard_verdicts):
        """The alternate ·Utter's x-height entry scope names qsDay_qsUtter beside qsUtter, so the formed ligature joins a following ·Utter wherever the unformed pair could. The ligature therefore always forms before ·Utter, and the guard emits no rows with ·Utter in the second slot."""
        registry = emit_gsub._ClassRegistry()
        guarded, _plain, _ignores, _rows, _pairs = emit_gsub._formation_lines(spec, registry, guard_verdicts)
        utter_second = [line for line in guarded if "qsDay' qsUtter' qsUtter" in line]
        assert utter_second == []

    def test_a_guarded_sequence_that_begins_another_is_refused(self, spec):
        """Every guarded ligature's rows invoke one nested ligature lookup, where the longest ligature that matches forms, so the emitter refuses a guarded sequence that begins another guarded one's, whichever ligature comes first. The guarded lookup runs before the plain one, so it refuses a guarded sequence that begins a plain one's too; a plain sequence may begin a guarded one's."""
        parts = ("qsDay", "qsUtter", "qsTea")
        longer = replace(spec.runes["qsTea_qsOy"], sequence=parts)
        spec = replace(spec, runes={**spec.runes, "qsTea_qsOy": longer})

        def formed(guarded: set[str]):
            verdicts = defaultdict(bool)
            letters = [name for name, rune in spec.runes.items() if not rune.sequence]
            for name in guarded:
                for second in [RightToken("letter", name) for name in letters] + [
                    EDGE,
                    SPACE,
                    ZWNJ,
                    NAMER_DOT,
                ]:
                    verdicts[(name, RightToken("letter", "qsLow"), second)] = True
            return emit_gsub._formation_lines(spec, emit_gsub._ClassRegistry(), verdicts)

        formed({"qsTea_qsOy"})
        with pytest.raises(
            emit_gsub.EmitError,
            match=r"qsDay_qsUtter \(qsDay qsUtter\) begins the plain one of qsTea_qsOy \(qsDay qsUtter qsTea\)",
        ):
            formed({"qsDay_qsUtter"})
        with pytest.raises(
            emit_gsub.EmitError,
            match=r"qsDay_qsUtter \(qsDay qsUtter\) begins that of qsTea_qsOy \(qsDay qsUtter qsTea\)",
        ):
            formed({"qsDay_qsUtter", "qsTea_qsOy"})

    def test_emission_reads_one_crate_sweep(self, spec, glyphs, guard_verdicts, monkeypatch):
        """`emit_gsub` calls `kernel_exec.guard_sweep` once per spec and reads every guarded row from that result, instead of calling it per ligature or per window."""
        sweeps = []

        def crate_guard(received_spec):
            sweeps.append(received_spec)
            return guard_verdicts

        monkeypatch.setattr(kernel_exec, "guard_sweep", crate_guard)
        plan = emit_gsub.emit_gsub(spec, {frozenset(): FakeDecision(_rules(spec, glyphs))}, glyphs=glyphs)
        assert plan.formation_guarded_rows
        assert sweeps == [spec]
