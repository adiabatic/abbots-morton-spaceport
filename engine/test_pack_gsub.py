"""Round-trip tests for pack_gsub, which repacks a lookup's per-rule format-3 chained-context subtables (the shape feaLib compiles most `qs_settle` rules to) into format-2 groups. The packed font must shape every string in `PROBES` the same, choose the same substitution as the unpacked font in every context (`_first_matches`), reference no class 0, leave the inner lookups unchanged, and pack deterministically.

`FEA` covers the cases that constrain packing: several rules on the same input glyph whose order matters, overlapping but unequal lookahead classes, which their group cuts into atoms, a rule with backtrack, a ZWNJ-lookahead row ordered first, a no-lookahead fallback row, and a rule whose own lookahead sets overlap without being equal. Each rule refines into the pieces of the atoms of the format-2 group that holds it, and a group holds one family's rules. A rule whose own sets would need ZWNJ cut out of a slot short of the farthest on its side stays whole in format 3, and the font shapes the same across a ZWNJ. `_mixed_font` puts an existing format-2 subtable between format-3 runs; it must stay an ordered barrier through packing and serialization, and a multi-input rule in it disqualifies the lookup. `FEA_NAMED` writes the seven `FEA` rules with each outcome as a `lookup NAME` reference to a standalone single substitution, the form `qs_settle` uses, and must pack and shape the same as the inline form.

`TestDispatch` checks the dispatch (`dispatch_lookup`, the paragraphs of `pack_gsub`'s docstring on the dispatch and on a ZWNJ after the input) against that docstring rather than against its code. `_buckets` is checked on hand-built rule lists. Each font of `DISPATCH_FONTS`, dispatched, must choose what it chose as built in every context read as plain glyph positions, with `uni200C` among the glyphs (`_dispatched_first_matches`); hold in each bucket the rules its followers allow (`_allowed`), whole and in order; keep the lookup's place, type and flag, with the nested lookups appended and reached only through the outer rules; write only the outer lookup's context ClassDefs as arrays; survive a save; report counts that agree with what it wrote; and dispatch deterministically. Every font but `FEA_ZWNJ_AFTER` must shape every string in `DISPATCH_PROBES` as built and as packed; `FEA_ZWNJ_AFTER` holds the one case the docstring excepts, a rule that matches through a ZWNJ right after the input in a glyph that also has a rule naming `uni200C` there, where HarfBuzz shapes the dispatch differently. `FEA_ZWNJ_SHARED` and `FEA_KEPT_WHOLE` hold a ZWNJ bucket that is first only because the dispatch puts it there and rules that stay whole in format 3. `per_glyph_buckets` must refuse an outer rule that is no dispatch on the glyph after the input, and it and `per_glyph_sequences` a rule without exactly one input slot.
"""

import io
import struct
from copy import copy
from itertools import product
from pathlib import Path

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

# The probes the dispatched fonts shape: `PROBES`, and an input glyph at the end of the text, before a glyph no rule of it names, after the glyph a rule's backtrack names, before a ZWNJ (alone, doubled, at the end of the text, and before each follower), and with a ZWNJ in its backtrack or between its lookahead slots.
DISPATCH_PROBES = PROBES + [
    "A",
    "BA",
    "B ",
    "CB",
    "CBA",
    "CBC",
    "DAC",
    "DBD",
    "A‌",
    "A‌C",
    "A‌D",
    "A‌‌B",
    "B‌",
    "B‌C",
    "B‌AC",
    "AD‌B",
]

# A rule whose input covers A and B: the dispatch puts it, narrowed to each, in the buckets of both. Its backtrack lets B's rule with no lookahead, after it, fire before C or D.
FEA_SHARED_INPUT = """
lookup t_settle useExtension {
    sub A' uni200C by A.alt3;
    sub D [A B]' [C D] by [A.alt2 B.alt1];
    sub A' [B D] by A.alt1;
    sub C B' by B.alt1;
} t_settle;
feature calt { lookup t_settle; } calt;
"""

# One lookahead class over a run of glyphs: fontTools writes its ClassDef as one range (format 2), so only the arrays the packer forces write it as format 1.
FEA_RUNS = """
lookup t_settle useExtension {
    sub A' [B C D] by A.alt3;
    sub B' [C D] by B.alt1;
} t_settle;
feature calt { lookup t_settle; } calt;
"""

# A and A.alt1 are one family, so their outer rules share a group, whose lookahead classes cut A's followers {B, C} and A.alt1's {C, D} into pieces.
FEA_FAMILY = """
lookup t_settle useExtension {
    sub A' [B C] by A.alt2;
    sub A.alt1' [C D] by A.alt3;
    sub B' C by B.alt1;
} t_settle;
feature calt { lookup t_settle; } calt;
"""

# A rule ahead of the one that names `uni200C` whose first slot lacks it, so in A ZWNJ C or A ZWNJ D the undispatched lookup matches it through the ZWNJ.
FEA_ZWNJ_AFTER = """
lookup t_settle useExtension {
    sub A' [C D] by A.alt1;
    sub A' uni200C by A.alt2;
    sub A' [B C] by A.alt3;
} t_settle;
feature calt { lookup t_settle; } calt;
"""

# The rule that names `uni200C` shares its first slot with B and comes second, so by the order of their rules B's bucket (the first rule) would come before the ZWNJ's (both rules). Neither rule matches through a ZWNJ after the input, so the font shapes as built only with the ZWNJ's bucket first: with B's first, HarfBuzz reads its outer rule through the ZWNJ of A ZWNJ B and never tries the second rule.
FEA_ZWNJ_SHARED = """
lookup t_settle useExtension {
    sub A' [B uni200C] C by A.alt1;
    sub A' uni200C by A.alt2;
} t_settle;
feature calt { lookup t_settle; } calt;
"""

# A's first two rules each hold `uni200C` in a slot short of the farthest on its side that their own sets would cut, so they stay whole in format 3 in every nested lookup that holds them.
FEA_KEPT_WHOLE = """
lookup t_settle useExtension {
    sub A' [B uni200C] [B C uni200C] D by A.alt1;
    sub [B uni200C] [B C uni200C] A' by A.alt3;
    sub B' [B uni200C] [B C uni200C] by B.alt1;
    sub A' by A.alt2;
} t_settle;
feature calt { lookup t_settle; } calt;
"""

# Texts where a piece of `FEA_KEPT_WHOLE`'s first or second rule without `uni200C` in the cut slot would skip a ZWNJ and fire where the rule does not, beside texts where each rule fires.
KEPT_WHOLE_PROBES = [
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

# `FEA` and a second qualifying lookup after it, which reads the first one's output.
FEA_TWO = FEA.replace("feature calt {\n    lookup t_settle;\n} calt;\n", "") + """
lookup t_settle_again useExtension {
    sub A.alt1' [B C] by A.alt2;
    sub A.alt1' [B D] by A.alt3;
} t_settle_again;
feature calt {
    lookup t_settle;
    lookup t_settle_again;
} calt;
"""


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


def _saved_class_def_formats(font):
    """Save `font` and read, from the bytes, the format of the backtrack, input and lookahead ClassDef of every format-2 chained-context subtable in GSUB, as one list a lookup in LookupList order, each holding one (backtrack, input, lookahead) triple a format-2 subtable in subtable order, with None for a ClassDef that classes no glyph. fontTools forgets a ClassDef's format once it has read it, so this follows the offsets itself. Returns the saved font, reloaded, beside the lists."""
    from fontTools.ttLib import TTFont

    buffer = io.BytesIO()
    font.save(buffer)
    reloaded = TTFont(io.BytesIO(buffer.getvalue()))
    gsub = reloaded.getTableData("GSUB")

    def uint16s(offset, count):
        return struct.unpack_from(f">{count}H", gsub, offset)

    (lookup_list,) = uint16s(8, 1)
    formats = []
    for lookup_offset in uint16s(lookup_list + 2, uint16s(lookup_list, 1)[0]):
        lookup = lookup_list + lookup_offset
        lookup_type, _flag, count = uint16s(lookup, 3)
        lookup_formats = []
        for subtable_offset in uint16s(lookup + 6, count):
            subtable, kind = lookup + subtable_offset, lookup_type
            if kind == 7:
                _format, kind, extension = struct.unpack_from(">HHL", gsub, subtable)
                subtable += extension
            if kind == 6 and uint16s(subtable, 1)[0] == 2:
                heads = [uint16s(subtable + offset, 2) for offset in uint16s(subtable + 4, 3)]
                lookup_formats.append(tuple(None if head == (2, 0) else head[0] for head in heads))
        formats.append(lookup_formats)
    return reloaded, formats


def _class_def_formats(font):
    """Read, from the bytes `font` saves, the format of the backtrack, input and lookahead ClassDef of every format-2 chained-context subtable in GSUB, as one (backtrack, input, lookahead) triple per subtable, with None for a ClassDef that classes no glyph (`_saved_class_def_formats`, whichever lookup holds the subtable)."""
    _reloaded, formats = _saved_class_def_formats(font)
    return [triple for lookup_formats in formats for triple in lookup_formats]


def _fonttools_class_def_format(class_def, font):
    """The format fontTools' own ClassDef writes for the classes of `class_def` in `font`, which is whichever is smaller, or None when it classes no glyph."""
    if not class_def.classDefs:
        return None
    stock = pack_gsub._ot().ClassDef()
    stock.classDefs = dict(class_def.classDefs)
    stock.preWrite(font)
    return stock.Format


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


def _matches(rule, backtrack, lookahead):
    """Whether the rule matches a context read as plain glyph positions, where a backtrack or lookahead shorter than the rule's stands for a buffer edge."""
    return (
        len(rule.backtrack) <= len(backtrack)
        and len(rule.lookahead) <= len(lookahead)
        and all(member in slot for member, slot in zip(backtrack, rule.backtrack))
        and all(member in slot for member, slot in zip(lookahead, rule.lookahead))
    )


def _contexts(rules, glyphs=GLYPHS):
    """Every (backtrack, lookahead) pair of the glyphs in `glyphs` as long as the longest of `rules` reads on each side, and every shorter one, which stands for a buffer edge."""
    backtrack_depth = max((len(rule.backtrack) for rule in rules), default=0)
    lookahead_depth = max((len(rule.lookahead) for rule in rules), default=0)
    return [
        (backtrack, lookahead)
        for backtrack_length in range(backtrack_depth + 1)
        for backtrack in product(glyphs, repeat=backtrack_length)
        for lookahead_length in range(lookahead_depth + 1)
        for lookahead in product(glyphs, repeat=lookahead_length)
    ]


def _choices(rules, contexts):
    """Map each context to the records of the first of the ordered `rules` that matches it (`_matches`); a context none matches has no entry."""
    choices = {}
    for backtrack, lookahead in contexts:
        rule = next((rule for rule in rules if _matches(rule, backtrack, lookahead)), None)
        if rule is not None:
            choices[(backtrack, lookahead)] = rule.records
    return choices


def _first_matches(lookup, glyphs=GLYPHS):
    """Map every context the lookup's rules can read to the records of the first rule that matches it: for each input glyph, every backtrack and lookahead of the glyphs in `glyphs`, as long as the longest rule reads, and every shorter one, which stands for a buffer edge. Two lookups with the same map choose the same substitution in every context of those glyphs read as plain glyph positions, however their rules are split or grouped. HarfBuzz also skips a ZWNJ that a context slot does not hold, which this map does not model; the tests shape that through HarfBuzz."""
    sequences = pack_gsub.per_glyph_sequences(lookup)
    contexts = _contexts([rule for glyph_rules in sequences.values() for rule in glyph_rules], glyphs)
    return {
        (glyph, backtrack, lookahead): records
        for glyph, glyph_rules in sequences.items()
        for (backtrack, lookahead), records in _choices(glyph_rules, contexts).items()
    }


def _dispatched_first_matches(lookups, index, glyphs=GLYPHS):
    """Map every context to the records the dispatched lookup at `index` of `lookups` chooses, read as plain glyph positions as `_first_matches` reads an undispatched lookup, so the two maps compare directly: at each input glyph, the first of its outer rules that matches (one whose followers hold the glyph after the input, or one with no lookahead, which alone matches a buffer that ends at the input), and then the first rule of that rule's bucket that matches. A context that no outer rule, or no rule of the bucket, matches has no entry. It reads the outer rules and buckets through `per_glyph_buckets`, which the hand-built tests and `test_the_outer_rules_as_written_are_the_buckets` check against the lookups themselves."""
    buckets = pack_gsub.per_glyph_buckets(lookups, index)
    contexts = _contexts(
        [
            rule
            for glyph_buckets in buckets.values()
            for _followers, _nested, rules in glyph_buckets
            for rule in rules
        ],
        glyphs,
    )
    matches = {}
    for glyph, glyph_buckets in buckets.items():
        for backtrack, lookahead in contexts:
            follower = lookahead[0] if lookahead else None
            bucket = next(
                (
                    rules
                    for followers, _nested, rules in glyph_buckets
                    if followers is None or follower in followers
                ),
                None,
            )
            if bucket is None:
                continue
            rule = next((rule for rule in bucket if _matches(rule, backtrack, lookahead)), None)
            if rule is not None:
                matches[(glyph, backtrack, lookahead)] = rule.records
    return matches


def _allowed(rules, follower):
    """The rules among one input glyph's ordered `rules` that can match when `follower` comes right after the input, in their order: those whose first lookahead slot holds it and those with no lookahead. With None, which stands for the end of the text, only those with no lookahead."""
    return [rule for rule in rules if not rule.lookahead or follower in rule.lookahead[0]]


def _settle_index(font):
    """The index in the LookupList of the font's one chained-context lookup (`_settle_lookup`), or of the outer lookup once it is dispatched."""
    settle = _settle_lookup(font)
    return next(
        index for index, lookup in enumerate(font["GSUB"].table.LookupList.Lookup) if lookup is settle
    )


def _is_chained_context(lookup):
    return lookup.LookupType == 6 or (lookup.LookupType == 7 and lookup.SubTable[0].ExtensionLookupType == 6)


def _stored_rule_count(lookup):
    """The rules a chained-context lookup stores: a ChainSubClassRule each in its format-2 subtables and one a format-3 subtable."""
    count = 0
    for subtable in pack_gsub._inner_subtables(lookup):
        if subtable.Format == 3:
            count += 1
        else:
            count += sum(
                len(class_set.ChainSubClassRule) for class_set in subtable.ChainSubClassSet if class_set
            )
    return count


def _outcome_mappings(lookups, skip):
    """Each of the single-substitution `lookups` but the one at `skip`, as its type, flag, and the mapping of each subtable."""
    return [
        (
            lookup.LookupType,
            lookup.LookupFlag,
            [dict(getattr(subtable, "ExtSubTable", subtable).mapping) for subtable in lookup.SubTable],
        )
        for index, lookup in enumerate(lookups)
        if index != skip
    ]


def _feature_lookups(font):
    return [record.Feature.LookupListIndex for record in font["GSUB"].table.FeatureList.FeatureRecord]


def _a_rule(lookahead, outcome, backtrack=()):
    """A hand-built rule with input glyph A and one record at sequence index 0 naming lookup `outcome`."""
    return pack_gsub.LogicalRule(backtrack, frozenset({"A"}), lookahead, ((0, outcome),))


def _format3_lookup(rules):
    """A type-6 lookup that holds each rule in a format-3 subtable of its own, built here from otTables rather than by the packer."""
    ot = pack_gsub._ot()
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


def _format2_lookup(rules):
    """A type-6 lookup that holds the rules in one format-2 subtable, written by `_format2_subtable` from a group filled here rather than by the packer's grouping. The rules' slot sets must be equal or disjoint on each side."""
    order = {glyph: index for index, glyph in enumerate(GLYPHS)}
    group = pack_gsub._Group()
    for rule in rules:
        group.add(rule)
    lookup = _format3_lookup([])
    lookup.SubTable = [pack_gsub._format2_subtable(group, order)]
    lookup.SubTableCount = 1
    return lookup


def _single_lookup(mapping, extension=False):
    """A single-substitution lookup of `mapping`, Extension-wrapped when `extension`."""
    ot = pack_gsub._ot()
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
    "two-records": pack_gsub.LogicalRule((), frozenset({"A"}), (frozenset({"B"}),), ((0, 2), (0, 3))),
    "no-record": pack_gsub.LogicalRule((), frozenset({"A"}), (frozenset({"B"}),), ()),
    "nonzero-sequence-index": pack_gsub.LogicalRule((), frozenset({"A"}), (frozenset({"B"}),), ((1, 2),)),
    "names-the-outer-lookup": _a_rule((frozenset({"B"}),), 1),
    "out-of-range": _a_rule((frozenset({"B"}),), 5),
    "names-a-single-substitution": _a_rule((frozenset({"B"}),), 0),
    "names-an-extension-single-substitution": _a_rule((frozenset({"B"}),), 4),
}


def _lookup_part(lookup, subtables):
    part = copy(lookup)
    part.SubTable = subtables
    part.SubTableCount = len(subtables)
    return part


def _barrier_font(fea, position):
    """The font of `fea` with the subtable at `position` of its settlement lookup packed alone into a format-2 subtable, which stands between format-3 runs as a native one would. Returns the font and that subtable."""
    font = _build_font(fea)
    lookup = _settle_lookup(font)
    original = list(lookup.SubTable)
    middle = _lookup_part(lookup, original[position : position + 1])
    pack_gsub.pack_lookup(middle, font.getGlyphOrder())
    assert len(middle.SubTable) == 1
    barrier = middle.SubTable[0]
    assert barrier.ExtSubTable.Format == 2
    lookup.SubTable = original[:position] + [barrier] + original[position + 1 :]
    lookup.SubTableCount = len(lookup.SubTable)
    return font, barrier


def _mixed_font():
    return _barrier_font(FEA, 3)


@pytest.fixture(scope="module")
def packed_pair(tmp_path_factory):
    tmp_path = tmp_path_factory.mktemp("pack-gsub")
    unpacked = _build_font()
    reference = _shape_all(unpacked, tmp_path)
    packed = _build_font()
    stats = pack_gsub.pack_font(packed, min_subtables=2)
    return unpacked, packed, stats, reference, tmp_path


# The fonts each dispatch test reads, by name, each built afresh by its function.
DISPATCH_FONTS = {
    "toy": lambda: _build_font(),
    "toy-no-extension": lambda: _build_font(FEA.replace(" useExtension", "")),
    "named-outcomes": lambda: _build_font(FEA_NAMED),
    "format2-barrier": lambda: _mixed_font()[0],
    "shared-input": lambda: _build_font(FEA_SHARED_INPUT),
    "shared-input-format2-barrier": lambda: _barrier_font(FEA_SHARED_INPUT, 1)[0],
    "runs": lambda: _build_font(FEA_RUNS),
    "family": lambda: _build_font(FEA_FAMILY),
    "zwnj-after": lambda: _build_font(FEA_ZWNJ_AFTER),
    "zwnj-shared": lambda: _build_font(FEA_ZWNJ_SHARED),
    "kept-whole": lambda: _build_font(FEA_KEPT_WHOLE),
}


@pytest.fixture(scope="module")
def dispatched_pair(tmp_path_factory):
    tmp_path = tmp_path_factory.mktemp("dispatch-gsub")
    unpacked = _build_font()
    dispatched = _build_font()
    stats = pack_gsub.pack_font(dispatched, min_subtables=2, dispatch=True)
    return unpacked, dispatched, stats, tmp_path


@pytest.fixture(scope="module", params=sorted(DISPATCH_FONTS))
def dispatched_case(request):
    """One font of `DISPATCH_FONTS` as built and as dispatched, with its one `dispatched_lookups` entry."""
    build = DISPATCH_FONTS[request.param]
    unpacked = build()
    dispatched = build()
    stats = pack_gsub.pack_font(dispatched, min_subtables=2, dispatch=True)
    assert stats["packed_lookups"] == []
    (entry,) = stats["dispatched_lookups"]
    return request.param, unpacked, dispatched, entry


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
        shaped = _shape_all(_build_font(FEA_KEPT_WHOLE), tmp_path, KEPT_WHOLE_PROBES)
        assert shaped["AB\u200cCD"][0] == shaped["BC\u200cA"][-1] == "A.alt2"
        font = _build_font(FEA_KEPT_WHOLE)

        stats = pack_gsub.pack_font(font, min_subtables=2)

        entry = stats["packed_lookups"][0]
        assert (entry["rules"], entry["packed_rules"], entry["kept_format3"]) == (4, 5, 2)
        assert [subtable.ExtSubTable.Format for subtable in _settle_lookup(font).SubTable] == [2, 3, 3, 2]
        assert _shape_all(font, tmp_path, KEPT_WHOLE_PROBES) == shaped

    def test_a_group_stops_at_the_byte_cap(self, monkeypatch):
        """A group refuses a rule that would take its rule tables past `GROUP_RULE_BYTES_CAP`, and the rule starts a new group after it, so a stream's rules keep their order. Each group's running total is the rule bytes `group_rule_bytes` measures on the subtable written from it. The cap sits under read-back's ceiling (`GROUP_RULE_BYTES_CEILING` in engine/build-rs/src/readback.rs), so no group the packer writes trips it."""
        import re

        crate = (Path(__file__).resolve().parent / "build-rs" / "src" / "readback.rs").read_text()
        found = re.search(r"pub const SUBTABLE_OFFSET_HEADROOM_FLOOR: i64 = ([\d_]+);", crate)
        assert found is not None
        floor = int(found[1])
        assert "pub const GROUP_RULE_BYTES_CEILING: i64 = 65_535 - SUBTABLE_OFFSET_HEADROOM_FLOOR;" in crate
        assert pack_gsub.GROUP_RULE_BYTES_CAP < 65_535 - floor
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

    @pytest.mark.parametrize("dispatch", [False, True])
    def test_below_threshold_untouched(self, dispatch):
        font = _build_font()
        stats = pack_gsub.pack_font(font, min_subtables=64, dispatch=dispatch)
        assert stats == {"packed_lookups": [], "dispatched_lookups": []}
        assert _settle_lookup(font).SubTableCount == 7
        assert font["GSUB"].table.LookupList.LookupCount == len(font["GSUB"].table.LookupList.Lookup) == 4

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

    @pytest.mark.parametrize("dispatch", [False, True])
    def test_mixed_formats_with_multiple_inputs_are_untouched(self, dispatch):
        font, barrier = _mixed_font()
        lookup = _settle_lookup(font)
        original = list(lookup.SubTable)
        subtable = barrier.ExtSubTable
        class_set = next(class_set for class_set in subtable.ChainSubClassSet if class_set is not None)
        rule = class_set.ChainSubClassRule[0]
        rule.Input = [next(iter(subtable.InputClassDef.classDefs.values()))]
        rule.InputGlyphCount = 2

        stats = pack_gsub.pack_font(font, min_subtables=2, dispatch=dispatch)

        assert stats == {"packed_lookups": [], "dispatched_lookups": []}
        assert lookup.SubTableCount == len(original)
        assert all(actual is expected for actual, expected in zip(lookup.SubTable, original, strict=True))
        assert font["GSUB"].table.LookupList.Lookup[_settle_index(font)] is lookup
        assert font["GSUB"].table.LookupList.LookupCount == len(font["GSUB"].table.LookupList.Lookup) == 4


class TestDispatch:
    def test_followers_that_allow_the_same_rules_share_a_bucket(self):
        """B and C are in the first lookahead slot of the same two rules, so they allow the same ordered list and share a bucket, and D allows a list of its own. Only a rule's first slot decides its buckets: the first rule's second slot names D, which allows only the third rule."""
        one = frozenset
        rules = [
            _a_rule((one({"B", "C"}), one({"D"})), 0),
            _a_rule((one({"B", "C"}),), 1),
            _a_rule((one({"D"}),), 2),
        ]

        assert pack_gsub._buckets(rules) == [(one({"B", "C"}), rules[:2]), (one({"D"}), rules[2:])]

    def test_overlapping_first_slots_put_a_rule_in_every_bucket_it_can_match_in(self):
        """The first lookahead slots {B, C}, {C, D}, {B, D} and {B, C, D} overlap without being equal, so each follower allows a different list and has a bucket of its own, and each rule is in every bucket whose follower its first slot holds, in the glyph's order. Grouping the rules by equal first slots would give each rule a bucket of its own, and C, which the first, second and fourth rules allow, would meet only one of them. The buckets come in the order of the rules they hold."""
        one = frozenset
        rules = [
            _a_rule((one({"B", "C"}),), 0),
            _a_rule((one({"C", "D"}),), 1),
            _a_rule((one({"B", "D"}),), 2),
            _a_rule((one({"B", "C", "D"}), one({"A"})), 3),
        ]

        buckets = pack_gsub._buckets(rules)

        assert buckets == [
            (one({"C"}), [rules[0], rules[1], rules[3]]),
            (one({"B"}), [rules[0], rules[2], rules[3]]),
            (one({"D"}), [rules[1], rules[2], rules[3]]),
        ]
        for rule in rules:
            for follower in rule.lookahead[0]:
                (bucket,) = [
                    held for followers, held in buckets if followers is not None and follower in followers
                ]
                assert rule in bucket

    def test_a_rule_with_no_lookahead_is_in_every_bucket_and_last_alone(self):
        """Each follower also allows the rules with no lookahead, the one with a backtrack among them, in their place in the glyph's order, and those rules alone are a last bucket, with None for its followers, which serves the end of the text and any follower no rule names."""
        one = frozenset
        rules = [
            _a_rule((one({"B"}),), 0),
            _a_rule((), 1, (one({"D"}),)),
            _a_rule((one({"B", "C"}),), 2),
            _a_rule((), 3),
        ]

        assert pack_gsub._buckets(rules) == [
            (one({"B"}), rules),
            (one({"C"}), rules[1:]),
            (None, [rules[1], rules[3]]),
        ]

    def test_the_bucket_that_holds_zwnj_is_first(self):
        """A lookahead class that names `space` and `uni200C` together, as the boundary classes do, makes the two allow the same list, so they share a bucket, which comes first although its rules come after those of B's bucket in the glyph's order."""
        one = frozenset
        rules = [
            _a_rule((one({"B"}),), 0),
            _a_rule((one({"space", pack_gsub.ZWNJ}),), 1),
            _a_rule((one({"B", "C"}),), 2),
            _a_rule((), 3),
        ]

        assert pack_gsub._buckets(rules) == [
            (one({"space", pack_gsub.ZWNJ}), [rules[1], rules[3]]),
            (one({"B"}), [rules[0], rules[2], rules[3]]),
            (one({"C"}), [rules[2], rules[3]]),
            (None, [rules[3]]),
        ]

    def test_rules_with_no_lookahead_alone_make_one_bucket_and_no_rules_make_none(self):
        one = frozenset
        rules = [_a_rule((), 0, (one({"B"}),)), _a_rule((), 1)]

        assert pack_gsub._buckets(rules) == [(None, rules)]
        assert pack_gsub._buckets([]) == []

    def test_the_toy_fonts_buckets_by_hand(self, dispatched_pair):
        """By hand from `FEA`: A's first rule names `uni200C`; B allows A's four other rules, C the two over [B C] and D the two over [B D], so A has four buckets, the ZWNJ's first and the others in the order of the rules they hold, and none for the end of the text, since every rule of A has a lookahead. B's rule over [C] and its rule with no lookahead give B two buckets. The nested lookups follow the four lookups the font defines, the k-th holding each glyph's k-th bucket, and the buckets hold twelve rules over the seven as built. Each bucket chooses in every context what its rules as built choose."""
        unpacked, dispatched, stats, _tmp_path = dispatched_pair
        one = frozenset
        sequences = pack_gsub.per_glyph_sequences(_settle_lookup(unpacked))
        a, b = sequences["A"], sequences["B"]
        expected = {
            "A": [
                (one({pack_gsub.ZWNJ}), 4, a[:1]),
                (one({"B"}), 5, a[1:]),
                (one({"C"}), 6, [a[1], a[3]]),
                (one({"D"}), 7, [a[2], a[4]]),
            ],
            "B": [(one({"C"}), 4, b), (None, 5, b[1:])],
        }

        buckets = pack_gsub.per_glyph_buckets(dispatched["GSUB"].table.LookupList.Lookup, 0)

        assert {
            glyph: [bucket[:2] for bucket in glyph_buckets] for glyph, glyph_buckets in buckets.items()
        } == {glyph: [bucket[:2] for bucket in glyph_buckets] for glyph, glyph_buckets in expected.items()}
        for glyph, glyph_buckets in expected.items():
            for (_followers, _nested, rules), (_held_followers, _held_nested, held) in zip(
                glyph_buckets, buckets[glyph], strict=True
            ):
                contexts = _contexts(rules + held)
                assert _choices(held, contexts) == _choices(rules, contexts)
        assert stats["packed_lookups"] == []
        (entry,) = stats["dispatched_lookups"]
        assert {
            key: entry[key]
            for key in ("lookup_index", "rules", "bucketed_rules", "outer_rules", "nested_lookups")
        } == {
            "lookup_index": 0,
            "rules": 7,
            "bucketed_rules": 12,
            "outer_rules": 6,
            "nested_lookups": [4, 5, 6, 7],
        }

    def test_the_probes_reach_every_bucket_and_the_end_of_the_text(self, dispatched_pair):
        """In `DISPATCH_PROBES` each of the toy font's input glyphs meets a follower of each of its buckets, a ZWNJ, a glyph none of its rules names, and the end of the text, so the shaping test reaches every outer rule of the toy font and the contexts where none matches."""
        _unpacked, dispatched, stats, _tmp_path = dispatched_pair
        glyph_of = {chr(code): glyph for code, glyph in CMAP.items()}
        met = {
            (glyph_of[first], glyph_of[second])
            for probe in DISPATCH_PROBES
            for first, second in zip(probe, probe[1:])
        }
        ends = {glyph_of[probe[-1]] for probe in DISPATCH_PROBES}
        buckets = pack_gsub.per_glyph_buckets(
            dispatched["GSUB"].table.LookupList.Lookup, stats["dispatched_lookups"][0]["lookup_index"]
        )

        assert buckets.keys() == {"A", "B"}
        for glyph, glyph_buckets in buckets.items():
            followers_met = {second for first, second in met if first == glyph}
            named = frozenset()
            for followers, _nested, _rules in glyph_buckets:
                if followers is not None:
                    assert followers & followers_met
                    named |= followers
            assert pack_gsub.ZWNJ in followers_met
            assert followers_met - named
            assert glyph in ends

    @pytest.mark.parametrize("name", sorted(set(DISPATCH_FONTS) - {"zwnj-after"}))
    def test_dispatched_fonts_shape_as_built_and_as_packed(self, name, tmp_path):
        """HarfBuzz shapes every string in `DISPATCH_PROBES` the same in the font as built, as packed, and as dispatched. `FEA_ZWNJ_AFTER` is left out: in it a rule matches through a ZWNJ right after the input, which `test_a_zwnj_after_the_input_meets_its_own_bucket_first` covers."""
        build = DISPATCH_FONTS[name]
        reference = _shape_all(build(), tmp_path, DISPATCH_PROBES)
        assert any("." in glyph for glyphs in reference.values() for glyph in glyphs)
        packed = build()
        pack_gsub.pack_font(packed, min_subtables=2)
        dispatched = build()

        stats = pack_gsub.pack_font(dispatched, min_subtables=2, dispatch=True)

        assert len(stats["dispatched_lookups"]) == 1
        assert _shape_all(packed, tmp_path, DISPATCH_PROBES) == reference
        assert _shape_all(dispatched, tmp_path, DISPATCH_PROBES) == reference

    def test_every_context_first_matches_the_same_substitution(self, dispatched_case):
        """Read as plain glyph positions, with `uni200C` among the glyphs, the dispatched lookup chooses what the lookup as built chooses in every context (`_dispatched_first_matches` against `_first_matches`). `FEA_ZWNJ_AFTER` is among the fonts: the module docstring states this equality with no exception for a ZWNJ."""
        _name, unpacked, dispatched, entry = dispatched_case
        reference = _first_matches(_settle_lookup(unpacked))

        assert reference
        assert (
            _dispatched_first_matches(dispatched["GSUB"].table.LookupList.Lookup, entry["lookup_index"])
            == reference
        )

    def test_each_bucket_holds_the_rules_its_followers_allow(self, dispatched_case):
        """Checked against the rules as built from the module docstring's statement rather than from `_buckets`: each input glyph's outer rules name exactly the glyphs its rules' first lookahead slots name, in pairwise disjoint follower sets, the one that holds `uni200C` first, and a last one with no lookahead exactly when a rule has none. Every follower of a bucket allows the same ordered list of the glyph's rules (`_allowed`), no two buckets allow the same list, and the bucket's rules, each with its input narrowed to the glyph, choose in every context what that list chooses, in contexts whose next glyph lies outside the bucket among them, so each rule is in every bucket whose followers its first slot holds, whole and in the glyph's order."""
        _name, unpacked, dispatched, entry = dispatched_case
        sequences = pack_gsub.per_glyph_sequences(_settle_lookup(unpacked))
        buckets = pack_gsub.per_glyph_buckets(
            dispatched["GSUB"].table.LookupList.Lookup, entry["lookup_index"]
        )

        assert buckets.keys() == sequences.keys()
        for glyph, rules in sequences.items():
            glyph_buckets = buckets[glyph]
            follower_sets = [
                followers for followers, _nested, _rules in glyph_buckets if followers is not None
            ]
            named = frozenset().union(*(rule.lookahead[0] for rule in rules if rule.lookahead))
            assert frozenset().union(*follower_sets) == named
            assert sum(len(followers) for followers in follower_sets) == len(named)
            if pack_gsub.ZWNJ in named:
                first = glyph_buckets[0][0]
                assert first is not None and pack_gsub.ZWNJ in first
            bare = any(not rule.lookahead for rule in rules)
            assert [followers is None for followers, _nested, _rules in glyph_buckets] == [False] * len(
                follower_sets
            ) + [True] * bare
            contexts = _contexts(rules)
            lists = []
            for followers, _nested, bucket in glyph_buckets:
                allowed = {tuple(_allowed(rules, follower)) for follower in (followers or [None])}
                assert len(allowed) == 1
                (expected,) = allowed
                lists.append(expected)
                assert bucket and all(rule.input == frozenset({glyph}) for rule in bucket)
                assert _choices(bucket, contexts) == _choices(expected, contexts)
            assert len(set(lists)) == len(lists)

    def test_the_outer_lookup_keeps_the_lookups_place_and_the_nested_lookups_follow(self, dispatched_case):
        """The outer lookup is at the index the lookup as built held, with its type and flag; the nested lookups are appended after the lookups the font defines, with the same type and flag; `LookupCount` counts them; the features name the lookups they named, none of them nested; and the outcome lookups are unchanged."""
        _name, unpacked, dispatched, entry = dispatched_case
        index = _settle_index(unpacked)
        before = unpacked["GSUB"].table.LookupList
        after = dispatched["GSUB"].table.LookupList

        assert entry["lookup_index"] == index
        assert after.LookupCount == len(after.Lookup) == before.LookupCount + len(entry["nested_lookups"])
        assert entry["nested_lookups"] == list(range(before.LookupCount, after.LookupCount))
        original = before.Lookup[index]
        for position in [index, *entry["nested_lookups"]]:
            lookup = after.Lookup[position]
            assert _is_chained_context(lookup)
            assert (lookup.LookupType, lookup.LookupFlag) == (original.LookupType, original.LookupFlag)
        assert _feature_lookups(dispatched) == _feature_lookups(unpacked)
        assert _outcome_mappings(after.Lookup[: before.LookupCount], index) == _outcome_mappings(
            before.Lookup, index
        )

    @pytest.mark.parametrize(
        ("extension", "flag", "mark_set"), [(True, 0x0008, None), (False, 0x0008, None), (True, 0x0010, 3)]
    )
    def test_the_outer_and_nested_lookups_keep_the_lookups_type_and_flag(self, extension, flag, mark_set):
        """With the lookup Extension-wrapped (type 7) or not (type 6), and with a flag set (IgnoreMarks, which skips nothing in a font without GDEF, or UseMarkFilteringSet with the index of its set), the outer lookup and every nested one have the lookup's type, its flag, and its mark filtering set when it has one, and an Extension-wrapped one wraps only chained-context subtables."""
        font = _build_font(FEA if extension else FEA.replace(" useExtension", ""))
        index = _settle_index(font)
        font["GSUB"].table.LookupList.Lookup[index].LookupFlag = flag
        if mark_set is not None:
            font["GSUB"].table.LookupList.Lookup[index].MarkFilteringSet = mark_set

        (entry,) = pack_gsub.pack_font(font, min_subtables=2, dispatch=True)["dispatched_lookups"]

        lookups = font["GSUB"].table.LookupList.Lookup
        assert entry["lookup_index"] == index
        for position in [index, *entry["nested_lookups"]]:
            lookup = lookups[position]
            assert (lookup.LookupType, lookup.LookupFlag) == (7 if extension else 6, flag)
            assert getattr(lookup, "MarkFilteringSet", None) == mark_set
            if extension:
                assert all(subtable.ExtensionLookupType == 6 for subtable in lookup.SubTable)

    def test_the_nested_lookups_are_reached_only_through_the_outer_rules(self, dispatched_case):
        """The outer rules name every nested lookup and nothing else; the k-th nested lookup holds the k-th bucket of every input glyph that has one and no rule of another glyph; the nested rules name only the lookups the font defines other than the dispatched one; and no other lookup names a nested one."""
        _name, unpacked, dispatched, entry = dispatched_case
        lookups = dispatched["GSUB"].table.LookupList.Lookup
        index = entry["lookup_index"]
        nested = entry["nested_lookups"]
        defined = set(range(unpacked["GSUB"].table.LookupList.LookupCount)) - {index}

        def named(lookup):
            return {
                lookup_index
                for rules in pack_gsub.per_glyph_sequences(lookup).values()
                for rule in rules
                for _sequence_index, lookup_index in rule.records
            }

        assert named(lookups[index]) == set(nested)
        for position in nested:
            assert named(lookups[position]) <= defined
        for position, lookup in enumerate(lookups):
            if position != index and _is_chained_context(lookup):
                assert not named(lookup) & set(nested)
        buckets = pack_gsub.per_glyph_buckets(lookups, index)
        for glyph_buckets in buckets.values():
            assert [bucket_nested for _followers, bucket_nested, _rules in glyph_buckets] == nested[
                : len(glyph_buckets)
            ]
        for depth, position in enumerate(nested):
            assert pack_gsub.per_glyph_sequences(lookups[position]).keys() == {
                glyph for glyph, glyph_buckets in buckets.items() if len(glyph_buckets) > depth
            }

    def test_the_outer_rules_as_written_are_the_buckets(self, dispatched_case):
        """Read from the outer lookup's own rules rather than through `per_glyph_buckets`: each has one input glyph, no backtrack, at most one lookahead slot, and one record at sequence index 0; only a glyph's last has no lookahead; the rules of a glyph that name one nested lookup are consecutive; and their followers together, with None for the rule with no lookahead, are the buckets `per_glyph_buckets` reports, in order."""
        _name, _unpacked, dispatched, entry = dispatched_case
        lookups = dispatched["GSUB"].table.LookupList.Lookup
        index = entry["lookup_index"]
        buckets = pack_gsub.per_glyph_buckets(lookups, index)
        outer = pack_gsub.per_glyph_sequences(lookups[index])

        assert outer.keys() == buckets.keys()
        for glyph, rules in outer.items():
            for rule in rules:
                assert rule.input == frozenset({glyph}) and not rule.backtrack and len(rule.lookahead) <= 1
                assert len(rule.records) == 1 and rule.records[0][0] == 0
            assert all(rule.lookahead for rule in rules[:-1])
            order = [rule.records[0][1] for rule in rules]
            distinct = list(dict.fromkeys(order))
            assert order == sorted(order, key=distinct.index)
            assert [bucket[:2] for bucket in buckets[glyph]] == [
                (
                    frozenset().union(
                        *(
                            rule.lookahead[0]
                            for rule in rules
                            if rule.records[0][1] == nested and rule.lookahead
                        )
                    )
                    or None,
                    nested,
                )
                for nested in distinct
            ]

    def test_no_dispatched_rule_references_class_zero_and_every_nested_input_is_one_glyph(
        self, dispatched_case
    ):
        _name, _unpacked, dispatched, entry = dispatched_case
        lookups = dispatched["GSUB"].table.LookupList.Lookup

        for position in [entry["lookup_index"], *entry["nested_lookups"]]:
            for subtable in pack_gsub._inner_subtables(lookups[position]):
                if subtable.Format == 3:
                    assert len(subtable.InputCoverage) == 1
                    continue
                for class_set in subtable.ChainSubClassSet:
                    for rule in class_set.ChainSubClassRule if class_set else []:
                        assert 0 not in (rule.Backtrack or []) and 0 not in (rule.LookAhead or [])
                        assert not rule.Input
        for position in entry["nested_lookups"]:
            for glyph, rules in pack_gsub.per_glyph_sequences(lookups[position]).items():
                assert all(rule.input == frozenset({glyph}) for rule in rules)

    def test_the_dispatch_survives_a_save_and_reload(self, dispatched_case):
        """The saved font, reloaded, holds as many lookups, decompiles to the same buckets, and chooses what the lookup as built chooses in every context."""
        from fontTools.ttLib import TTFont

        _name, unpacked, dispatched, entry = dispatched_case
        buffer = io.BytesIO()
        dispatched.save(buffer)
        reloaded = TTFont(io.BytesIO(buffer.getvalue()))
        lookups = reloaded["GSUB"].table.LookupList.Lookup
        index = entry["lookup_index"]

        assert (
            len(lookups)
            == reloaded["GSUB"].table.LookupList.LookupCount
            == len(dispatched["GSUB"].table.LookupList.Lookup)
        )
        assert pack_gsub.per_glyph_buckets(lookups, index) == pack_gsub.per_glyph_buckets(
            dispatched["GSUB"].table.LookupList.Lookup, index
        )
        assert _dispatched_first_matches(lookups, index) == _first_matches(_settle_lookup(unpacked))

    @pytest.mark.parametrize("name", ["toy", "runs", "shared-input"])
    def test_only_the_outer_lookups_context_class_defs_are_arrays(self, name):
        """In the saved bytes, the outer lookup's lookahead ClassDefs are format 1 and its backtrack ClassDefs class no glyph, while its input ClassDefs and every ClassDef of the nested lookups are in the format fontTools' own ClassDef picks for their classes (`_fonttools_class_def_format`). In `FEA_RUNS` the two encodings part: fontTools writes the class [B C D] as one range, so the outer lookahead ClassDef that holds it is an array fontTools would not write, and a nested lookahead ClassDef that holds it stays a range."""
        font = DISPATCH_FONTS[name]()
        (entry,) = pack_gsub.pack_font(font, min_subtables=2, dispatch=True)["dispatched_lookups"]
        index = entry["lookup_index"]

        reloaded, formats = _saved_class_def_formats(font)

        lookups = reloaded["GSUB"].table.LookupList.Lookup
        assert formats[index] and all(back is None and ahead == 1 for back, _input, ahead in formats[index])
        forced = ranges = 0
        for position in [index, *entry["nested_lookups"]]:
            subtables = [
                subtable for subtable in pack_gsub._inner_subtables(lookups[position]) if subtable.Format == 2
            ]
            assert len(subtables) == len(formats[position])
            for subtable, saved in zip(subtables, formats[position], strict=True):
                stock = tuple(
                    _fonttools_class_def_format(getattr(subtable, attribute), reloaded)
                    for attribute in ("BacktrackClassDef", "InputClassDef", "LookAheadClassDef")
                )
                if position == index:
                    assert (saved[0], saved[1]) == (stock[0], stock[1]) == (None, stock[1])
                    forced += stock[2] == 2
                else:
                    assert saved == stock
                    ranges += 2 in (stock[0], stock[2])
        if name == "runs":
            assert forced and ranges

    @pytest.mark.parametrize("name", ["shared-input", "shared-input-format2-barrier"])
    def test_a_rule_over_several_input_glyphs_is_narrowed_to_each(self, name, tmp_path):
        """The rule over [A B], in a format-3 subtable or in a format-2 subtable whose input class holds both, is counted once for each glyph it covers and dispatched into each bucket of A and of B whose followers its first slot holds, and into no other, with its input narrowed to the one glyph and its context, cut at most into pieces, and records whole. The font chooses what it chose as built in every context and shapes as built."""
        unpacked = DISPATCH_FONTS[name]()
        sequences = pack_gsub.per_glyph_sequences(_settle_lookup(unpacked))
        (shared,) = [rule for rule in sequences["A"] if len(rule.input) > 1]
        assert shared.input == frozenset({"A", "B"}) and shared in sequences["B"]
        if name.endswith("barrier"):
            barrier = _settle_lookup(unpacked).SubTable[1].ExtSubTable
            assert barrier.Format == 2
            assert barrier.InputClassDef.classDefs["A"] == barrier.InputClassDef.classDefs["B"]
        reference = _shape_all(unpacked, tmp_path, DISPATCH_PROBES)
        font = DISPATCH_FONTS[name]()

        (entry,) = pack_gsub.pack_font(font, min_subtables=2, dispatch=True)["dispatched_lookups"]

        lookups = font["GSUB"].table.LookupList.Lookup
        assert entry["rules"] == sum(len(rules) for rules in sequences.values()) == 5
        buckets = pack_gsub.per_glyph_buckets(lookups, entry["lookup_index"])
        for glyph in ("A", "B"):
            for followers, _nested, bucket in buckets[glyph]:
                narrowed = [rule for rule in bucket if rule.records == shared.records]
                assert bool(narrowed) == bool(followers and followers & shared.lookahead[0])
                for rule in narrowed:
                    assert rule.input == frozenset({glyph}) and rule.backtrack == shared.backtrack
                    assert len(rule.lookahead) == len(shared.lookahead)
                    assert all(piece <= whole for piece, whole in zip(rule.lookahead, shared.lookahead))
        assert _dispatched_first_matches(lookups, entry["lookup_index"]) == _first_matches(
            _settle_lookup(unpacked)
        )
        assert _shape_all(font, tmp_path, DISPATCH_PROBES) == reference

    def test_the_pieces_of_a_refined_outer_rule_decompile_as_one_bucket(self):
        """A and A.alt1 are one family, so their outer rules share a group, which cuts A's followers {B, C} and A.alt1's {C, D} into {B}, {C} and {D}: each of the two outer rules is written as two pieces that name one nested lookup, `outer_packed_rules` counts the pieces, and `per_glyph_buckets` gives each glyph one bucket with the union of its pieces' followers. B's outer rule is in a group of its own and stays whole."""
        one = frozenset
        unpacked = _build_font(FEA_FAMILY)
        font = _build_font(FEA_FAMILY)

        (entry,) = pack_gsub.pack_font(font, min_subtables=2, dispatch=True)["dispatched_lookups"]

        lookups = font["GSUB"].table.LookupList.Lookup
        index = entry["lookup_index"]
        (nested,) = entry["nested_lookups"]
        assert (entry["outer_rules"], entry["outer_packed_rules"]) == (3, 5)
        assert {
            glyph: {rule.lookahead for rule in rules}
            for glyph, rules in pack_gsub.per_glyph_sequences(lookups[index]).items()
        } == {
            "A": {(one({"B"}),), (one({"C"}),)},
            "A.alt1": {(one({"C"}),), (one({"D"}),)},
            "B": {(one({"C"}),)},
        }
        assert {
            glyph: [bucket[:2] for bucket in glyph_buckets]
            for glyph, glyph_buckets in pack_gsub.per_glyph_buckets(lookups, index).items()
        } == {
            "A": [(one({"B", "C"}), nested)],
            "A.alt1": [(one({"C", "D"}), nested)],
            "B": [(one({"C"}), nested)],
        }
        assert _dispatched_first_matches(lookups, index) == _first_matches(_settle_lookup(unpacked))

    def test_a_zwnj_after_the_input_meets_its_own_bucket_first(self, tmp_path):
        """HarfBuzz skips a ZWNJ that a context slot does not hold and tries the slot on the glyph beyond it. In A ZWNJ C and A ZWNJ D the lookup as built matches its first rule, over [C D], through the ZWNJ, while the dispatch's outer rule over {uni200C} comes first and matches the ZWNJ itself, so the rule that names `uni200C` is chosen there instead and nothing else in the text changes: the one case the module docstring excepts, where a glyph has a rule that names `uni200C` in its first slot and the lookup as built chooses a rule that matches through a ZWNJ right after the input. Read as plain glyph positions the two choose the same in every context, and HarfBuzz shapes the rest of the probes the same, A ZWNJ B among them, where the rule that names `uni200C` comes before the one over [B C] that could match through the ZWNJ."""
        probes = ["AB", "AC", "AD", "A", "A‌", "A‌B", "A‌‌B", "A‌C", "A‌D"]
        through = {"A‌C", "A‌D"}
        unpacked = _build_font(FEA_ZWNJ_AFTER)
        reference = _shape_all(unpacked, tmp_path, probes)
        font = _build_font(FEA_ZWNJ_AFTER)

        (entry,) = pack_gsub.pack_font(font, min_subtables=2, dispatch=True)["dispatched_lookups"]

        lookups = font["GSUB"].table.LookupList.Lookup
        assert _dispatched_first_matches(lookups, entry["lookup_index"]) == _first_matches(
            _settle_lookup(unpacked)
        )
        shaped = _shape_all(font, tmp_path, probes)
        assert {probe: reference[probe][0] for probe in through} == {probe: "A.alt1" for probe in through}
        assert {probe: shaped[probe] for probe in through} == {
            probe: ["A.alt2", *reference[probe][1:]] for probe in through
        }
        assert reference["A‌B"][0] == "A.alt2"
        assert {probe: glyphs for probe, glyphs in shaped.items() if probe not in through} == {
            probe: glyphs for probe, glyphs in reference.items() if probe not in through
        }

    def test_a_rule_kept_whole_has_a_format3_subtable_in_each_nested_lookup_that_holds_it(self, tmp_path):
        """In `FEA_KEPT_WHOLE` A's first two rules cannot be refined (`test_a_refinement_that_would_drop_zwnj_from_a_nearer_slot_keeps_the_rule_whole`), so each nested lookup that holds one writes it as a format-3 subtable of its own, which `kept_format3` counts: both in the nested lookup of A's bucket for B and `uni200C`, between B's group, which goes at the beginning as its stream's first, and the group of A's rule with no lookahead, and the second again in the nested lookup of A's bucket with no lookahead. A's buckets decompile as the rules as built, whole, and the font shapes as built across a ZWNJ."""
        unpacked = _build_font(FEA_KEPT_WHOLE)
        a = pack_gsub.per_glyph_sequences(_settle_lookup(unpacked))["A"]
        reference = _shape_all(unpacked, tmp_path, KEPT_WHOLE_PROBES)
        assert reference["AB\u200cCD"][0] == reference["BC\u200cA"][-1] == "A.alt2"
        font = _build_font(FEA_KEPT_WHOLE)

        (entry,) = pack_gsub.pack_font(font, min_subtables=2, dispatch=True)["dispatched_lookups"]

        lookups = font["GSUB"].table.LookupList.Lookup
        index = entry["lookup_index"]
        first, second = entry["nested_lookups"]
        assert [
            [subtable.Format for subtable in pack_gsub._inner_subtables(lookups[position])]
            for position in (index, first, second)
        ] == [[2, 2], [2, 3, 3, 2], [3, 2]]
        assert (entry["format2_subtables"], entry["kept_format3"]) == (5, 3)
        assert pack_gsub.per_glyph_buckets(lookups, index)["A"] == [
            (frozenset({"B", pack_gsub.ZWNJ}), first, a),
            (None, second, a[1:]),
        ]
        assert _shape_all(font, tmp_path, KEPT_WHOLE_PROBES) == reference

    def test_per_glyph_buckets_reads_a_hand_built_dispatch(self):
        """Outer rules built by hand rather than by the packer: two that name the nested lookup at 2, over {B} and {C}, as the pieces of one refined rule are written, and one with no lookahead that names the nested lookup at 3, decompile as two buckets, the first with the union of the two pieces' followers, each with the rules its nested lookup holds for A."""
        one = frozenset
        lookups = _hand_dispatch([_a_rule((one({"B"}),), 2), _a_rule((one({"C"}),), 2), _a_rule((), 3)])

        assert pack_gsub.per_glyph_buckets(lookups, 1) == {
            "A": [(one({"B", "C"}), 2, [_a_rule((one({"B"}),), 0)]), (None, 3, [_a_rule((), 0)])]
        }

    def test_per_glyph_buckets_joins_only_consecutive_rules_that_have_followers(self):
        """Outer rules that name one nested lookup are one bucket only when they are consecutive and each has a lookahead: a shaper tries a rule between them before the later one, and a rule with no lookahead matches any follower. Here the rules over {B} and {D} name the nested lookup at 2 on either side of one over {C} that names the lookup at 3, and a last rule with no lookahead names the lookup at 2 again, so each is a bucket of its own."""
        one = frozenset
        at_2, at_3 = [_a_rule((one({"B"}),), 0)], [_a_rule((), 0)]
        lookups = _hand_dispatch(
            [_a_rule((one({"B"}),), 2), _a_rule((one({"C"}),), 3), _a_rule((one({"D"}),), 2), _a_rule((), 2)]
        )

        assert pack_gsub.per_glyph_buckets(lookups, 1) == {
            "A": [(one({"B"}), 2, at_2), (one({"C"}), 3, at_3), (one({"D"}), 2, at_2), (None, 2, at_2)]
        }

    @pytest.mark.parametrize("case", sorted(NOT_A_DISPATCH))
    def test_per_glyph_buckets_refuses_an_outer_rule_that_is_no_dispatch(self, case):
        lookups = _hand_dispatch([NOT_A_DISPATCH[case], _a_rule((), 3)])

        with pytest.raises(pack_gsub.PackError):
            pack_gsub.per_glyph_buckets(lookups, 1)

    @pytest.mark.parametrize("index", [0, 4])
    def test_per_glyph_buckets_refuses_a_lookup_that_is_not_chained_context(self, index):
        """A single substitution, bare or Extension-wrapped, is no dispatched lookup, and the refusal is a `PackError`, the error read-back reports as a divergence."""
        with pytest.raises(pack_gsub.PackError):
            pack_gsub.per_glyph_buckets(_hand_dispatch([_a_rule((), 3)]), index)

    @pytest.mark.parametrize("where", ["outer", "nested"])
    @pytest.mark.parametrize(
        ("fault", "slots"),
        [("format3-two-input-slots", 2), ("format3-no-input-slot", 0), ("format2-second-input-slot", 2)],
    )
    def test_a_rule_without_exactly_one_input_slot_refuses_to_decompile(self, fault, slots, where):
        """A `LogicalRule` has one input set, so a rule with a second input slot, which reads the glyph after the input as a lookahead slot does, or with none cannot be read as one. `per_glyph_sequences` refuses the lookup that holds such a rule, in a format-3 subtable or as a format-2 rule, and `per_glyph_buckets` the dispatch whose outer or nested lookup holds it, each with a `PackError` that says how many input slots the rule has. The same lookups decompile until the rule gains or loses the slot."""
        one = frozenset
        held = {1: [_a_rule((one({"B"}),), 2), _a_rule((), 3)], 2: [_a_rule((one({"B"}),), 0)]}
        position = 1 if where == "outer" else 2
        lookups = _hand_dispatch(held[1])
        if fault.startswith("format2"):
            lookups[position] = _format2_lookup(held[position])
        assert pack_gsub.per_glyph_sequences(lookups[position]) == {"A": held[position]}
        assert pack_gsub.per_glyph_buckets(lookups, 1) == {
            "A": [(one({"B"}), 2, held[2]), (None, 3, [_a_rule((), 0)])]
        }
        subtable = lookups[position].SubTable[0]
        assert subtable.Format == (2 if fault.startswith("format2") else 3)
        if fault == "format3-two-input-slots":
            subtable.InputCoverage = subtable.InputCoverage * 2
        elif fault == "format3-no-input-slot":
            subtable.InputCoverage = []
        else:
            class_set = next(class_set for class_set in subtable.ChainSubClassSet if class_set)
            rule = class_set.ChainSubClassRule[0]
            rule.Input = [subtable.InputClassDef.classDefs["A"]]
            rule.InputGlyphCount = 2
        refusal = f"format-{subtable.Format} rule has {slots} input slots"

        with pytest.raises(pack_gsub.PackError, match=refusal):
            pack_gsub.per_glyph_sequences(lookups[position])
        with pytest.raises(pack_gsub.PackError, match=refusal):
            pack_gsub.per_glyph_buckets(lookups, 1)

    def test_the_stats_agree_with_the_lookups_written(self, dispatched_case):
        """The `dispatched_lookups` entry has the keys `dispatch_lookup` documents, and each count is what the font holds: `rules` the rules as built, counted once for each glyph a rule covers; `bucketed_rules` the rules each bucket allows (`_allowed`), summed over the buckets; `outer_rules` the buckets; `outer_packed_rules` and `nested_packed_rules` the rules the outer and nested lookups store, no fewer than the rules they hold whole; and `format2_subtables` and `kept_format3` their subtables of each format, which are all their subtables."""
        _name, unpacked, dispatched, entry = dispatched_case
        lookups = dispatched["GSUB"].table.LookupList.Lookup
        sequences = pack_gsub.per_glyph_sequences(_settle_lookup(unpacked))
        buckets = pack_gsub.per_glyph_buckets(lookups, entry["lookup_index"])
        outer = lookups[entry["lookup_index"]]
        nested = [lookups[position] for position in entry["nested_lookups"]]
        formats = [
            subtable.Format for lookup in [outer, *nested] for subtable in pack_gsub._inner_subtables(lookup)
        ]

        assert set(entry) == {
            "lookup_index",
            "rules",
            "bucketed_rules",
            "outer_rules",
            "outer_packed_rules",
            "nested_lookups",
            "nested_packed_rules",
            "format2_subtables",
            "kept_format3",
        }
        assert entry["rules"] == sum(len(rules) for rules in sequences.values())
        assert entry["bucketed_rules"] == sum(
            len(_allowed(sequences[glyph], next(iter(followers)) if followers else None))
            for glyph, glyph_buckets in buckets.items()
            for followers, _nested, _rules in glyph_buckets
        )
        assert entry["outer_rules"] == sum(len(glyph_buckets) for glyph_buckets in buckets.values())
        assert entry["outer_packed_rules"] == _stored_rule_count(outer) >= entry["outer_rules"]
        assert entry["nested_packed_rules"] == sum(_stored_rule_count(lookup) for lookup in nested)
        assert entry["nested_packed_rules"] >= entry["bucketed_rules"]
        assert entry["format2_subtables"] == formats.count(2)
        assert entry["kept_format3"] == formats.count(3)
        assert formats.count(2) + formats.count(3) == len(formats)

    def test_dispatch_is_deterministic(self, dispatched_case):
        name, _unpacked, dispatched, entry = dispatched_case
        again = DISPATCH_FONTS[name]()

        stats = pack_gsub.pack_font(again, min_subtables=2, dispatch=True)

        assert stats == {"packed_lookups": [], "dispatched_lookups": [entry]}
        first, second = io.BytesIO(), io.BytesIO()
        dispatched.save(first)
        again.save(second)
        assert first.getvalue() == second.getvalue()

    def test_dispatch_false_packs_as_without_it(self, packed_pair):
        """`dispatch=False` packs as `pack_font` does by default: the same stats, with no dispatched lookup, no lookup added, and the same bytes."""
        unpacked, packed, stats, _reference, _tmp_path = packed_pair
        font = _build_font()

        assert pack_gsub.pack_font(font, min_subtables=2, dispatch=False) == stats

        assert stats["dispatched_lookups"] == [] and len(stats["packed_lookups"]) == 1
        lookup_list = font["GSUB"].table.LookupList
        assert (
            lookup_list.LookupCount
            == len(lookup_list.Lookup)
            == unpacked["GSUB"].table.LookupList.LookupCount
        )
        first, second = io.BytesIO(), io.BytesIO()
        packed.save(first)
        font.save(second)
        assert first.getvalue() == second.getvalue()

    def test_dispatch_lookup_puts_a_new_lookup_at_the_index_and_leaves_the_old_one_as_it_was(
        self, dispatched_pair
    ):
        """Called on a LookupList's own list, `dispatch_lookup` returns the entry `pack_font` reports and puts the outer lookup at the index as a new object. The lookup that was there keeps its subtables, so a caller that still holds it reads the rules as built."""
        _unpacked, _dispatched, stats, _tmp_path = dispatched_pair
        font = _build_font()
        lookups = font["GSUB"].table.LookupList.Lookup
        index = _settle_index(font)
        original = lookups[index]
        subtables = list(original.SubTable)
        sequences = pack_gsub.per_glyph_sequences(original)

        entry = pack_gsub.dispatch_lookup(lookups, index, font.getGlyphOrder())

        assert [entry] == stats["dispatched_lookups"]
        assert lookups[index] is not original
        assert original.SubTableCount == len(subtables)
        assert all(actual is expected for actual, expected in zip(original.SubTable, subtables, strict=True))
        assert pack_gsub.per_glyph_sequences(original) == sequences

    def test_a_lookup_of_format2_subtables_alone_dispatches_and_does_not_repack(self, tmp_path):
        """The dispatch buckets format-2 rules with the rest, so it takes a lookup that holds no format-3 subtable, which `pack_lookup` leaves alone for want of anything to repack. Read-back holds an undispatched settlement lookup to the subtable minimum by its count alone (`check_settle` in engine/build-rs/src/readback_settle.rs), so the dispatch must not ask for a format-3 subtable. The lookup here is the toy font's, packed into format-2 groups first."""
        reference = _shape_all(_build_font(), tmp_path, DISPATCH_PROBES)
        font = _build_font()
        pack_gsub.pack_font(font, min_subtables=2)
        lookup = _settle_lookup(font)
        count = len(lookup.SubTable)
        assert count > 1 and {subtable.Format for subtable in pack_gsub._inner_subtables(lookup)} == {2}

        assert pack_gsub.pack_font(font, min_subtables=count) == {
            "packed_lookups": [],
            "dispatched_lookups": [],
        }
        assert pack_gsub.pack_font(font, min_subtables=count + 1, dispatch=True) == {
            "packed_lookups": [],
            "dispatched_lookups": [],
        }
        stats = pack_gsub.pack_font(font, min_subtables=count, dispatch=True)

        assert stats["packed_lookups"] == [] and len(stats["dispatched_lookups"]) == 1
        assert _shape_all(font, tmp_path, DISPATCH_PROBES) == reference

    def test_two_qualifying_lookups_each_dispatch_with_their_own_nested_lookups(self, tmp_path):
        """With a second qualifying lookup after the first, `pack_font` dispatches both in LookupList order: each outer lookup keeps its index, the first's nested lookups follow the lookups the font defines and the second's follow those, `LookupCount` counts them all, each chooses what it chose as built in every context, and the font shapes as built, B A C reaching the second lookup."""
        unpacked = _build_font(FEA_TWO)
        defined = unpacked["GSUB"].table.LookupList.Lookup
        indices = [index for index, lookup in enumerate(defined) if _is_chained_context(lookup)]
        reference = _shape_all(unpacked, tmp_path, DISPATCH_PROBES)
        assert reference["BAC"][1] == "A.alt2"
        font = _build_font(FEA_TWO)

        stats = pack_gsub.pack_font(font, min_subtables=2, dispatch=True)

        assert stats["packed_lookups"] == []
        first, second = stats["dispatched_lookups"]
        lookup_list = font["GSUB"].table.LookupList
        assert [first["lookup_index"], second["lookup_index"]] == indices
        assert first["nested_lookups"] and second["nested_lookups"]
        assert first["nested_lookups"] + second["nested_lookups"] == list(
            range(len(defined), lookup_list.LookupCount)
        )
        assert lookup_list.LookupCount == len(lookup_list.Lookup)
        for index in indices:
            assert _dispatched_first_matches(lookup_list.Lookup, index) == _first_matches(defined[index])
        assert _shape_all(font, tmp_path, DISPATCH_PROBES) == reference
