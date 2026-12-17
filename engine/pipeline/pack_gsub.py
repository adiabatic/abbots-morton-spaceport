"""Write the settlement lookup, after compilation, as a dispatch on the glyph after the input, with its outer and nested lookups packed into shared-ClassDef format-2 subtables.

`compile_font` calls `pack_font` with `dispatch` before the first save of every compile that builds GSUB. `pack_font` takes each qualifying chained-context lookup of the compiled GSUB, which at the shipped alphabet's scale is `qs_settle` alone, and `dispatch_lookup` replaces it, at its own index, with an outer lookup that reads the glyph after the input and calls a nested lookup holding only the rules that glyph allows. The outer lookup and every nested one are grouped and refined into format-2 subtables (`_rules_lookup`, through `_group_rules`), as the paragraphs after the dispatch's measurement describe. Without `dispatch`, `pack_font` repacks each qualifying lookup in place as one lookup (`pack_lookup`), with the same grouping and refinement; no build takes that path, and `engine/test_pack_gsub.py` exercises it.

A shaper tries an input glyph's rules in order until one matches, and nearly every rule it rejects fails at its first lookahead slot. The dispatch chooses a glyph's rules by that slot before a shaper tries them. For an input glyph and a glyph that may follow it, the rules that can match are those whose first lookahead slot holds the follower and those with no lookahead; followers that allow the same ordered list share a bucket (`_buckets`), so a glyph's buckets have disjoint follower sets, each keeps its rules in the glyph's order, and first-match-wins picks in a bucket what it picks in the whole list. Grouping the rules by equal first lookahead sets would not do: those sets can overlap without being equal, and a rule left out of a bucket it can match in loses its place in the order. Bucketing reads each glyph's rules from the lookup as feaLib compiled it (`per_glyph_sequences`), native format-2 subtables included and before any refinement, so the refinement below cuts a bucket's rules only by the sets beside them in their group. The outer lookup has, for each input glyph, one rule a bucket, with no backtrack, the bucket's followers as its one lookahead slot and one record at sequence index 0 naming a nested lookup: first the bucket whose followers hold `uni200C`, then the others in the order of the rules they hold, and last a rule with no lookahead for the glyph's rules that have none, which serves the end of the text and a follower no rule names. The nested lookups are appended to the LookupList, and the k-th holds the k-th bucket of every input glyph that has one, each rule whole, with its input narrowed to the one glyph, so a nested lookup reached at a glyph tries that glyph's bucket and nothing else. A rule is repeated in every bucket whose followers its first slot holds, and a rule with no lookahead in every bucket of its glyph. The outer and nested lookups take the compiled lookup's type and flag, and a rule either of them keeps whole gets a format-3 subtable of its own (`_format3_subtable`). Only the outer lookup's records reach a nested lookup, and the outer lookup applies it at the position its own pass has reached, so the nested lookups share that single pass and backtrack still sees settled neighbors, as any split of the settlement lookup must. The dispatch works only in a shaper that gives a nested lookup the glyphs outside the outer rule's input, which the OpenType specification does not require; HarfBuzz, CoreText, DirectWrite and Uniscribe do, by the runs of `engine/tools/nested_lookup_kit.py` that issue #639 records, and no other shaper has been asked. `per_glyph_buckets` decompiles a dispatched lookup.

Each bucket holds every rule its followers allow, so the dispatch chooses what the compiled lookup it replaces chooses in every buffer read as plain glyph positions. HarfBuzz reads an outer rule's slot through a ZWNJ its set lacks, as it reads any context slot. The bucket whose followers hold `uni200C` is a glyph's first, so a ZWNJ after the input is matched by that bucket's outer rule, by whichever of its pieces reads it since they name one nested lookup, before the outer rule of any other bucket is tried on the glyph beyond. That bucket holds the rules that name `uni200C` in their first slot and those with no lookahead. A rule whose first slot lacks `uni200C` is not in it, though in the compiled lookup HarfBuzz tries such a rule on the glyph beyond the ZWNJ. So in HarfBuzz the dispatch differs from the compiled lookup only where a glyph has a rule that names `uni200C` in its first slot and the compiled lookup's choice is a rule that matches through a ZWNJ after the input. No settlement rule matches through one (`emit_gsub._assert_no_match_across_zwnj`). The bucket order closes, at the first lookahead slot, the leak the ZWNJ lock and the boundary rows' order close in a lookup that holds its own rules (`TestTheZwnjLock` in `engine/test_sweep_font.py`); the lock and the row order stay for the later lookahead slots, the backtrack, and a lookup too small to dispatch. HarfBuzz also flags the input and its follower unsafe to break wherever an outer rule matches, whether or not a nested rule then does, so the dispatch gives the glyphs and positions the compiled lookup gives, and unsafe-to-break flags wherever that lookup gives them and in more places.

Measured on the built Senior Regular against a build that packs its settlement lookup as one lookup (`pack_font` without `dispatch`), with harfbuzz 12.3.2 through uharfbuzz 0.53.3, in Low Power Mode on the 18-core M5 Pro 48 GiB MacBook Pro: HarfBuzz shapes random five-symbol texts over the build's alphabet, buffer setup included, in about a quarter of the time (25.0 µs to 6.3 µs a text), with the same glyphs, clusters and positions over random texts of one to seven symbols in every smoke configuration, and the OTF is 28% smaller (2,872,272 to 2,057,532 bytes), its GSUB 29% smaller, and the WOFF2 7% smaller (304,004 to 281,824 bytes).

FEA has no syntax that requests chain-context format 2. feaLib builds each ruleset (the rules between `subtable;` breaks) in every format it can and keeps the smallest. Format 2 is possible only when all the ruleset's class sets fit shared ClassDefs; when they do not, feaLib writes one format-3 subtable per rule. In an Extension-wrapped lookup, as the settlement lookup and so its outer and nested lookups are, each subtable costs 10 bytes of the lookup's uint16 offset space. Unpacked, the settlement lookup of the simulated-prospect table measured less subtable-offset headroom than the 16,384-byte floor that read-back enforces (`SUBTABLE_OFFSET_HEADROOM_FLOOR` in engine/build-rs/src/readback.rs), and a measured ceiling showed that tightening the liveness filter could not recover the difference. Format 2 spends those 10 bytes once per group of class-compatible rules. Rules grouped as they come share a group only when their sets happen to be equal or disjoint, so the group count grows faster than the alphabet; the refinement below cuts the rules of a group into pieces that share its ClassDefs, so a family's rules share groups and the group count tracks their bytes and how far their sets disagree. The settlement lookup may be divided into subtables but not into per-family lookups, because subtables share the lookup's single left-to-right pass, so backtrack still sees settled neighbors.

Grouping changes only the encoding. Each format-3 subtable is one rule: a coverage set per slot, plus SubstLookupRecords that name the lookups it applies, for a settlement rule the single-substitution lookups the emitter defines by name (`emit_gsub._settle_outcome_lookups`) and for an outer rule its nested lookup. The pass groups class-compatible rules and replaces each group with one ChainContextSubst format 2 subtable that reuses those SubstLookupRecords unchanged, wrapped in Extension when the lookup is type 7. Within a group, every backtrack set must be equal to or disjoint from every other, because they share the group's one backtrack ClassDef. The same holds for the lookahead sets and for the input sets. A rule may join only a group at or after the last group any of its input glyphs used, so each input glyph still meets its rules in their original order. Generated rules never reference class 0 (the class of unclassed glyphs), every referenced glyph is explicitly classed, and the rules in a ChainSubClassSet keep their original per-glyph order.

The pass refines each rule within the group that holds it (`_RefiningGroup`), and a group holds the rules of one family. A rule's family is its input glyph's name up to the first dot (`_family`), the key `emit_gsub` puts its `subtable;` breaks at, or the set of those names for a rule with several input glyphs, so a letter's plain, locked (`.noentry`) and marker inputs are one family. On each side a group's classes are the atoms of the slot sets of the rules it holds, the coarsest partition in which every one of those sets is a union of parts (`_Partition`), and each rule is written as the product of the atoms inside its slots, one piece per combination, so every piece of the group draws its classes from the same two partitions. A rule joins a group when the pieces it adds there, its own and those of the rules already there that its sets cut, exceed the pieces it takes in a group of its own by at most `REFINE_SLACK`; otherwise it goes to a later group or a new one, as a rule over the byte cap does. A family's sets cut one another most in its farthest lookahead slots, where a broad class cut by the atoms of every set of the family falls apart into nearly one glyph a part; within a group it is cut only by the sets of the rules beside it. HarfBuzz reads a context class for every piece it rejects, so in the settlement lookup packed as one lookup the pieces before a letter's matching rule are most of its time on the lookup, and each group of a letter it enters costs it about as much as twenty pieces. Measured on the settlement lookup packed as one lookup (`pack_lookup`) at 47 symbols with harfbuzz 12.3.2, in Low Power Mode on the 18-core M5 Pro 48 GiB MacBook Pro, against cutting every rule by its whole family's atoms: HarfBuzz shapes random four- and five-symbol texts in 0.77 of the time (30.6 µs to 23.7 µs a text) and texts that spell the contexts of the `settle:bk1-la4` rules in 0.68 (76.7 µs to 52.3 µs), with the same glyphs and positions, the font holds about a fifth fewer pieces in a little over twice the groups, and the OTF is about 5% smaller and the WOFF2 about 9%. A smaller slack gives fewer pieces in more groups, each with its own ClassDef arrays: at 12, 0.70 of the time and an OTF 27% larger. Refinement also covers the rules whose own slot sets cannot share a ClassDef, which format 2 cannot write as they stand: in the real table one lookahead slot holds the singleton {qsNo} and another a broad class that also holds qsNo. `readback_summary.json` reports the pieces the nested lookups hold (`checked.settle_font_rules`) beside the rules their buckets hold whole (`checked.settle_bucketed_rules`) and the plan's rules (`checked.settle_rules`). Read as plain glyph positions, a rule's pieces are disjoint and together match exactly the contexts the rule matched. HarfBuzz does not read context slots as plain positions, though: it skips a ZWNJ (`uni200C`, the only default-ignorable glyph the font maps) that a backtrack or lookahead slot does not hold, and tries that slot on the glyph beyond it; the formation guard's ZWNJ-explicit rows and the settlement table's boundary rows are ordered for this (`emit_gsub`'s module docstring, stage 2, and `emit_gsub._assert_no_match_across_zwnj`). So a piece that lacks `uni200C` in a slot where the rule holds it can skip a ZWNJ that the rule matches in that slot, read the later slots one glyph further on, and match a buffer the rule does not. In the farthest slot on a side the rule has already matched, so dropping `uni200C` there is harmless. A group never cuts a slot short of the farthest on its side where a rule holds `uni200C`: a rule that would need such a cut goes to another group, and the atom such a slot holds is never cut again (`_Partition.whole`). A rule whose own sets need such a cut is not refined: it keeps a format-3 subtable, its original one in `pack_lookup`, placed in its input stream where a new group would go. Otherwise the pieces match exactly the buffers the rule matched, and since they share its outcome their order among themselves changes nothing; they take the rule's place in its input stream in product order, backtrack outermost and each slot's atoms in glyph order, and a rule that a later rule cuts is replaced by its new pieces in the same place. The refinement happens here, after the plan and never in `emit_gsub` or the crate, because the crate's fold (`fold::assert_outcome_partition`) and the witness stage fail the build on a rule that no window first-matches, and many pieces are reached by no string.

When every rule in a run has a single input glyph, as every rule of the dispatch has, the rules split into one stream per input glyph. Streams are processed largest first, with ties in first-seen order, and each stream keeps its rules in their original order. A rule joins the earliest group of its family at or after the stream's previous group that takes it, and otherwise a new group or its kept format-3 subtable goes immediately after the stream's previous group, or at the beginning for the stream's first rule. This is the earliest legal position, and it leaves the groups after it free for the stream's later rules to share. A run that contains any multi-glyph input keeps its original order and appends new groups and kept subtables.

A lookup qualifies (`_qualifies`) when it is chained-context, has at least `min_subtables` subtables, all of format 2 or 3, and every rule has one input slot and substitutes only at sequence index 0; `pack_lookup` also needs one subtable of format 3, since it leaves native format-2 subtables as they are, and the dispatch does not, since it buckets their rules with the rest. Read-back holds a settlement lookup that keeps its own rules to the same minimum (`check_settle` in engine/build-rs/src/readback_settle.rs). At the shipped alphabet's scale only `qs_settle` qualifies; the guarded-formation lookup's multi-input forming rows disqualify it. `pack_lookup` leaves native format-2 subtables from feaLib in place as barriers: each contiguous run of format-3 subtables is refined and packed on its own, so no rule crosses a native subtable. The dispatch has no barriers, since it buckets every rule of a glyph, a native subtable's among them, in the glyph's order.

hb.repack cannot split a chained-context subtable, so the rule tables of one group must stay under the uint16 offsets inside it. A group keeps a running total of its pieces' bytes, which grows when a rule it takes cuts the rules already there, and refuses a rule that would take it past `GROUP_RULE_BYTES_CAP`, which sends the rule to a later group or a new one, as the slack does. The cap sits under read-back's ceiling (`GROUP_RULE_BYTES_CEILING` in engine/build-rs/src/readback.rs), so a group this pass writes never trips it, and each group it adds costs 10 bytes of its lookup's subtable-offset headroom. `largest_group` measures the written groups of a lookup; `compile_font` stops a build whose group passes hb.repack's limit before the save, and read-back holds the largest group of the outer and nested lookups to its ceiling.

The outer lookup's format-2 subtables, and each format-2 subtable `pack_lookup` leaves in a lookup, a native one among them, get their backtrack and lookahead ClassDefs as arrays (`_array_class_def`): ClassDef format 1, one class per glyph from the first classed glyph to the last. fontTools writes a ClassDef in whichever format is smaller, and for these that is format 2, sorted ranges of glyphs, which HarfBuzz searches each time it tries a rule: it scans a glyph's rules in order and reads the class of the next glyph or two for each rule it rejects. The array makes that read one index. The classes are the same, so every rule matches what it matched; the OTF grows by the arrays, about four bytes per glyph of the glyph order for each subtable, and the input ClassDef, read once per glyph, keeps fontTools' choice. Measured on the settlement lookup packed as one lookup at 47 symbols with harfbuzz 12.3.2, where a base letter has thousands of rules, HarfBuzz shapes random five-symbol texts in 0.64 of the time (51.4 µs to 32.8 µs a text, in Low Power Mode on the 18-core M5 Pro 48 GiB MacBook Pro), with the same glyphs and positions, for 0.22 MB more OTF. The nested lookups keep fontTools' choice: every input glyph scans the outer lookup, while a dispatched glyph rejects few rules in a nested lookup, and the nested lookups hold many times the outer lookup's subtables. Measured on a dispatch derived from the built Senior Regular outside the build, with HarfBuzz shaping random five- and seven-symbol texts, arrays in every nested subtable make the OTF well over half again as large for about a seventh less shaping time, and arrays in the outer lookup alone cost a few percent of the OTF for a few percent of the time. The arrays share each subtable's 16-bit offset space with its rule sets, so `compile_font`'s check before the save counts them with the rules (`group_sizes`).

Read-back checks the dispatch on the written font: `check_settle` (engine/build-rs/src/readback_settle.rs) decompiles it through `per_glyph_buckets`, derives the rules each follower of a glyph allows from the plan alone, and reassembles each bucket's rules from their pieces, without calling this module's bucketing or refinement. gate:conform then shapes the dispatched font like any other build.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from functools import cache
from itertools import product
from math import prod
from typing import Any

MIN_SUBTABLES = 64
GROUP_RULE_BYTES_CAP = 48_000
# The most pieces a rule may add to a group, its own and those of the group's rules its sets cut, beyond the pieces it takes in a group of its own (the module docstring has the measurement).
REFINE_SLACK = 24
CONTEXT_CLASS_DEFS = ("BacktrackClassDef", "LookAheadClassDef")
ZWNJ = "uni200C"


class PackError(Exception):
    pass


@dataclass(frozen=True)
class LogicalRule:
    """One chained-context rule as slot glyph-sets: backtrack closest-first as stored, one input set, lookahead near-to-far, and the substitution records as (sequence index, lookup index) pairs."""

    backtrack: tuple[frozenset[str], ...]
    input: frozenset[str]
    lookahead: tuple[frozenset[str], ...]
    records: tuple[tuple[int, int], ...]


def _inner_subtables(lookup: Any) -> list[Any]:
    if lookup.LookupType == 7:
        return [subtable.ExtSubTable for subtable in lookup.SubTable]
    return list(lookup.SubTable)


def _records_of(subtable: Any) -> tuple[tuple[int, int], ...]:
    return tuple(
        (record.SequenceIndex, record.LookupListIndex) for record in subtable.SubstLookupRecord or []
    )


def _format3_rule(subtable: Any) -> LogicalRule:
    """The rule a format-3 subtable holds. Raises `PackError` unless it has exactly one input slot: a second one reads the glyph after the input as a lookahead slot does, and a `LogicalRule` has no place for it."""
    if len(subtable.InputCoverage or []) != 1:
        raise PackError(f"format-3 rule has {len(subtable.InputCoverage or [])} input slots, expected one")
    return LogicalRule(
        backtrack=tuple(frozenset(coverage.glyphs) for coverage in subtable.BacktrackCoverage or []),
        input=frozenset(subtable.InputCoverage[0].glyphs),
        lookahead=tuple(frozenset(coverage.glyphs) for coverage in subtable.LookAheadCoverage or []),
        records=_records_of(subtable),
    )


def _class_sets(class_defs: dict[str, int]) -> dict[int, frozenset[str]]:
    by_class: dict[int, set[str]] = {}
    for glyph, klass in class_defs.items():
        by_class.setdefault(klass, set()).add(glyph)
    return {klass: frozenset(glyphs) for klass, glyphs in by_class.items()}


def _classed(sets: dict[int, frozenset[str]], klass: int, slot: str) -> frozenset[str]:
    """Return the glyphs a packed rule's class number stands for. Raise `PackError` when the ClassDef assigns no glyph to that class, since no glyph could ever match the rule; read-back catches the error and reports it as a divergence."""
    members = sets.get(klass)
    if members is None:
        raise PackError(f"packed rule references {slot} class {klass}, which classes no glyph")
    return members


def _format2_rules(subtable: Any) -> dict[str, list[LogicalRule]]:
    """Return the ordered rules a format-2 subtable applies to each input glyph. The rules of one ChainSubClassSet apply, in order, to every covered glyph of that input class. Raises `PackError` for a rule with more than one input slot, as `_format3_rule` does."""
    backtrack_sets = _class_sets(subtable.BacktrackClassDef.classDefs)
    input_sets = _class_sets(subtable.InputClassDef.classDefs)
    lookahead_sets = _class_sets(subtable.LookAheadClassDef.classDefs)
    covered = set(subtable.Coverage.glyphs)
    out: dict[str, list[LogicalRule]] = {}
    for input_class, class_set in enumerate(subtable.ChainSubClassSet or []):
        if class_set is None:
            continue
        input_glyphs = input_sets.get(input_class, frozenset()) & covered
        if not input_glyphs:
            raise PackError(f"format-2 ChainSubClassSet {input_class} matches no covered glyph")
        for rule in class_set.ChainSubClassRule:
            if 0 in (rule.Backtrack or []) or 0 in (rule.LookAhead or []):
                raise PackError("packed rule references class 0")
            if rule.Input:
                raise PackError(f"format-2 rule has {len(rule.Input) + 1} input slots, expected one")
            logical = LogicalRule(
                backtrack=tuple(
                    _classed(backtrack_sets, klass, "backtrack") for klass in rule.Backtrack or []
                ),
                input=frozenset(input_glyphs),
                lookahead=tuple(
                    _classed(lookahead_sets, klass, "lookahead") for klass in rule.LookAhead or []
                ),
                records=_records_of(rule),
            )
            for glyph in input_glyphs:
                out.setdefault(glyph, []).append(logical)
    return out


def per_glyph_sequences(lookup: Any) -> dict[str, list[LogicalRule]]:
    """Return, for each glyph that can occupy the input slot, the ordered rules that cover it. First-match-wins only orders rules that share an input glyph, so these sequences capture everything subtable and rule order decide."""
    out: dict[str, list[LogicalRule]] = {}
    for subtable in _inner_subtables(lookup):
        if subtable.Format == 3:
            rule = _format3_rule(subtable)
            for glyph in sorted(rule.input):
                out.setdefault(glyph, []).append(rule)
        elif subtable.Format == 2:
            for glyph, rules in _format2_rules(subtable).items():
                out.setdefault(glyph, []).extend(rules)
        else:
            raise PackError(f"unexpected chained-context subtable format {subtable.Format}")
    return out


def group_rule_bytes(subtable: Any) -> int:
    """Return the bytes of a format-2 chained-context subtable's ChainSubClassRule tables, from its decompiled or packed rules. A rule is four uint16 counts, a uint16 class per backtrack slot, per input slot after the first, and per lookahead slot, and a 4-byte SubstLookupRecord per substitution."""
    total = 0
    for class_set in subtable.ChainSubClassSet or []:
        if class_set is None:
            continue
        for rule in class_set.ChainSubClassRule:
            slots = len(rule.Backtrack or []) + len(rule.Input or []) + len(rule.LookAhead or [])
            total += 8 + 2 * slots + 4 * len(rule.SubstLookupRecord or [])
    return total


def _rule_bytes(rule: LogicalRule) -> int:
    """The bytes `group_rule_bytes` counts for this rule once it is written into a format-2 group, whose rules have one input slot."""
    return 8 + 2 * (len(rule.backtrack) + len(rule.lookahead)) + 4 * len(rule.records)


def context_class_def_bytes(subtable: Any, order: Mapping[str, int]) -> int:
    """Return the bytes a format-2 chained-context subtable's backtrack and lookahead ClassDefs take as arrays (`_array_class_def`), with `order` each glyph's index in the glyph order: for each one that classes a glyph, three uint16s and a uint16 per glyph from its first classed glyph to its last."""
    total = 0
    for attribute in CONTEXT_CLASS_DEFS:
        class_def = getattr(subtable, attribute, None)
        glyphs = [order[glyph] for glyph in (class_def.classDefs or {})] if class_def is not None else []
        if glyphs:
            total += 6 + 2 * (max(glyphs) - min(glyphs) + 1)
    return total


def group_sizes(lookup: Any, order: Mapping[str, int]) -> list[tuple[int, int, int]]:
    """Return, for each format-2 chained-context subtable of the lookup, its index in the lookup, its `group_rule_bytes`, and its `context_class_def_bytes`, which is 0 for a subtable whose context ClassDefs are not this pass's arrays, since fontTools writes those in whichever format is smaller."""
    sizes = []
    for index, subtable in enumerate(_inner_subtables(lookup)):
        if type(subtable).__name__ != "ChainContextSubst" or subtable.Format != 2:
            continue
        arrays = isinstance(getattr(subtable, CONTEXT_CLASS_DEFS[-1], None), _array_class_def())
        sizes.append(
            (index, group_rule_bytes(subtable), context_class_def_bytes(subtable, order) if arrays else 0)
        )
    return sizes


def largest_group(lookup: Any) -> tuple[int, int | None]:
    """Return the `group_rule_bytes` of the lookup's largest format-2 chained-context subtable and that subtable's index in the lookup, the first of equals, or (0, None) when the lookup holds none."""
    largest, largest_index = 0, None
    for index, subtable in enumerate(_inner_subtables(lookup)):
        if type(subtable).__name__ != "ChainContextSubst" or subtable.Format != 2:
            continue
        size = group_rule_bytes(subtable)
        if largest_index is None or size > largest:
            largest, largest_index = size, index
    return largest, largest_index


def _qualifies(lookup: Any, min_subtables: int, needs_format3: bool = True) -> bool:
    """Whether a chained-context lookup is one this module writes: at least `min_subtables` subtables, all of format 2 or 3, every rule with one input slot and substituting only at sequence index 0, and, with `needs_format3`, at least one subtable of format 3, without which `pack_lookup` has nothing to repack. The dispatch buckets format-2 rules with the rest, so it asks for none."""
    subtables = _inner_subtables(lookup)
    if len(subtables) < min_subtables:
        return False
    for subtable in subtables:
        if type(subtable).__name__ != "ChainContextSubst" or subtable.Format not in (2, 3):
            return False
        if subtable.Format == 2:
            for class_set in subtable.ChainSubClassSet or []:
                if class_set is None:
                    continue
                for rule in class_set.ChainSubClassRule:
                    if rule.InputGlyphCount != 1 or any(
                        record.SequenceIndex != 0 for record in rule.SubstLookupRecord or []
                    ):
                        return False
            continue
        if len(subtable.InputCoverage or []) != 1:
            return False
        if any(record.SequenceIndex != 0 for record in subtable.SubstLookupRecord or []):
            return False
    return not needs_format3 or any(subtable.Format == 3 for subtable in subtables)


class _Group:
    """A format-2 subtable as `_format2_subtable` writes it: its rules, each glyph's backtrack, lookahead and input class as the set of glyphs that class holds, and the running total of its rules' bytes."""

    __slots__ = ("backtrack_sets", "lookahead_sets", "input_sets", "rules", "rule_bytes")

    def __init__(self) -> None:
        self.backtrack_sets: dict[str, frozenset[str]] = {}
        self.lookahead_sets: dict[str, frozenset[str]] = {}
        self.input_sets: dict[str, frozenset[str]] = {}
        self.rules: list[LogicalRule] = []
        self.rule_bytes = 0

    def add(self, rule: LogicalRule) -> None:
        """Append a rule whose slot sets are classes of the group, or glyphs it does not class yet."""
        for owner, sets in (
            (self.backtrack_sets, rule.backtrack),
            (self.lookahead_sets, rule.lookahead),
            (self.input_sets, (rule.input,)),
        ):
            for candidate in sets:
                for glyph in candidate:
                    owner[glyph] = candidate
        self.rules.append(rule)
        self.rule_bytes += _rule_bytes(rule)


def _family(glyph: str) -> str:
    """The input family a glyph belongs to: its name up to the first dot, the key `emit_gsub` breaks the settlement rules into subtables by, so a letter's plain, locked and marker inputs are one family."""
    return glyph.split(".")[0]


def _rule_family(rule: LogicalRule) -> frozenset[str]:
    return frozenset(_family(glyph) for glyph in rule.input)


# How one side of a group would be cut to take a rule: for each atom the rule's slot sets touch (None for the glyphs no atom holds yet), its glyphs keyed by the bit mask of the rule's slots that hold them, 0 for the atom's glyphs outside them; and how many parts land in each slot.
_Cut = tuple[dict[int | None, dict[int, list[str]]], list[int]]


class _Partition:
    """One side of a `_RefiningGroup`: the atoms of the slot sets of the group's rules on that side, which slots of which rules hold each atom, and the atoms that must stay whole."""

    __slots__ = ("atom_of", "atoms", "holders", "whole", "next_atom")

    def __init__(self) -> None:
        self.atom_of: dict[str, int] = {}
        self.atoms: dict[int, frozenset[str]] = {}
        self.holders: dict[int, list[tuple[int, int]]] = {}  # atom -> (rule position, slot)
        # The atoms a slot short of the farthest on this side holds with `ZWNJ` (the module docstring).
        self.whole: set[int] = set()
        self.next_atom = 0

    def cut(self, sets: tuple[frozenset[str], ...]) -> _Cut | None:
        """How the atoms would be cut so that each of `sets` is a union of them (`_Cut`), or None when the cut would split an atom that must stay whole or put more than one part in a slot short of the farthest that holds `ZWNJ`."""
        masks: dict[str, int] = {}
        for slot, candidate in enumerate(sets):
            for glyph in candidate:
                masks[glyph] = masks.get(glyph, 0) | 1 << slot
        touched: dict[int | None, dict[int, list[str]]] = {}
        for glyph, mask in masks.items():
            touched.setdefault(self.atom_of.get(glyph), {}).setdefault(mask, []).append(glyph)
        for atom, parts in touched.items():
            if atom is None:
                continue
            outside = [glyph for glyph in self.atoms[atom] if glyph not in masks]
            if outside:
                parts[0] = outside
            if len(parts) > 1 and atom in self.whole:
                return None
        counts = [
            sum(1 for parts in touched.values() for mask in parts if mask >> slot & 1)
            for slot in range(len(sets))
        ]
        if any(ZWNJ in candidate and counts[slot] > 1 for slot, candidate in enumerate(sets[:-1])):
            return None
        return touched, counts

    def _new_atom(self, glyphs: Iterable[str]) -> int:
        atom = self.next_atom
        self.next_atom += 1
        self.atoms[atom] = frozenset(glyphs)
        for glyph in self.atoms[atom]:
            self.atom_of[glyph] = atom
        self.holders[atom] = []
        return atom

    def apply(
        self, cut: _Cut, sets: tuple[frozenset[str], ...], position: int, slots_of: Any
    ) -> tuple[list[list[int]], set[int]]:
        """Make the cut, give the new rule at `position` its slots as atom lists, and return them with the positions of the rules already held whose slots (`slots_of(position)`, this side's atom lists) the cut changed."""
        touched, _counts = cut
        recut: set[int] = set()
        slots: list[list[int]] = [[] for _ in sets]
        for atom, parts in touched.items():
            if atom is not None and len(parts) == 1:
                (mask,) = parts
                pieces = {mask: atom}
            else:
                pieces = {mask: self._new_atom(glyphs) for mask, glyphs in parts.items()}
                if atom is not None:
                    holders = self.holders.pop(atom)
                    del self.atoms[atom]
                    for new_atom in pieces.values():
                        self.holders[new_atom] = list(holders)
                    for held, slot in holders:
                        atoms = slots_of(held)[slot]
                        atoms.remove(atom)
                        atoms.extend(pieces.values())
                        recut.add(held)
            for mask, new_atom in pieces.items():
                for slot in range(len(sets)):
                    if mask >> slot & 1:
                        slots[slot].append(new_atom)
                        self.holders[new_atom].append((position, slot))
        for slot, candidate in enumerate(sets[:-1]):
            if ZWNJ in candidate:
                self.whole.update(slots[slot])
        return slots, recut


class _RefiningGroup:
    """A group of one family's rules, each held whole with its slots as lists of the group's atoms (`_Partition`), written as the product of those atoms (`written`). The module docstring says when a rule joins one."""

    __slots__ = ("family", "sides", "input_sets", "held", "rule_bytes")

    def __init__(self, family: frozenset[str]) -> None:
        self.family = family
        self.sides = (_Partition(), _Partition())
        self.input_sets: dict[str, frozenset[str]] = {}
        self.held: list[list[Any]] = []  # [rule, (backtrack slots, lookahead slots), pieces]
        self.rule_bytes = 0

    def cost(self, rule: LogicalRule) -> tuple[int, int, tuple[_Cut, _Cut]] | None:
        """The pieces and bytes taking the rule would add, the rule's own and those of the rules its sets cut, with the cut on each side; None when no cut can take it (`_Partition.cut`) or its input set overlaps an input class of the group without being it."""
        if any(self.input_sets.get(glyph, rule.input) != rule.input for glyph in rule.input):
            return None
        backtrack_cut = self.sides[0].cut(rule.backtrack)
        lookahead_cut = self.sides[1].cut(rule.lookahead)
        if backtrack_cut is None or lookahead_cut is None:
            return None
        cuts = (backtrack_cut, lookahead_cut)
        pieces = prod(cuts[0][1]) * prod(cuts[1][1])
        added_pieces, added_bytes = pieces, pieces * _rule_bytes(rule)
        grown: dict[int, dict[tuple[int, int], int]] = {}
        for index, (side, (touched, _counts)) in enumerate(zip(self.sides, cuts)):
            for atom, parts in touched.items():
                if atom is not None and len(parts) > 1:
                    for held, slot in side.holders[atom]:
                        slots = grown.setdefault(held, {})
                        slots[(index, slot)] = slots.get((index, slot), 0) + len(parts) - 1
        for held, slots in grown.items():
            other, sides, old = self.held[held]
            new = old
            for (index, slot), extra in slots.items():
                count = len(sides[index][slot])
                new = new // count * (count + extra)
            added_pieces += new - old
            added_bytes += (new - old) * _rule_bytes(other)
        return added_pieces, added_bytes, cuts

    def take(self, rule: LogicalRule, cost: tuple[int, int, tuple[_Cut, _Cut]]) -> None:
        position = len(self.held)
        entry: list[Any] = [rule, ([], []), 0]
        self.held.append(entry)
        recut: set[int] = set()
        for index, (side, cut, sets) in enumerate(zip(self.sides, cost[2], (rule.backtrack, rule.lookahead))):
            slots, changed = side.apply(
                cut, sets, position, lambda held, index=index: self.held[held][1][index]
            )
            entry[1][index].extend(slots)
            recut |= changed
        for held in recut | {position}:
            other, sides, old = self.held[held]
            new = prod(len(atoms) for slots in sides for atoms in slots)
            self.held[held][2] = new
            self.rule_bytes += (new - old) * _rule_bytes(other)
        self.input_sets.update({glyph: rule.input for glyph in rule.input})

    def written(self, order: dict[str, int]) -> _Group:
        """The group as `_format2_subtable` writes it: each held rule replaced in place by its pieces, the product of its slots' atoms in glyph order, backtrack outermost."""
        group = _Group()
        for rule, (backtrack, lookahead), _pieces in self.held:
            atoms = [
                [
                    sorted(
                        (side.atoms[atom] for atom in slot),
                        key=lambda atom: min(order[glyph] for glyph in atom),
                    )
                    for slot in slots
                ]
                for side, slots in zip(self.sides, (backtrack, lookahead))
            ]
            for pieces_backtrack in product(*atoms[0]):
                for pieces_lookahead in product(*atoms[1]):
                    group.add(LogicalRule(pieces_backtrack, rule.input, pieces_lookahead, rule.records))
        return group


def _place(groups: list[_RefiningGroup | Any], rule: LogicalRule, start: int) -> int | None:
    """Put the rule into the earliest group of its family at or after `start` that takes it (the module docstring), and return that group's index, or None when none does."""
    alone = _RefiningGroup(_rule_family(rule)).cost(rule)
    if alone is None:
        return None
    for index in range(start, len(groups)):
        candidate = groups[index]
        if not isinstance(candidate, _RefiningGroup) or candidate.family != _rule_family(rule):
            continue
        cost = candidate.cost(rule)
        if (
            cost is not None
            and cost[0] <= alone[0] + REFINE_SLACK
            and candidate.rule_bytes + cost[1] <= GROUP_RULE_BYTES_CAP
        ):
            candidate.take(rule, cost)
            return index
    return None


def _new_group(rule: LogicalRule) -> _RefiningGroup | None:
    """A group holding the rule alone, or None when the rule's own sets need a cut that a slot holding `ZWNJ` short of the farthest on its side forbids, so the rule keeps its format-3 subtable."""
    group = _RefiningGroup(_rule_family(rule))
    cost = group.cost(rule)
    if cost is None:
        return None
    group.take(rule, cost)
    return group


def _group_rules(entries: list[tuple[LogicalRule, Any]], order: dict[str, int]) -> list[_Group | Any]:
    """Group (rule, original) pairs, the original being what stands for the rule when it is kept whole (its format-3 subtable from `pack_lookup`, the rule itself from `_rules_lookup`), preserving per-glyph rule order. Each rule joins the earliest group of its family at or after its stream's last group that takes it (`_place`), or a new group (`_new_group`) or its original subtable goes immediately after that position, at the beginning for a stream's first rule. Singleton-input streams run largest first, with ties in first-seen order and each stream in original rule order. A run containing any multi-glyph input keeps its original order and appends new groups and kept subtables, because input sets that intersect can compete. Returns the groups as written (`_RefiningGroup.written`), in place, beside the kept subtables."""
    groups: list[_RefiningGroup | Any] = []
    if all(len(rule.input) == 1 for rule, _original in entries):
        streams: dict[frozenset[str], list[tuple[LogicalRule, Any]]] = {}
        for entry in entries:
            streams.setdefault(entry[0].input, []).append(entry)
        for stream in sorted(streams.values(), key=len, reverse=True):
            last_index = -1
            for rule, original in stream:
                placed = _place(groups, rule, max(last_index, 0))
                if placed is not None:
                    last_index = placed
                    continue
                last_index += 1
                groups.insert(last_index, _new_group(rule) or original)
        return [group.written(order) if isinstance(group, _RefiningGroup) else group for group in groups]
    last_group_of_glyph: dict[str, int] = {}
    for rule, original in entries:
        start = max((last_group_of_glyph.get(glyph, 0) for glyph in rule.input), default=0)
        placed = _place(groups, rule, start)
        if placed is None:
            placed = len(groups)
            groups.append(_new_group(rule) or original)
        for glyph in rule.input:
            last_group_of_glyph[glyph] = placed
    return [group.written(order) if isinstance(group, _RefiningGroup) else group for group in groups]


def _class_numbering(owner: dict[str, frozenset[str]], order: dict[str, int]) -> dict[frozenset[str], int]:
    distinct = sorted({candidate for candidate in owner.values()}, key=lambda s: min(order[g] for g in s))
    return {candidate: index + 1 for index, candidate in enumerate(distinct)}


def _ot() -> Any:
    from fontTools.ttLib.tables import otTables

    return otTables


@cache
def _array_class_def() -> Any:
    """Return the ClassDef that serializes as format 1, an array of one class per glyph from its first classed glyph to its last, where fontTools' own ClassDef writes whichever format is smaller, which for a context ClassDef of the settlement lookup is nearly always format 2, the sorted ranges. The classes are the same either way, so only the encoding differs. An empty ClassDef keeps fontTools' encoding, since it has no first glyph."""
    ot = _ot()

    class ArrayClassDef(ot.ClassDef):
        def preWrite(self, font: Any) -> Any:
            raw = super().preWrite(font)
            classes = {font.getGlyphID(glyph): index for glyph, index in (self.classDefs or {}).items()}
            if not classes:
                return raw
            first, last = min(classes), max(classes)
            self.Format = 1
            return {
                "StartGlyph": font.getGlyphName(first),
                "ClassValueArray": [classes.get(glyph, 0) for glyph in range(first, last + 1)],
            }

    return ArrayClassDef


def _array_context_classes(subtable: Any) -> None:
    """Replace a format-2 subtable's backtrack and lookahead ClassDefs (`CONTEXT_CLASS_DEFS`) with array ClassDefs of the same classes (`_array_class_def`). The module docstring says why those two and not the input ClassDef."""
    for attribute in CONTEXT_CLASS_DEFS:
        current = getattr(subtable, attribute, None)
        if current is None:
            continue
        array = _array_class_def()()
        array.classDefs = dict(current.classDefs or {})
        setattr(subtable, attribute, array)


def _lookup_records(records: tuple[tuple[int, int], ...]) -> list[Any]:
    ot = _ot()
    out = []
    for sequence_index, lookup_index in records:
        record = ot.SubstLookupRecord()
        record.SequenceIndex = sequence_index
        record.LookupListIndex = lookup_index
        out.append(record)
    return out


def _extension(subtable: Any) -> Any:
    """The chained-context subtable wrapped in an ExtensionSubst."""
    extension = _ot().ExtensionSubst()
    extension.Format = 1
    extension.ExtensionLookupType = 6
    extension.ExtSubTable = subtable
    return extension


def _format3_subtable(rule: LogicalRule, order: dict[str, int]) -> Any:
    """The rule as a format-3 subtable that holds it alone, each slot a Coverage in glyph order."""
    ot = _ot()

    def coverages(sets: Iterable[frozenset[str]]) -> list[Any]:
        out = []
        for candidate in sets:
            coverage = ot.Coverage()
            coverage.glyphs = sorted(candidate, key=order.__getitem__)
            out.append(coverage)
        return out

    subtable = ot.ChainContextSubst()
    subtable.Format = 3
    subtable.BacktrackCoverage = coverages(rule.backtrack)
    subtable.BacktrackGlyphCount = len(subtable.BacktrackCoverage)
    subtable.InputCoverage = coverages((rule.input,))
    subtable.InputGlyphCount = 1
    subtable.LookAheadCoverage = coverages(rule.lookahead)
    subtable.LookAheadGlyphCount = len(subtable.LookAheadCoverage)
    subtable.SubstLookupRecord = _lookup_records(rule.records)
    subtable.SubstCount = len(subtable.SubstLookupRecord)
    return subtable


def _format2_subtable(group: _Group, order: dict[str, int]) -> Any:
    ot = _ot()

    backtrack_classes = _class_numbering(group.backtrack_sets, order)
    lookahead_classes = _class_numbering(group.lookahead_sets, order)
    input_classes = _class_numbering(group.input_sets, order)

    subtable = ot.ChainContextSubst()
    subtable.Format = 2
    coverage = ot.Coverage()
    coverage.glyphs = sorted(
        {glyph for input_set in group.input_sets.values() for glyph in input_set}, key=order.__getitem__
    )
    subtable.Coverage = coverage
    for attribute, classes in (
        ("BacktrackClassDef", backtrack_classes),
        ("InputClassDef", input_classes),
        ("LookAheadClassDef", lookahead_classes),
    ):
        class_def = ot.ClassDef()
        class_def.classDefs = {glyph: index for candidate, index in classes.items() for glyph in candidate}
        setattr(subtable, attribute, class_def)

    rule_sets: dict[int, list[Any]] = {}
    for rule in group.rules:
        packed = ot.ChainSubClassRule()
        packed.Backtrack = [backtrack_classes[candidate] for candidate in rule.backtrack]
        packed.BacktrackGlyphCount = len(packed.Backtrack)
        packed.Input = []
        packed.InputGlyphCount = 1
        packed.LookAhead = [lookahead_classes[candidate] for candidate in rule.lookahead]
        packed.LookAheadGlyphCount = len(packed.LookAhead)
        packed.SubstLookupRecord = _lookup_records(rule.records)
        packed.SubstCount = len(packed.SubstLookupRecord)
        rule_sets.setdefault(input_classes[rule.input], []).append(packed)

    class_sets: list[Any] = []
    for input_class in range(max(rule_sets) + 1):
        rules = rule_sets.get(input_class)
        if not rules:
            class_sets.append(None)
            continue
        class_set = ot.ChainSubClassSet()
        class_set.ChainSubClassRule = rules
        class_set.ChainSubClassRuleCount = len(rules)
        class_sets.append(class_set)
    subtable.ChainSubClassSet = class_sets
    subtable.ChainSubClassSetCount = len(class_sets)
    return subtable


def pack_lookup(lookup: Any, glyph_order: list[str]) -> tuple[int, int, int, int]:
    """Repack one qualifying lookup in place as one lookup, leaving native format-2 subtables as barriers. `pack_font` runs it only when not asked for the dispatch, and every build asks for it. Returns (rule count, rule count once refined rules count their pieces, format-2 subtable count including native ones, count of rules kept whole in format 3)."""
    order = {glyph: index for index, glyph in enumerate(glyph_order)}
    inner = _inner_subtables(lookup)
    originals = list(lookup.SubTable)
    runs: list[list[tuple[LogicalRule, Any]]] = [[]]
    barriers: list[Any] = []
    rule_count = 0
    packed_rule_count = 0
    for subtable, original in zip(inner, originals):
        if subtable.Format == 3:
            runs[-1].append((_format3_rule(subtable), original))
            rule_count += 1
            continue
        barriers.append(original)
        runs.append([])
        native = sum(
            len(class_set.ChainSubClassRule)
            for class_set in subtable.ChainSubClassSet or []
            if class_set is not None
        )
        rule_count += native
        packed_rule_count += native
    groups: list[_Group | Any] = []
    kept_count = 0
    for index, run in enumerate(runs):
        for group in _group_rules(run, order):
            if isinstance(group, _Group):
                packed_rule_count += len(group.rules)
            else:
                kept_count += 1
                packed_rule_count += 1
            groups.append(group)
        if index < len(barriers):
            groups.append(barriers[index])
    packed_subtables = []
    for group in groups:
        if not isinstance(group, _Group):
            _array_context_classes(group.ExtSubTable if lookup.LookupType == 7 else group)
            packed_subtables.append(group)
            continue
        subtable = _format2_subtable(group, order)
        _array_context_classes(subtable)
        packed_subtables.append(_extension(subtable) if lookup.LookupType == 7 else subtable)
    lookup.SubTable = packed_subtables
    lookup.SubTableCount = len(packed_subtables)
    return rule_count, packed_rule_count, len(groups) - kept_count, kept_count


# One bucket of an input glyph: the followers that allow its rule list, or None for the rules with no lookahead, and the rules in the glyph's order.
_Bucket = tuple[frozenset[str] | None, list[LogicalRule]]


def _buckets(rules: list[LogicalRule]) -> list[_Bucket]:
    """One input glyph's ordered rules as its buckets (the module docstring): the followers that allow the same ordered list of its rules share a bucket. The bucket whose followers hold `ZWNJ` is first, the others follow in the order of the rules they hold, and the rules with no lookahead are a last bucket of their own, with None for its followers, when the glyph has any."""
    allowed: dict[str, list[int]] = {}
    for rule in rules:
        if rule.lookahead:
            for follower in rule.lookahead[0]:
                allowed.setdefault(follower, [])
    bare: list[int] = []
    for position, rule in enumerate(rules):
        if rule.lookahead:
            for follower in rule.lookahead[0]:
                allowed[follower].append(position)
        else:
            bare.append(position)
            for positions in allowed.values():
                positions.append(position)
    followers: dict[tuple[int, ...], set[str]] = {}
    for follower, positions in allowed.items():
        followers.setdefault(tuple(positions), set()).add(follower)
    buckets: list[_Bucket] = [
        (frozenset(members), [rules[position] for position in positions])
        for positions, members in sorted(followers.items(), key=lambda item: (ZWNJ not in item[1], item[0]))
    ]
    if bare:
        buckets.append((None, [rules[position] for position in bare]))
    return buckets


def _rules_lookup(
    rules: list[LogicalRule], order: dict[str, int], like: Any, arrays: bool
) -> tuple[Any, int, int]:
    """A lookup of `like`'s type and flag that holds the rules, grouped and refined as `pack_lookup` packs a run (`_group_rules`), with its context ClassDefs as arrays when `arrays`. Returns it with its rule count once refined rules count their pieces and its count of rules kept whole in format 3."""
    lookup = _ot().Lookup()
    lookup.LookupType = like.LookupType
    lookup.LookupFlag = like.LookupFlag
    if hasattr(like, "MarkFilteringSet"):
        lookup.MarkFilteringSet = like.MarkFilteringSet
    subtables = []
    piece_count = kept_count = 0
    for group in _group_rules([(rule, rule) for rule in rules], order):
        if isinstance(group, _Group):
            subtable = _format2_subtable(group, order)
            if arrays:
                _array_context_classes(subtable)
            piece_count += len(group.rules)
        else:
            subtable = _format3_subtable(group, order)
            kept_count += 1
            piece_count += 1
        subtables.append(_extension(subtable) if like.LookupType == 7 else subtable)
    lookup.SubTable = subtables
    lookup.SubTableCount = len(subtables)
    return lookup, piece_count, kept_count


def dispatch_lookup(lookups: list[Any], index: int, glyph_order: list[str]) -> dict:
    """Replace the qualifying lookup at `index` of `lookups`, a LookupList's own list, by an outer lookup that dispatches each input glyph on the glyph after it, and append the nested lookups it names (the module docstring). Returns the lookup's index, its rule count with a rule counted once for each input glyph it covers, that count once a rule counts once a bucket that holds it, the outer lookup's rule count and that count once refined rules count their pieces, the nested lookups' indices, their rule count in pieces, the format-2 subtable count of the outer and nested lookups together, and their count of rules kept whole in format 3. The outer lookup is a new object, and the LookupList's count is the caller's to set."""
    order = {glyph: position for position, glyph in enumerate(glyph_order)}
    lookup = lookups[index]
    sequences = per_glyph_sequences(lookup)
    glyphs = sorted(sequences, key=order.__getitem__)
    buckets = {
        glyph: _buckets(
            [
                rule if len(rule.input) == 1 else replace(rule, input=frozenset((glyph,)))
                for rule in sequences[glyph]
            ]
        )
        for glyph in glyphs
    }
    first_nested = len(lookups)
    outer_rules = [
        LogicalRule(
            (), frozenset((glyph,)), () if followers is None else (followers,), ((0, first_nested + depth),)
        )
        for glyph in glyphs
        for depth, (followers, _rules) in enumerate(buckets[glyph])
    ]
    piece_count = kept_count = subtable_count = 0
    nested = []
    for depth in range(max((len(glyph_buckets) for glyph_buckets in buckets.values()), default=0)):
        rules = [rule for glyph in glyphs if depth < len(buckets[glyph]) for rule in buckets[glyph][depth][1]]
        nested_lookup, pieces, kept = _rules_lookup(rules, order, lookup, arrays=False)
        nested.append(nested_lookup)
        piece_count += pieces
        kept_count += kept
        subtable_count += len(nested_lookup.SubTable)
    outer, outer_pieces, outer_kept = _rules_lookup(outer_rules, order, lookup, arrays=True)
    lookups[index] = outer
    lookups.extend(nested)
    kept_count += outer_kept
    return {
        "lookup_index": index,
        "rules": sum(len(rules) for rules in sequences.values()),
        "bucketed_rules": sum(
            len(rules) for glyph_buckets in buckets.values() for _followers, rules in glyph_buckets
        ),
        "outer_rules": len(outer_rules),
        "outer_packed_rules": outer_pieces,
        "nested_lookups": list(range(first_nested, first_nested + len(nested))),
        "nested_packed_rules": piece_count,
        "format2_subtables": subtable_count + len(outer.SubTable) - kept_count,
        "kept_format3": kept_count,
    }


def _is_chained_context(lookup: Any) -> bool:
    if lookup.LookupType == 7:
        return all(subtable.ExtensionLookupType == 6 for subtable in lookup.SubTable)
    return lookup.LookupType == 6


def per_glyph_buckets(
    lookups: list[Any], index: int
) -> dict[str, list[tuple[frozenset[str] | None, int, list[LogicalRule]]]]:
    """Decompile the dispatched lookup at `index`: for each input glyph, its outer rules in order, each as its follower set (None for the rule with no lookahead), the index of the nested lookup it names, and the ordered rules that lookup holds for the glyph (`per_glyph_sequences`). Consecutive outer rules of a glyph that name one nested lookup are the pieces of one refined rule and come back as one, with the union of their followers. Raises `PackError` when the lookup is not chained-context or an outer rule is not a dispatch: it has a backtrack, more than one lookahead slot, or anything but one record at sequence index 0 naming another chained-context lookup of the list."""
    if not _is_chained_context(lookups[index]):
        raise PackError(f"lookup {index} is no chained-context lookup")
    nested_sequences: dict[int, dict[str, list[LogicalRule]]] = {}
    out: dict[str, list[tuple[frozenset[str] | None, int, list[LogicalRule]]]] = {}
    for glyph, rules in per_glyph_sequences(lookups[index]).items():
        buckets: list[tuple[frozenset[str] | None, int, list[LogicalRule]]] = []
        for rule in rules:
            if rule.backtrack or len(rule.lookahead) > 1 or len(rule.records) != 1 or rule.records[0][0] != 0:
                raise PackError(f"{glyph}: an outer rule is not a dispatch on the glyph after the input")
            nested = rule.records[0][1]
            followers = rule.lookahead[0] if rule.lookahead else None
            if buckets and buckets[-1][1] == nested and followers is not None and buckets[-1][0] is not None:
                buckets[-1] = (buckets[-1][0] | followers, nested, buckets[-1][2])
                continue
            if nested == index or not 0 <= nested < len(lookups) or not _is_chained_context(lookups[nested]):
                raise PackError(f"{glyph}: an outer rule names lookup {nested}, which is no nested lookup")
            if nested not in nested_sequences:
                nested_sequences[nested] = per_glyph_sequences(lookups[nested])
            buckets.append((followers, nested, nested_sequences[nested].get(glyph, [])))
        out[glyph] = buckets
    return out


def pack_font(font: Any, min_subtables: int = MIN_SUBTABLES, dispatch: bool = False) -> dict:
    """Pack every qualifying chained-context lookup in the font's GSUB in place, or with `dispatch` write each as an outer lookup and its nested lookups (`dispatch_lookup`). `compile_font` passes `dispatch`; no build packs without it. Returns, per packed lookup, its index, its rule count, its rule count once refined rules count their pieces, its format-2 subtable count, and its count of rules kept whole in format 3, and per dispatched lookup what `dispatch_lookup` returns."""
    packed: list[dict] = []
    dispatched: list[dict] = []
    if "GSUB" in font:
        lookup_list = font["GSUB"].table.LookupList
        lookups = lookup_list.Lookup
        glyph_order = font.getGlyphOrder()
        for index, lookup in list(enumerate(lookups)):
            if lookup.LookupType not in (6, 7):
                continue
            if lookup.LookupType == 7 and any(
                subtable.ExtensionLookupType != 6 for subtable in lookup.SubTable
            ):
                continue
            if not _qualifies(lookup, min_subtables, needs_format3=not dispatch):
                continue
            if dispatch:
                dispatched.append(dispatch_lookup(lookups, index, glyph_order))
                lookup_list.LookupCount = len(lookups)
                continue
            rule_count, packed_rule_count, group_count, kept_count = pack_lookup(lookup, glyph_order)
            packed.append(
                {
                    "lookup_index": index,
                    "rules": rule_count,
                    "packed_rules": packed_rule_count,
                    "format2_subtables": group_count,
                    "kept_format3": kept_count,
                }
            )
    return {"packed_lookups": packed, "dispatched_lookups": dispatched}
