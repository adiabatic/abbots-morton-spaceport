"""Round-trip tests for pack_gsub, which repacks a lookup's per-rule format-3 chained-context subtables (the shape feaLib compiles most `qs_settle` rules to) into format-2 groups. The packed font must shape every string in `PROBES` the same, choose the same substitution as the unpacked font in every context (`_first_matches`), reference no class 0, leave the inner lookups unchanged, and pack deterministically.

`FEA` covers the cases that constrain packing: several rules on the same input glyph whose order matters, overlapping but unequal lookahead classes, which their group cuts into atoms, a rule with backtrack, a ZWNJ-lookahead row ordered first, a no-lookahead fallback row, and a rule whose own lookahead sets overlap without being equal. Each rule refines into the pieces of the atoms of the format-2 group that holds it, and a group holds one family's rules. A rule whose own sets would need ZWNJ cut out of a slot short of the farthest on its side stays whole in format 3, and the font shapes the same across a ZWNJ. `_mixed_font` puts an existing format-2 subtable between format-3 runs; it must stay an ordered barrier through packing and serialization, and a multi-input rule in it disqualifies the lookup. `FEA_NAMED` writes the seven `FEA` rules with each outcome as a `lookup NAME` reference to a standalone single substitution, the form `qs_settle` uses, and must pack and shape the same as the inline form.
"""

import io
import struct
from copy import copy
from itertools import product

import pytest

from engine.pipeline import pack_gsub

GLYPHS = ["A", "B", "C", "D", "A.alt1", "A.alt2", "A.alt3", "B.alt1", "uni200C", "space"]
CMAP = {ord("A"): "A", ord("B"): "B", ord("C"): "C", ord("D"): "D", 0x200C: "uni200C", 0x20: "space"}

FEA = """
lookup t_settle useExtension {
    sub A' uni200C by A.alt3;
    sub B A' [B C] by A.alt1;
    sub A' [B D] [B] by A.alt1;
    sub A' [B C] by A.alt2;
    sub A' [B D] by A.alt3;
    sub B' [C] by B.alt1;
    sub B' by B.alt1;
} t_settle;
feature calt {
    lookup t_settle;
} calt;
"""

FEA_NAMED = """
lookup t_out_0 {
    sub A by A.alt3;
} t_out_0;
lookup t_out_1 {
    sub A by A.alt1;
} t_out_1;
lookup t_out_2 {
    sub A by A.alt2;
} t_out_2;
lookup t_out_3 {
    sub B by B.alt1;
} t_out_3;
lookup t_settle useExtension {
    sub A' lookup t_out_0 uni200C;
    sub B A' lookup t_out_1 [B C];
    sub A' lookup t_out_1 [B D] [B];
    sub A' lookup t_out_2 [B C];
    sub A' lookup t_out_0 [B D];
    sub B' lookup t_out_3 [C];
    sub B' lookup t_out_3;
} t_settle;
feature calt {
    lookup t_settle;
} calt;
"""

PROBES = [
    "AB",
    "AC",
    "AD",
    "AA",
    "BAC",
    "BAB",
    "BC",
    "BD",
    "B",
    "A‌B",
    "A B",
    "ABCD",
    "BACD",
    "ABB",
    "ABC",
    "ADB",
    "ADC",
    "ABDB",
]


def _build_font(fea=FEA):
    from fontTools.feaLib.builder import addOpenTypeFeaturesFromString
    from fontTools.fontBuilder import FontBuilder
    from fontTools.pens.ttGlyphPen import TTGlyphPen

    builder = FontBuilder(1000)
    order = [".notdef"] + GLYPHS
    builder.setupGlyphOrder(order)
    builder.setupCharacterMap(CMAP)
    pen = TTGlyphPen(None)
    empty = pen.glyph()
    builder.setupGlyf({name: empty for name in order})
    builder.setupHorizontalMetrics({name: (500, 0) for name in order})
    builder.setupHorizontalHeader(ascent=800, descent=-200)
    builder.setupNameTable({"familyName": "PackTest", "styleName": "Regular"})
    builder.setupOS2()
    builder.setupPost()
    addOpenTypeFeaturesFromString(builder.font, fea)
    builder.font.recalcTimestamp = False
    builder.font["head"].created = 0  # pyright: ignore[reportAttributeAccessIssue]
    builder.font["head"].modified = 0
    return builder.font


def _shape_all(font, tmp_path, probes=PROBES):
    import uharfbuzz as hb

    font_path = tmp_path / "pack-test.otf"
    font.save(str(font_path))
    face = hb.Face(hb.Blob.from_file_path(str(font_path)))
    hb_font = hb.Font(face)
    shaped = {}
    for probe in probes:
        buf = hb.Buffer()
        buf.add_str(probe)
        buf.guess_segment_properties()
        hb.shape(hb_font, buf, {"calt": True})
        shaped[probe] = [hb_font.glyph_to_string(info.codepoint) for info in buf.glyph_infos]
    return shaped


def _class_def_formats(font):
    """Read, from the bytes `font` saves, the format of the backtrack, input and lookahead ClassDef of every format-2 chained-context subtable in GSUB, as one (backtrack, input, lookahead) triple per subtable, with None for a ClassDef that classes no glyph. fontTools forgets a ClassDef's format once it has read it, so this follows the offsets itself."""
    from fontTools.ttLib import TTFont

    buffer = io.BytesIO()
    font.save(buffer)
    gsub = TTFont(io.BytesIO(buffer.getvalue())).getTableData("GSUB")

    def uint16s(offset, count):
        return struct.unpack_from(f">{count}H", gsub, offset)

    (lookup_list,) = uint16s(8, 1)
    formats = []
    for lookup_offset in uint16s(lookup_list + 2, uint16s(lookup_list, 1)[0]):
        lookup = lookup_list + lookup_offset
        lookup_type, _flag, count = uint16s(lookup, 3)
        for subtable_offset in uint16s(lookup + 6, count):
            subtable, kind = lookup + subtable_offset, lookup_type
            if kind == 7:
                _format, kind, extension = struct.unpack_from(">HHL", gsub, subtable)
                subtable += extension
            if kind == 6 and uint16s(subtable, 1)[0] == 2:
                heads = [uint16s(subtable + offset, 2) for offset in uint16s(subtable + 4, 3)]
                formats.append(tuple(None if head == (2, 0) else head[0] for head in heads))
    return formats


def _settle_lookup(font):
    """The font's one chained-context lookup, Extension-wrapped or not."""
    lookups = font["GSUB"].table.LookupList.Lookup
    return next(
        lookup
        for lookup in lookups
        if lookup.LookupType == 6 or (lookup.LookupType == 7 and lookup.SubTable[0].ExtensionLookupType == 6)
    )


def _resolved_sequences(font):
    """Return `per_glyph_sequences` with each record replaced by the glyph its inner lookup substitutes, so that two fonts whose LookupLists are numbered differently can be compared."""
    lookups = font["GSUB"].table.LookupList.Lookup
    resolved = {}
    for glyph, rules in pack_gsub.per_glyph_sequences(_settle_lookup(font)).items():
        resolved[glyph] = []
        for rule in rules:
            outcomes = []
            for _sequence_index, lookup_index in rule.records:
                subtable = lookups[lookup_index].SubTable[0]
                outcomes.append(getattr(subtable, "ExtSubTable", subtable).mapping[glyph])
            resolved[glyph].append((rule.backtrack, rule.input, rule.lookahead, tuple(outcomes)))
    return resolved


def _first_matches(lookup, glyphs=GLYPHS):
    """Map every context the lookup's rules can read to the records of the first rule that matches it: for each input glyph, every backtrack and lookahead of the glyphs in `glyphs`, as long as the longest rule reads, and every shorter one, which stands for a buffer edge. Two lookups with the same map choose the same substitution in every context of those glyphs read as plain glyph positions, however their rules are split or grouped. HarfBuzz also skips a ZWNJ that a context slot does not hold, which this map does not model; the tests shape that through HarfBuzz."""
    sequences = pack_gsub.per_glyph_sequences(lookup)
    rules = [rule for glyph_rules in sequences.values() for rule in glyph_rules]
    backtrack_depth = max((len(rule.backtrack) for rule in rules), default=0)
    lookahead_depth = max((len(rule.lookahead) for rule in rules), default=0)
    contexts = [
        (backtrack, lookahead)
        for backtrack_length in range(backtrack_depth + 1)
        for backtrack in product(glyphs, repeat=backtrack_length)
        for lookahead_length in range(lookahead_depth + 1)
        for lookahead in product(glyphs, repeat=lookahead_length)
    ]
    matches = {}
    for glyph, glyph_rules in sequences.items():
        for backtrack, lookahead in contexts:
            for rule in glyph_rules:
                if (
                    len(rule.backtrack) <= len(backtrack)
                    and len(rule.lookahead) <= len(lookahead)
                    and all(member in slot for member, slot in zip(backtrack, rule.backtrack))
                    and all(member in slot for member, slot in zip(lookahead, rule.lookahead))
                ):
                    matches[(glyph, backtrack, lookahead)] = rule.records
                    break
    return matches


def _lookup_part(lookup, subtables):
    part = copy(lookup)
    part.SubTable = subtables
    part.SubTableCount = len(subtables)
    return part


def _mixed_font():
    font = _build_font()
    lookup = _settle_lookup(font)
    original = list(lookup.SubTable)
    middle = _lookup_part(lookup, original[3:4])
    pack_gsub.pack_lookup(middle, font.getGlyphOrder())
    assert len(middle.SubTable) == 1
    barrier = middle.SubTable[0]
    assert barrier.ExtSubTable.Format == 2
    lookup.SubTable = original[:3] + [barrier] + original[4:]
    lookup.SubTableCount = len(lookup.SubTable)
    return font, barrier


@pytest.fixture(scope="module")
def packed_pair(tmp_path_factory):
    tmp_path = tmp_path_factory.mktemp("pack-gsub")
    unpacked = _build_font()
    reference = _shape_all(unpacked, tmp_path)
    packed = _build_font()
    stats = pack_gsub.pack_font(packed, min_subtables=2)
    return unpacked, packed, stats, reference, tmp_path


class TestPackGsub:
    @pytest.mark.parametrize("kept", [False, True])
    def test_smaller_stream_inserts_before_groups_its_later_rules_can_share(self, kept):
        """A stream's first rule that no group takes, or whose own sets need a cut that keeps it whole in format 3, goes at the beginning, before the larger stream's group of the same family, so the stream's later rule can still join that group. The larger stream's nearer lookahead slot holds the atom {B, uni200C}, which no group cuts: the A.alt1 rule over {B} cuts it and joins no group, and the A.alt1 rule whose second of three lookahead slots holds B, C and uni200C needs a cut there itself. The A.alt1 rule over {B, uni200C} and {C} would need that cut in the new group, so it joins the larger stream's group."""
        one = frozenset
        zwnj = pack_gsub.ZWNJ
        larger = [
            pack_gsub.LogicalRule((), one({"A"}), lookahead, ((0, index),))
            for index, lookahead in enumerate(
                [(one({"B", zwnj}), one({"C"})), (one({"D"}),), (one({"B", zwnj}), one({"D"}))]
            )
        ]
        if kept:
            early = pack_gsub.LogicalRule(
                (), one({"A.alt1"}), (one({"B", zwnj}), one({"B", "C", zwnj}), one({"D"})), ((0, 3),)
            )
        else:
            early = pack_gsub.LogicalRule((), one({"A.alt1"}), (one({"B"}),), ((0, 3),))
        later = pack_gsub.LogicalRule((), one({"A.alt1"}), (one({"B", zwnj}), one({"C"})), ((0, 3),))
        format3 = object()
        order = {glyph: index for index, glyph in enumerate(GLYPHS)}

        groups = pack_gsub._group_rules(
            [(rule, None) for rule in larger] + [(early, format3), (later, None)], order
        )

        assert len(groups) == 2
        if kept:
            assert groups[0] is format3
        else:
            assert groups[0].rules == [early]
        assert groups[1].rules == larger + [later]

    def test_a_cut_makes_every_set_a_union_of_atoms(self):
        """A cut splits each atom the rule's sets touch by which of the sets hold its glyphs, keyed by the bit mask of those slots, with the atom's glyphs outside every set as the part keyed 0, and keys the glyphs no atom holds yet the same way. Every set is then a union of parts, and the counts are the parts in each slot."""
        one = frozenset
        side = pack_gsub._Partition()
        broad = (one({"B", "C", "D"}),)
        first = side.cut(broad)
        assert first is not None
        side.apply(first, broad, 0, lambda _held: [])
        (atom,) = side.atoms

        cut = side.cut((one({"C"}), one({"A", "D"})))

        assert cut is not None
        touched, counts = cut
        assert {
            key: {mask: one(glyphs) for mask, glyphs in parts.items()} for key, parts in touched.items()
        } == {
            atom: {0b01: one({"C"}), 0b10: one({"D"}), 0: one({"B"})},
            None: {0b10: one({"A"})},
        }
        assert counts == [1, 2]

    def test_a_cut_never_splits_a_zwnj_slot_short_of_the_farthest(self):
        """HarfBuzz skips a ZWNJ that a context slot does not hold, so a slot short of the farthest on its side that holds `uni200C` stays one part. A cut that would put two parts there is refused, and the atom such a slot holds is whole, so a later cut that would split it is refused too, while a set that holds all of it cuts nothing. The farthest slot may be cut."""
        one = frozenset
        zwnj = pack_gsub.ZWNJ
        side = pack_gsub._Partition()

        assert side.cut((one({"B", zwnj}), one({"B"}))) is None
        farthest = side.cut((one({"B"}), one({"B", zwnj})))
        assert farthest is not None and farthest[1] == [1, 2]

        held = (one({"B", zwnj}), one({"C"}))
        cut = side.cut(held)
        assert cut is not None
        side.apply(cut, held, 0, lambda _held: [])

        assert side.whole == {side.atom_of["B"]} == {side.atom_of[zwnj]}
        assert side.cut((one({"B"}),)) is None
        wider = side.cut((one({"B", "D", zwnj}),))
        assert wider is not None and wider[1] == [2]

    def test_a_group_refines_its_rules_over_its_own_atoms(self):
        """A group cuts its rules only by the sets of the rules it holds. A's rule cuts its own broad slot into {B} and {C, D}, and the A.alt1 rule that joins its group cuts {C, D} again, so the held rule is written in its place as three pieces in glyph order, ahead of the A.alt1 rule. Family B's rule over the same broad set has a group of its own and stays whole."""
        one = frozenset
        broad = one({"B", "C", "D"})
        rules = [
            pack_gsub.LogicalRule((one({"C"}),), one({"A"}), (one({"A"}), one({"B"}), broad), ((0, 3),)),
            pack_gsub.LogicalRule((), one({"A.alt1"}), (one({"C"}),), ((0, 4),)),
            pack_gsub.LogicalRule((), one({"B"}), (broad,), ((0, 5),)),
        ]
        order = {glyph: index for index, glyph in enumerate(GLYPHS)}

        groups = pack_gsub._group_rules([(rule, None) for rule in rules], order)

        first = rules[0]
        assert [group.rules for group in groups] == [
            [rules[2]],
            [
                pack_gsub.LogicalRule(
                    first.backtrack, first.input, (one({"A"}), one({"B"}), one({glyph})), first.records
                )
                for glyph in "BCD"
            ]
            + [rules[1]],
        ]

    def test_a_rule_joins_a_group_within_the_slack_and_starts_a_new_one_past_it(self, monkeypatch):
        """A rule joins a group when the pieces it adds there, its own and those of the held rules it cuts, exceed the pieces it takes alone by at most `REFINE_SLACK`. A's second rule cuts the first rule's broad slot in two, adding a piece of its own and one to the held rule, one more than alone, so it joins at a slack of 1 and starts a new group after the first at a slack of 0, where both rules stay whole."""
        one = frozenset
        rules = [
            pack_gsub.LogicalRule((), one({"A"}), (one({"B", "C", "D"}),), ((0, 0),)),
            pack_gsub.LogicalRule((), one({"A"}), (one({"C"}),), ((0, 1),)),
        ]
        order = {glyph: index for index, glyph in enumerate(GLYPHS)}

        monkeypatch.setattr(pack_gsub, "REFINE_SLACK", 1)
        joined = pack_gsub._group_rules([(rule, None) for rule in rules], order)
        monkeypatch.setattr(pack_gsub, "REFINE_SLACK", 0)
        apart = pack_gsub._group_rules([(rule, None) for rule in rules], order)

        first = rules[0]
        assert [group.rules for group in joined] == [
            [
                pack_gsub.LogicalRule((), first.input, (one({"B", "D"}),), first.records),
                pack_gsub.LogicalRule((), first.input, (one({"C"}),), first.records),
                rules[1],
            ]
        ]
        assert [group.rules for group in apart] == [rules[:1], rules[1:]]

    def test_a_rule_that_cuts_held_rules_adds_their_bytes_against_the_cap(self, monkeypatch):
        """Cutting a held rule adds its new pieces' bytes to the group's running total: `cost` counts them beside the taken rule's own, `take` adds them, the subtable written from the group measures the same total, and the byte cap refuses a rule whose cuts would take the group past it. Each piece here is fourteen bytes, four counts, one lookahead class and one SubstLookupRecord."""
        one = frozenset
        broad = pack_gsub.LogicalRule((), one({"A"}), (one({"B", "C", "D"}),), ((0, 0),))
        narrow = pack_gsub.LogicalRule((), one({"A"}), (one({"C"}),), ((0, 1),))
        piece_bytes = 8 + 2 + 4
        order = {glyph: index for index, glyph in enumerate(GLYPHS)}
        group = pack_gsub._RefiningGroup(one({"A"}))
        cost = group.cost(broad)
        assert cost is not None
        group.take(broad, cost)
        assert group.rule_bytes == piece_bytes

        cost = group.cost(narrow)

        assert cost is not None and cost[:2] == (2, 2 * piece_bytes)
        group.take(narrow, cost)
        assert group.rule_bytes == 3 * piece_bytes
        written = pack_gsub._format2_subtable(group.written(order), order)
        assert pack_gsub.group_rule_bytes(written) == 3 * piece_bytes
        monkeypatch.setattr(pack_gsub, "GROUP_RULE_BYTES_CAP", 3 * piece_bytes - 1)
        groups = pack_gsub._group_rules([(broad, None), (narrow, None)], order)
        assert [group.rules for group in groups] == [[broad], [narrow]]

    def test_refined_rules_pack_into_a_format2_group_a_family_and_shape_the_same(self, tmp_path):
        """Two rules of the singleton-inside-a-broad-class shape, between rules of the same input glyph that they must stay ahead of and behind, refine with the rest of family A's group into the atoms {B}, {C} and {D}, and family B's rule packs into a format-2 group of its own. The packed lookup chooses the same substitution as the unpacked one in every context."""
        fea = """
lookup t_settle useExtension {
    sub A' B B by A.alt1;
    sub A' C [B C D] by A.alt3;
    sub A' B [B C D] by A.alt2;
    sub A' [B C D] by A.alt3;
    sub B' C by B.alt1;
} t_settle;
feature calt { lookup t_settle; } calt;
"""
        unpacked = _build_font(fea)
        reference = _first_matches(_settle_lookup(unpacked))
        shaped = _shape_all(unpacked, tmp_path)
        font = _build_font(fea)

        stats = pack_gsub.pack_font(font, min_subtables=2)

        assert stats["packed_lookups"][0]["rules"] == 5
        assert stats["packed_lookups"][0]["packed_rules"] == 11
        lookup = _settle_lookup(font)
        assert [subtable.ExtSubTable.Format for subtable in lookup.SubTable] == [2, 2]
        assert _first_matches(lookup) == reference
        assert _shape_all(font, tmp_path) == shaped

    def test_a_refinement_that_would_drop_zwnj_from_a_nearer_slot_keeps_the_rule_whole(self, tmp_path):
        """HarfBuzz skips a ZWNJ that a context slot does not hold and tries the slot on the glyph beyond it. The first rule's own sets cut its second lookahead slot, and the second rule's own sets its nearer backtrack slot, into {B, ZWNJ} and {C}, which would leave a piece without ZWNJ there that skips the ZWNJ in the text A B ZWNJ C D or B C ZWNJ A and fires where the rule does not, so both rules keep their format-3 subtables. The third rule's cut slot is its farthest, where the rule has already matched a ZWNJ the piece skips, so it refines and packs into format 2, in family B's own group, which goes at the beginning as its stream's first group; A's fallback rule packs after the kept subtables."""
        fea = """
lookup t_settle useExtension {
    sub A' [B uni200C] [B C uni200C] D by A.alt1;
    sub [B uni200C] [B C uni200C] A' by A.alt3;
    sub B' [B uni200C] [B C uni200C] by B.alt1;
    sub A' by A.alt2;
} t_settle;
feature calt { lookup t_settle; } calt;
"""
        probes = [
            "AB\u200cCD",
            "ABCD",
            "AB\u200cBD",
            "BC\u200cA",
            "BBA",
            "B\u200cBA",
            "BB\u200cC",
            "BBC",
            "BCC",
        ]
        shaped = _shape_all(_build_font(fea), tmp_path, probes)
        assert shaped["AB\u200cCD"][0] == shaped["BC\u200cA"][-1] == "A.alt2"
        font = _build_font(fea)

        stats = pack_gsub.pack_font(font, min_subtables=2)

        entry = stats["packed_lookups"][0]
        assert (entry["rules"], entry["packed_rules"], entry["kept_format3"]) == (4, 5, 2)
        assert [subtable.ExtSubTable.Format for subtable in _settle_lookup(font).SubTable] == [2, 3, 3, 2]
        assert _shape_all(font, tmp_path, probes) == shaped

    def test_a_group_stops_at_the_byte_cap(self, monkeypatch):
        """A group refuses a rule that would take its rule tables past `GROUP_RULE_BYTES_CAP`, and the rule starts a new group after it, so a stream's rules keep their order. Each group's running total is the rule bytes `group_rule_bytes` measures on the subtable written from it. The cap sits under read-back's ceiling, so no group the packer writes trips it."""
        from engine.pipeline import readback

        assert pack_gsub.GROUP_RULE_BYTES_CAP < readback.GROUP_RULE_BYTES_CEILING
        ot = pack_gsub._ot()
        rules = [
            pack_gsub.LogicalRule((), frozenset({"A"}), (frozenset({glyph}),), ((0, index),))
            for index, glyph in enumerate(["B", "C", "D", "A.alt1", "A.alt2", "A.alt3", "B.alt1"])
        ]
        rule_bytes = 8 + 2 + 4
        order = {glyph: index for index, glyph in enumerate(GLYPHS)}
        assert len(pack_gsub._group_rules([(rule, None) for rule in rules], order)) == 1

        monkeypatch.setattr(pack_gsub, "GROUP_RULE_BYTES_CAP", 3 * rule_bytes)
        groups = pack_gsub._group_rules([(rule, None) for rule in rules], order)

        assert [group.rules for group in groups] == [rules[:3], rules[3:6], rules[6:]]
        subtables = [pack_gsub._format2_subtable(group, order) for group in groups]
        assert [pack_gsub.group_rule_bytes(subtable) for subtable in subtables] == [
            group.rule_bytes for group in groups
        ]
        assert max(group.rule_bytes for group in groups) <= 3 * rule_bytes
        lookup = ot.Lookup()
        lookup.LookupType = 6
        lookup.SubTable = subtables
        assert pack_gsub.per_glyph_sequences(lookup) == {"A": rules}

    def test_larger_input_streams_pack_first_without_reordering_competing_rules(self):
        """B's stream packs first, and its two rules over overlapping classes share a group that cuts both into the atoms {B}, {C} and {D}, each rule's pieces in its place. A's rule has a group of its own and stays whole."""
        ot = pack_gsub._ot()
        one = frozenset

        first_class = one({"C", "D"})
        second_class = one({"B", "C"})
        rules = [
            pack_gsub.LogicalRule((), one({"A"}), (first_class,), ((0, 0),)),
            pack_gsub.LogicalRule((), one({"B"}), (second_class,), ((0, 1),)),
            pack_gsub.LogicalRule((), one({"B"}), (first_class,), ((0, 2),)),
        ]
        order = {glyph: index for index, glyph in enumerate(GLYPHS)}

        groups = pack_gsub._group_rules([(rule, None) for rule in rules], order)

        assert len(groups) == 2
        lookup = ot.Lookup()
        lookup.LookupType = 6
        lookup.SubTable = [pack_gsub._format2_subtable(group, order) for group in groups]
        assert pack_gsub.per_glyph_sequences(lookup) == {
            "A": rules[:1],
            "B": [
                pack_gsub.LogicalRule((), rule.input, (one({glyph}),), rule.records)
                for rule, glyphs in ((rules[1], "BC"), (rules[2], "CD"))
                for glyph in glyphs
            ],
        }

    def test_overlapping_input_sets_keep_competing_rule_order(self):
        """A run with an input set of two glyphs keeps its order. The rule over A and B is a family of its own, so A's later rules go to a group after it, where they cut each other into the atoms {B}, {C} and {D}, each rule's pieces in its place."""
        ot = pack_gsub._ot()
        one = frozenset

        rules = [
            pack_gsub.LogicalRule((), one({"A", "B"}), (one({"C"}),), ((0, 0),)),
            pack_gsub.LogicalRule((), one({"A"}), (one({"B", "C"}),), ((0, 1),)),
            pack_gsub.LogicalRule((), one({"A"}), (one({"C", "D"}),), ((0, 2),)),
        ]
        order = {glyph: index for index, glyph in enumerate(GLYPHS)}

        groups = pack_gsub._group_rules([(rule, None) for rule in rules], order)

        lookup = ot.Lookup()
        lookup.LookupType = 6
        lookup.SubTable = [pack_gsub._format2_subtable(group, order) for group in groups]
        assert pack_gsub.per_glyph_sequences(lookup) == {
            "A": rules[:1]
            + [
                pack_gsub.LogicalRule((), rule.input, (one({glyph}),), rule.records)
                for rule, glyphs in ((rules[1], "BC"), (rules[2], "CD"))
                for glyph in glyphs
            ],
            "B": rules[:1],
        }

    def test_pack_stats_and_compression(self, packed_pair):
        unpacked, packed, stats, _reference, _tmp_path = packed_pair
        assert len(stats["packed_lookups"]) == 1
        entry = stats["packed_lookups"][0]
        assert entry["rules"] == 7
        assert entry["packed_rules"] == 11
        assert entry["format2_subtables"] < entry["rules"]
        assert entry["kept_format3"] == 0
        assert _settle_lookup(packed).SubTableCount == entry["format2_subtables"]
        assert _settle_lookup(unpacked).SubTableCount == entry["rules"]

    def test_shaping_is_identical(self, packed_pair):
        _unpacked, packed, _stats, reference, tmp_path = packed_pair
        assert _shape_all(packed, tmp_path) == reference

    def test_every_context_first_matches_the_same_substitution(self, packed_pair):
        unpacked, packed, _stats, _reference, _tmp_path = packed_pair
        assert _first_matches(_settle_lookup(packed)) == _first_matches(_settle_lookup(unpacked))

    def test_no_class_zero_and_extension_kept(self, packed_pair):
        _unpacked, packed, _stats, _reference, _tmp_path = packed_pair
        lookup = _settle_lookup(packed)
        assert lookup.LookupType == 7
        for wrapper in lookup.SubTable:
            assert wrapper.ExtensionLookupType == 6
            subtable = wrapper.ExtSubTable
            assert subtable.Format == 2
            for class_set in subtable.ChainSubClassSet:
                if class_set is None:
                    continue
                for rule in class_set.ChainSubClassRule:
                    assert 0 not in (rule.Backtrack or [])
                    assert 0 not in (rule.LookAhead or [])

    def test_context_class_defs_are_written_as_arrays(self, packed_pair):
        """Every format-2 subtable the pass leaves, a native one it kept as a barrier among them, stores each backtrack and lookahead ClassDef that classes a glyph in format 1, which HarfBuzz reads by index each time it tries a rule. `group_sizes` counts those arrays' bytes beside each subtable's rule bytes. A run of glyphs in one class is where the two encodings part: fontTools' own ClassDef writes it as a range, and the pass's writes the array."""
        _unpacked, packed, _stats, _reference, _tmp_path = packed_pair
        packed_formats = _class_def_formats(packed)
        assert packed_formats and all({back, ahead} <= {1, None} for back, _input, ahead in packed_formats)
        assert any(1 in (back, ahead) for back, _input, ahead in packed_formats)
        mixed, _barrier = _mixed_font()
        native = len(_class_def_formats(mixed))
        pack_gsub.pack_font(mixed, min_subtables=2)
        mixed_formats = _class_def_formats(mixed)
        assert native and len(mixed_formats) > native
        assert all({back, ahead} <= {1, None} for back, _input, ahead in mixed_formats)

        order = {glyph: index for index, glyph in enumerate(mixed.getGlyphOrder())}
        lookup = _settle_lookup(mixed)
        sizes = pack_gsub.group_sizes(lookup, order)
        assert len(sizes) == len(mixed_formats)
        for index, rules, arrays in sizes:
            subtable = pack_gsub._inner_subtables(lookup)[index]
            spans = [
                [order[glyph] for glyph in getattr(subtable, attribute).classDefs]
                for attribute in pack_gsub.CONTEXT_CLASS_DEFS
            ]
            assert rules == pack_gsub.group_rule_bytes(subtable) > 0
            assert arrays == sum(6 + 2 * (max(span) - min(span) + 1) for span in spans if span) > 0

        run = {glyph: 1 for glyph in ("A", "B", "C", "D")}
        written = {}
        for name, class_def in (
            ("stock", pack_gsub._ot().ClassDef()),
            ("array", pack_gsub._array_class_def()()),
        ):
            class_def.classDefs = dict(run)
            raw = class_def.preWrite(packed)
            written[name] = (class_def.Format, raw.get("ClassValueArray"))
        assert written == {"stock": (2, None), "array": (1, [1, 1, 1, 1])}

    def test_inner_lookups_untouched(self, packed_pair):
        unpacked, packed, _stats, _reference, _tmp_path = packed_pair
        before = unpacked["GSUB"].table.LookupList
        after = packed["GSUB"].table.LookupList
        assert before.LookupCount == after.LookupCount
        for index in range(before.LookupCount):
            if after.Lookup[index] is _settle_lookup(packed):
                continue
            assert before.Lookup[index].LookupType == after.Lookup[index].LookupType
            assert before.Lookup[index].SubTableCount == after.Lookup[index].SubTableCount

    def test_packing_is_deterministic(self, packed_pair):
        _unpacked, _packed, stats, _reference, _tmp_path = packed_pair
        again = _build_font()
        stats_again = pack_gsub.pack_font(again, min_subtables=2)
        assert stats_again == stats
        first, second = io.BytesIO(), io.BytesIO()
        _packed.save(first)
        again.save(second)
        assert first.getvalue() == second.getvalue()

    def test_named_outcome_lookups_pack_exactly_as_inline_outcomes_do(self, packed_pair, tmp_path):
        """The same rules written with `lookup NAME` outcome references, the form `qs_settle` uses, pack to the same groups and shape every probe the same. The packer copies the SubstLookupRecords unchanged, whichever form produced them."""
        _unpacked, packed, stats, reference, _tmp_path = packed_pair
        named = _build_font(FEA_NAMED)
        assert _resolved_sequences(named) == _resolved_sequences(_unpacked)
        named_stats = pack_gsub.pack_font(named, min_subtables=2)
        assert (
            named_stats["packed_lookups"][0]["format2_subtables"]
            == stats["packed_lookups"][0]["format2_subtables"]
        )
        assert named_stats["packed_lookups"][0]["packed_rules"] == stats["packed_lookups"][0]["packed_rules"]
        assert _resolved_sequences(named) == _resolved_sequences(packed)
        assert _shape_all(named, tmp_path) == reference

    def test_a_rule_over_a_glyphless_class_refuses_to_decompile(self):
        font = _build_font()
        pack_gsub.pack_font(font, min_subtables=2)
        lookup = _settle_lookup(font)
        subtable = next(
            wrapper.ExtSubTable
            for wrapper in lookup.SubTable
            if wrapper.ExtSubTable.Format == 2 and wrapper.ExtSubTable.LookAheadClassDef.classDefs
        )
        class_defs = subtable.LookAheadClassDef.classDefs
        members: dict[int, list[str]] = {}
        for glyph, klass in class_defs.items():
            members.setdefault(klass, []).append(glyph)
        klass, (glyph,) = next((klass, glyphs) for klass, glyphs in members.items() if len(glyphs) == 1)
        class_defs[glyph] = max(class_defs.values()) + 1
        with pytest.raises(pack_gsub.PackError, match=f"lookahead class {klass}"):
            pack_gsub.per_glyph_sequences(lookup)

    def test_below_threshold_untouched(self):
        font = _build_font()
        stats = pack_gsub.pack_font(font, min_subtables=64)
        assert stats == {"packed_lookups": []}
        assert _settle_lookup(font).SubTableCount == 7

    def test_mixed_formats_preserve_barrier_rules_and_shaping(self, tmp_path):
        from fontTools.ttLib import TTFont

        font, barrier = _mixed_font()
        lookup = _settle_lookup(font)
        original = list(lookup.SubTable)
        expected = _first_matches(lookup)
        expected_prefix = _first_matches(_lookup_part(lookup, original[:3]))
        expected_suffix = _first_matches(_lookup_part(lookup, original[4:]))
        reference = _shape_all(font, tmp_path)

        stats = pack_gsub.pack_font(font, min_subtables=2)

        assert len(stats["packed_lookups"]) == 1
        assert lookup.SubTableCount < len(original)
        barrier_index = next(index for index, subtable in enumerate(lookup.SubTable) if subtable is barrier)
        assert 0 < barrier_index < lookup.SubTableCount - 1
        assert _first_matches(_lookup_part(lookup, lookup.SubTable[:barrier_index])) == expected_prefix
        assert _first_matches(_lookup_part(lookup, lookup.SubTable[barrier_index + 1 :])) == expected_suffix
        assert _first_matches(lookup) == expected
        assert _shape_all(font, tmp_path) == reference
        with TTFont(tmp_path / "pack-test.otf") as roundtrip:
            assert _first_matches(_settle_lookup(roundtrip)) == expected

    def test_mixed_formats_with_multiple_inputs_are_untouched(self):
        font, barrier = _mixed_font()
        lookup = _settle_lookup(font)
        original = list(lookup.SubTable)
        subtable = barrier.ExtSubTable
        class_set = next(class_set for class_set in subtable.ChainSubClassSet if class_set is not None)
        rule = class_set.ChainSubClassRule[0]
        rule.Input = [next(iter(subtable.InputClassDef.classDefs.values()))]
        rule.InputGlyphCount = 2

        stats = pack_gsub.pack_font(font, min_subtables=2)

        assert stats == {"packed_lookups": []}
        assert lookup.SubTableCount == len(original)
        assert all(actual is expected for actual, expected in zip(lookup.SubTable, original, strict=True))
