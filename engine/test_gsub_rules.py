"""Tests for `engine/fixtures/gsub_rules.py`, the fontTools reader of a compiled GSUB's settlement rules the mini-font tests and the read-back fixture writer use, over lookups built by hand: a dispatch's outer rules read back as buckets, consecutive pieces of one refined rule as one, and what is no dispatch, no chained-context lookup or no rule of one input slot refused."""

import pytest

from engine.fixtures import gsub_rules

GLYPHS = ["A", "B", "C", "D", "A.alt1", "A.alt2", "A.alt3", "B.alt1", "uni200C", "space"]


def _a_rule(lookahead, outcome, backtrack=()):
    """A hand-built rule with input glyph A and one record at sequence index 0 naming lookup `outcome`."""
    return gsub_rules.LogicalRule(backtrack, frozenset({"A"}), lookahead, ((0, outcome),))


def _format3_lookup(rules):
    """A type-6 lookup that holds each rule in a format-3 subtable of its own, built from otTables."""
    ot = gsub_rules.ot()
    order = {glyph: index for index, glyph in enumerate(GLYPHS)}
    subtables = []
    for rule in rules:
        subtable = ot.ChainContextSubst()
        subtable.Format = 3
        for attribute, sets in (
            ("BacktrackCoverage", rule.backtrack),
            ("InputCoverage", (rule.input,)),
            ("LookAheadCoverage", rule.lookahead),
        ):
            coverages = []
            for glyphs in sets:
                coverage = ot.Coverage()
                coverage.glyphs = sorted(glyphs, key=order.__getitem__)
                coverages.append(coverage)
            setattr(subtable, attribute, coverages)
        subtable.SubstLookupRecord = []
        for sequence_index, lookup_index in rule.records:
            record = ot.SubstLookupRecord()
            record.SequenceIndex = sequence_index
            record.LookupListIndex = lookup_index
            subtable.SubstLookupRecord.append(record)
        subtables.append(subtable)
    lookup = ot.Lookup()
    lookup.LookupType = 6
    lookup.LookupFlag = 0
    lookup.SubTable = subtables
    lookup.SubTableCount = len(subtables)
    return lookup


def _single_lookup(mapping, extension=False):
    """A single-substitution lookup of `mapping`, Extension-wrapped when `extension`."""
    ot = gsub_rules.ot()
    subtable = ot.SingleSubst()
    subtable.mapping = dict(mapping)
    lookup = ot.Lookup()
    lookup.LookupFlag = 0
    if extension:
        wrapper = ot.ExtensionSubst()
        wrapper.Format = 1
        wrapper.ExtensionLookupType = 1
        wrapper.ExtSubTable = subtable
        lookup.LookupType = 7
        lookup.SubTable = [wrapper]
    else:
        lookup.LookupType = 1
        lookup.SubTable = [subtable]
    lookup.SubTableCount = 1
    return lookup


def _hand_dispatch(outer_rules):
    """A LookupList built by hand: a single substitution of A, the outer lookup of `outer_rules` at index 1, a nested lookup holding A' [B] at 2 and one holding A' with no lookahead at 3, and an Extension-wrapped single substitution at 4."""
    one = frozenset
    return [
        _single_lookup({"A": "A.alt1"}),
        _format3_lookup(outer_rules),
        _format3_lookup([_a_rule((one({"B"}),), 0)]),
        _format3_lookup([_a_rule((), 0)]),
        _single_lookup({"A": "A.alt2"}, extension=True),
    ]


# Outer rules of `_hand_dispatch` that are no dispatch on the glyph after the input, by what is wrong with each.
NOT_A_DISPATCH = {
    "backtrack": _a_rule((frozenset({"B"}),), 2, (frozenset({"C"}),)),
    "two-lookahead-slots": _a_rule((frozenset({"B"}), frozenset({"C"})), 2),
    "two-records": gsub_rules.LogicalRule((), frozenset({"A"}), (frozenset({"B"}),), ((0, 2), (0, 3))),
    "no-record": gsub_rules.LogicalRule((), frozenset({"A"}), (frozenset({"B"}),), ()),
    "nonzero-sequence-index": gsub_rules.LogicalRule((), frozenset({"A"}), (frozenset({"B"}),), ((1, 2),)),
    "names-the-outer-lookup": _a_rule((frozenset({"B"}),), 1),
    "out-of-range": _a_rule((frozenset({"B"}),), 5),
    "names-a-single-substitution": _a_rule((frozenset({"B"}),), 0),
    "names-an-extension-single-substitution": _a_rule((frozenset({"B"}),), 4),
}


class TestTheReader:
    def test_per_glyph_buckets_reads_a_hand_built_dispatch(self):
        """Outer rules built by hand rather than by the packer: two that name the nested lookup at 2, over {B} and {C}, as the pieces of one refined rule are written, and one with no lookahead that names the nested lookup at 3, decompile as two buckets, the first with the union of the two pieces' followers, each with the rules its nested lookup holds for A."""
        one = frozenset
        lookups = _hand_dispatch([_a_rule((one({"B"}),), 2), _a_rule((one({"C"}),), 2), _a_rule((), 3)])

        assert gsub_rules.per_glyph_buckets(lookups, 1) == {
            "A": [(one({"B", "C"}), 2, [_a_rule((one({"B"}),), 0)]), (None, 3, [_a_rule((), 0)])]
        }

    def test_per_glyph_buckets_joins_only_consecutive_rules_that_have_followers(self):
        """Outer rules that name one nested lookup are one bucket only when they are consecutive and each has a lookahead: a shaper tries a rule between them before the later one, and a rule with no lookahead matches any follower. Here the rules over {B} and {D} name the nested lookup at 2 on either side of one over {C} that names the lookup at 3, and a last rule with no lookahead names the lookup at 2 again, so each is a bucket of its own."""
        one = frozenset
        at_2, at_3 = [_a_rule((one({"B"}),), 0)], [_a_rule((), 0)]
        lookups = _hand_dispatch(
            [_a_rule((one({"B"}),), 2), _a_rule((one({"C"}),), 3), _a_rule((one({"D"}),), 2), _a_rule((), 2)]
        )

        assert gsub_rules.per_glyph_buckets(lookups, 1) == {
            "A": [(one({"B"}), 2, at_2), (one({"C"}), 3, at_3), (one({"D"}), 2, at_2), (None, 2, at_2)]
        }

    @pytest.mark.parametrize("case", sorted(NOT_A_DISPATCH))
    def test_per_glyph_buckets_refuses_an_outer_rule_that_is_no_dispatch(self, case):
        lookups = _hand_dispatch([NOT_A_DISPATCH[case], _a_rule((), 3)])

        with pytest.raises(gsub_rules.PackError):
            gsub_rules.per_glyph_buckets(lookups, 1)

    @pytest.mark.parametrize("index", [0, 4])
    def test_per_glyph_buckets_refuses_a_lookup_that_is_not_chained_context(self, index):
        """A single substitution, bare or Extension-wrapped, is no dispatched lookup, and the refusal is a `PackError`."""
        with pytest.raises(gsub_rules.PackError):
            gsub_rules.per_glyph_buckets(_hand_dispatch([_a_rule((), 3)]), index)

    @pytest.mark.parametrize(("fault", "slots"), [("two-input-slots", 2), ("no-input-slot", 0)])
    def test_a_rule_without_exactly_one_input_slot_refuses_to_decompile(self, fault, slots):
        """A `LogicalRule` has one input set, so a format-3 rule with a second input slot, which reads the glyph after the input as a lookahead slot does, or with none cannot be read as one, and `per_glyph_sequences` refuses the lookup that holds it with a `PackError` that says how many input slots the rule has."""
        lookup = _format3_lookup([_a_rule((frozenset({"B"}),), 0)])
        assert gsub_rules.per_glyph_sequences(lookup) == {"A": [_a_rule((frozenset({"B"}),), 0)]}
        subtable = lookup.SubTable[0]
        subtable.InputCoverage = subtable.InputCoverage * 2 if fault == "two-input-slots" else []
        with pytest.raises(gsub_rules.PackError, match=f"format-3 rule has {slots} input slots"):
            gsub_rules.per_glyph_sequences(lookup)
