"""Read the settlement lookup's rules out of a compiled GSUB through fontTools, for the tests that hold a compiled font's dispatch to its plan (engine/test_mini_fonts.py) and the read-back fixture writer (engine/fixtures/make_readback_fixtures.py), which reaches into the structure to break it. The build compiles and dispatches the settlement lookup in the build binary (engine/build-blood/pack_gsub.blood, whose head gives the dispatch) and reads it back there (engine/build-blood/readback_settle.blood); nothing here runs in a build.

`per_glyph_sequences` gives a chained-context lookup's rules for each input glyph in the order a shaper tries them, and `per_glyph_buckets` a dispatched lookup's outer rules for each input glyph, each with the rules of the nested lookup it names. `ot` is fontTools' `otTables`, for a caller that builds a subtable of its own, and `write_sequences` puts a multiple substitution in a font, which the feature compiler takes no rule for.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any


class PackError(Exception):
    """A chained-context lookup holds a rule the reader has no shape for."""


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
    """Return the glyphs a packed rule's class number stands for. Raise `PackError` when the ClassDef assigns no glyph to that class, since no glyph could ever match the rule."""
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


def ot() -> Any:
    """fontTools' `otTables`."""
    from fontTools.ttLib.tables import otTables

    return otTables


def write_sequences(path: Path, sequences: Mapping[str, Sequence[str]]) -> None:
    """Rewrite the font at `path` so that its one single-substitution lookup which gives each glyph of `sequences` the first glyph of its sequence, and holds no other glyph, gives it the whole sequence, as a multiple substitution (GSUB type 2). The feature compiler takes no rule that makes one glyph several, so a font that needs one is compiled with the single substitution and rewritten here."""
    from fontTools.ttLib import TTFont

    first = {glyph: sequence[0] for glyph, sequence in sequences.items()}
    with TTFont(path, recalcTimestamp=False) as font:
        found = [
            lookup
            for lookup in font["GSUB"].table.LookupList.Lookup
            if lookup.LookupType == 1 and [subtable.mapping for subtable in lookup.SubTable] == [first]
        ]
        if len(found) != 1:
            raise PackError(f"{path.name} holds {len(found)} lookups of exactly these single substitutions")
        subtable = ot().MultipleSubst()
        subtable.mapping = {glyph: list(sequence) for glyph, sequence in sequences.items()}
        found[0].LookupType = 2
        found[0].SubTable = [subtable]
        font.save(path)
