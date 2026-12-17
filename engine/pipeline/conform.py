"""The conformance sweep's shared vocabulary.

The conformance sweep shapes every text up to a maximum length with HarfBuzz and compares the result with the kernel's settlement of the same text. Its per-text loop and its checks are the sweep binary's (`engine/sweep-rs/src/sweep.rs`), one `ams-sweep` process a unit, which `run_build_gates.run_font_conformance` and `engine/tools/deep_sweep.py` run through `engine/tools/sweep_runner.py`. The comparison allows no exception, so any divergence is a compiler defect. This module holds what the Python side of every sweep shares: the configurations the font is accepted under and the length each is swept to (`SETTLEMENT_CONFIGS`, `OVERLAY_CONFIGS`, `COSMETIC_CONFIGS`, `SWEEP_MAX_LENGTH`, `OVERLAY_MAX_LENGTH`, `COSMETIC_MAX_LENGTH`), a unit's texts (`sweep_texts`) and the letters a configuration's texts must hold for the deep sweep to shape them (`renamed_runes`, `trigger_letters`, `unconfined_feature_records`), the kern assignment every shaped break is checked against (`KernSides`, `load_kern_sides`), the anchors and splitters the binary's facts file carries (`anchors_in_font_units`, `splitting_boundary_chars`), and the result a unit returns and the merges of units and configurations into the summary (`ConformanceConfigResult`, `merge_unit_results`, `merge_conformance_results`, `ConformReport`).

The isolated-overlay configuration (ss10, `OVERLAY_CONFIGS`) has no settlement to compare against. Read-back checks on every build that the ss10 input substitution covers every letter cmap glyph and that no copy appears in any formation sequence, marker line, ZWNJ lock class, or settlement input. So under ss10 every letter renders as its copy at its `hmtx` advance plus its kern, and nothing forms or attaches. The conformance sweep checks this at `OVERLAY_MAX_LENGTH`: single letters show that each letter maps to its copy, and pairs show that no pair forms or joins, and that each moves by exactly its kern.

A cosmetic configuration (ss06 and ss06+ss07, `COSMETIC_CONFIGS`) settles as its settlement configuration does and redraws each unjoined cell of a stance with a `cosmetic:` record after every settlement lookup. The sweep walks it whole to `COSMETIC_MAX_LENGTH`, settling under its settlement features (`model.settlement_features`) and expecting those names with the cosmetic copies substituted (`model.cosmetic_renames`). Read-back checks that each cosmetic lookup is registered under its set alone, runs after every other lookup, and substitutes only anchorless cell glyphs by same-advance anchorless copies, and spec_load keeps every cosmetic set out of the conditions and unlocks, so the short sweep covers every text.

**Kerning.** At a break the kern lookup adds the stage's value to the first glyph's advance, across a ZWNJ as at any other break, and a space or the namer dot between two letters leaves the two unkerned. The namer dot is itself a kern glyph when the registry lists it (`model.ScriptRegistry.kern_glyphs`), and then a letter and the dot beside it are a break like any other, checked against the same assignment; the sweep's texts hold no other kern glyph. HarfBuzz's cursive attachment sets an attached glyph's offset and advance from its entry anchor without changing their difference, so at every slot that does not exit into a join, `x_advance − x_offset` is the glyph's `hmtx` advance plus that kern (`sweep.rs`'s `check_break_advances`). A shaped break between two letters whose sides are no facing pair in the stage's assignment is a divergence of its own (`kern-side`): the stage missed a break HarfBuzz reaches, even when each glyph has its sides from other breaks. A text split at a ZWNJ equals its segments shaped alone once the kern across the split is added to the slot before it (`check_split_buffer`). These checks read the assignment the font was compiled from, `kern-classes.json` beside it (`load_kern_sides`, which the facts file carries); read-back has already checked that the font's kern lookup gives exactly that assignment.

The conformance sweep does not check rule coverage; other stages do. Read-back (engine/build-rs/src/readback.rs) checks that the compiled font holds every emitted rule at its planned position. The crate's fold fails the table build on any rule that no replayed row first-matches (`fold::assert_outcome_partition`). The witness stage (the crate's `witness-rules` subcommand, `engine/kernel-rs/src/witness.rs`, run by `run_build.run_rule_witnesses` over the certificates the crate writes beside the rules) settles a string that fires each rule. The crate's `replay-strings` subcommand (`engine/kernel-rs/src/replay.rs`, `run_build.run_replay_strings`) checks enumeration completeness: whether each live raw window a string reaches is one the fixpoint enumerated with its slot restrictions satisfied, or one it left at `#NA` or never reached, which the font handles with a wildcard or default rule. It replays the settled-window walk and the first-matching rule over the persisted rules at `run_build.REPLAY_MAX_LENGTH` on every build, over every text after a code or structure change and, after a rune edit, over the texts naming an edited rune or a rune whose records read one (`run_build.replay_families`).

What only the conformance sweep checks is what needs the real binary: HarfBuzz's application semantics (lookup interaction across features, backtrack reading settled glyphs across subtable breaks, default-ignorable skipping, class matching, Extension indirection) and whether the 6-slot window abstraction is sufficient. Certificates cannot test the second, because they are built from that abstraction. `make conform-deep` (engine/tools/deep_sweep.py) runs the same sweep, split-buffer check included, at maximum length 5 or more on demand, less the texts a configuration other than `default` settles and shapes as `default` does. It becomes due when the behavior classes the build crate's emission enumerates (`behavior_classes` in `engine/build-rs/src/emit_gsub.rs`), the font-compilation code, or the uharfbuzz version changes, so a rune edit that adds no new rule shape does not make it due. Read-back's boundary-glyphs stage checks the ZWNJ glyph's zero advance and empty outline once per build, so the conformance sweep does not check them per shaped slot.

The crate does all settlement. Nothing here re-derives a settled cell.
"""

from __future__ import annotations

import itertools
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable, Iterator, Mapping, Sequence

from engine.pipeline import geometry, output_sink

# `BOUNDARY_GLYPH_NAMES` and `spec_alphabet` are re-exported: the sweeps' callers read them as `conform.BOUNDARY_GLYPH_NAMES` and `conform.spec_alphabet`.
from engine.pipeline.labels import BOUNDARY_GLYPH_NAMES, features_for_config, spec_alphabet
from engine.pipeline.model import GlyphRecord, ResolvedSpec, raw_rename_map

ZWNJ = "\u200c"
# The configurations letters settle under. Each has its own settlement table, join table, window enumeration, and rule-witness run. One crate `build-tables` process enumerates them all, `default` first and the others as deltas over it or from scratch beside it.
SETTLEMENT_CONFIGS = ("default", "ss03", "ss04", "ss05", "ss03+ss05", "ss07")
# The isolated-overlay taste configurations (`model.isolated_overlay_active`). Nothing settles under them, so they have no table. The conformance sweep covers them at `OVERLAY_MAX_LENGTH`, relying on read-back's isolation check. `engine/test_conform.py` checks that this tuple matches the registry's `overlay: isolated` features.
OVERLAY_CONFIGS = ("ss10",)
# The configurations that hold a cosmetic set (`model.cosmetic_features`), each of which settles as its settlement configuration does (`model.settlement_features`): ss06 as `default`, ss06+ss07 as ss07. A cosmetic set only redraws unjoined shapes after settlement, so these have no table and no review units. The conformance sweep shapes each to `COSMETIC_MAX_LENGTH` against its settlement configuration's stream with the cosmetic copies substituted (`model.cosmetic_renames`), and read-back checks the cosmetic lookups themselves (`check_cosmetic` in engine/build-rs/src/readback.rs). `engine/test_conform.py` checks that this tuple is exactly the acceptance configurations that hold a cosmetic set.
COSMETIC_CONFIGS = ("ss06", "ss06+ss07")
# Every configuration the font is accepted under: what the conformance sweep shapes and the Manual pins replay against.
ACCEPTANCE_CONFIGS = SETTLEMENT_CONFIGS + OVERLAY_CONFIGS + COSMETIC_CONFIGS
SWEEP_MAX_LENGTH = 4
# The overlay sweep's length, whatever the conformance sweep's maximum length. Single letters show that each cmap glyph maps to its copy, and pairs show that no pair forms, joins, or moves. Together with read-back's isolation check, that covers every text.
OVERLAY_MAX_LENGTH = 2
# The cosmetic sweep's length, whatever the conformance sweep's maximum length. Every state of a redrawn stance appears by length 3 (unjoined, entered, exiting, both, and after a ZWNJ or the namer dot), and kerning reads only neighbors, so a font whose cosmetic lookup substitutes only unjoined cells after settlement (read-back) and a spec whose conditions name no cosmetic set (spec_load) shape every longer text as its settlement configuration does with the same substitutions.
COSMETIC_MAX_LENGTH = 3
# How many divergences a configuration's result and the merged report keep in full. Every divergence is counted by kind, but a red sweep at a deep maximum length can diverge on millions of texts, and the summaries print only this many.
EXEMPLAR_LIMIT = 20


@dataclass
class Divergence:
    text: str
    config: str
    position: int
    expected: str
    got: str
    kind: str


@dataclass
class DivergenceExemplar:
    """A divergence kept in full, with its text's length and its text's rank among the texts of that length in `itertools.product` order over the alphabet, so exemplars from separate sweeps can be put back in sweep order."""

    divergence: Divergence
    length: int
    rank: int


@dataclass
class ConformReport:
    font: str
    sequences: int = 0
    shaping_runs: int = 0
    divergences_by_kind: dict[str, int] = field(default_factory=dict)
    exemplars: list[DivergenceExemplar] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def divergence_count(self) -> int:
        return sum(self.divergences_by_kind.values())

    @property
    def passed(self) -> bool:
        return self.divergence_count == 0

    def write(self, path: Path) -> None:
        summary: dict[str, object] = {
            "font": self.font,
            "sequences": self.sequences,
            "shaping_runs": self.shaping_runs,
            "divergences": self.divergence_count,
            "divergences_by_kind": dict(self.divergences_by_kind),
            "pass": self.passed,
            "notes": self.notes,
        }
        path.parent.mkdir(parents=True, exist_ok=True)
        output_sink.write_output(path, json.dumps(summary, indent=2) + "\n", keep_if_equal=True)


def splitting_boundary_chars(spec: ResolvedSpec) -> frozenset[str]:
    """The characters of every boundary token with `splits_runs` set in the registry: space and ZWNJ. The namer dot does not split runs."""
    return frozenset(
        chr(token.codepoint) for token in spec.registry.boundary_tokens.values() if token.splits_runs
    )


KERN_CLASSES_JSON = "kern-classes.json"
# The format `kern.write_classes` writes (`kern.KERN_CLASSES_FORMAT`). conform.py does not import the kern stage; engine/test_conform.py checks that the two agree.
KERN_CLASSES_FORMAT = "ams-kern-classes/2"
KERN_PIXEL = geometry.PIXEL


@dataclass(frozen=True)
class KernSides:
    """The kern lookup's assignment as the build compiled it (`kern-classes.json`): each glyph's leading side and following side by name, and the value of every facing pair in font units, 0 included, keyed by the two side names."""

    leading: Mapping[str, str]
    following: Mapping[str, str]
    values: Mapping[tuple[str, str], int]

    def value(self, left: str, right: str) -> int | None:
        """The kern the font adds to `left`'s advance before `right`, in font units, or None when the two glyphs' sides are not a facing pair: either glyph has no side on its face, or each has one from other breaks and the stage never met the two across one. Only a break missing from the stage's list gives None."""
        lead = self.leading.get(left)
        follow = self.following.get(right)
        if lead is None or follow is None:
            return None
        return self.values.get((lead, follow))


def load_kern_sides(path: Path) -> KernSides:
    """Read `kern-classes.json` (`kern.classes_document`) into a `KernSides`. Raises `ValueError` for a document in another format and `OSError` for a file that does not read."""
    document = json.loads(Path(path).read_text())
    if not isinstance(document, dict) or document.get("format") != KERN_CLASSES_FORMAT:
        raise ValueError(f"{path}: not a {KERN_CLASSES_FORMAT} document")
    return KernSides(
        leading=dict(document["leading"]),
        following=dict(document["following"]),
        values={(lead, follow): by * KERN_PIXEL for lead, follow, by in document["values"]},
    )


def anchors_in_font_units(glyphs_by_name: Mapping[str, GlyphRecord]) -> Callable[[str], dict | None]:
    """Return the lookup from a glyph name to its entry and exit anchors in font units, or None for a glyph the inventory does not hold. The lookup converts each glyph once and hands every caller the same dict, so a caller must not change it."""
    pixel = geometry.PIXEL
    offset = geometry.INK_X_OFFSET
    converted: dict[str, dict | None] = {}

    def convert(anchor):
        if anchor is None:
            return None
        return ((anchor[0] + offset) * pixel, anchor[1] * pixel)

    def lookup(glyph_name: str) -> dict | None:
        try:
            return converted[glyph_name]
        except KeyError:
            record = glyphs_by_name.get(glyph_name)
            anchors = (
                None if record is None else {"entry": convert(record.entry), "exit": convert(record.exit)}
            )
            converted[glyph_name] = anchors
            return anchors

    return lookup


class WitnessError(Exception):
    """A settlement rule whose certificate does not fire it: the certificate text, settled through the crate, fires some other rule or none at the input it names. That means the worklist's slot restrictions or the fold's rule order is wrong."""


@dataclass
class ConformanceConfigResult:
    config: str
    sequences: int = 0
    shaping_runs: int = 0
    divergences_by_kind: dict[str, int] = field(default_factory=dict)
    exemplars: list[DivergenceExemplar] = field(default_factory=list)
    first_seen: dict[str, tuple[int, int, int]] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    modes: list[str] = field(default_factory=list)


def sweep_texts(
    alphabet: Sequence[str], length: int, last: str | None = None, triggers: frozenset[str] = frozenset()
) -> Iterator[str]:
    """Yield the conformance sweep's texts of `length` characters over `alphabet` in `itertools.product` order, or, with `last`, only the ones that end in `last`, in the same order. With `triggers`, only the ones that contain one of its characters are yielded, in the same order."""
    if last is None:
        texts = ("".join(combo) for combo in itertools.product(alphabet, repeat=length))
    else:
        texts = ("".join(combo) + last for combo in itertools.product(alphabet, repeat=length - 1))
    if not triggers or last in triggers:
        return texts
    return (text for text in texts if not triggers.isdisjoint(text))


def renamed_runes(spec: ResolvedSpec, config: str) -> frozenset[str]:
    """Return the runes `config`'s marker renaming renames (`raw_rename_map`): each rune with a marker copy for one of its features. A text without one of them reaches the font's settlement lookup with the glyphs `default` gives it, since the stylistic sets' lookups rename only these runes. The set is empty for `default` and for an overlay configuration."""
    return frozenset(name for name in raw_rename_map(spec, features_for_config(config)) if name in spec.runes)


def trigger_letters(spec: ResolvedSpec, runes: Iterable[str]) -> frozenset[str]:
    """Return the characters a text must contain to name one of `runes`: a rune's code point, and each character of a ligature rune's sequence, since a text forms the ligature only where it spells that sequence."""
    letters: set[str] = set()
    for name in runes:
        rune = spec.runes[name]
        members = rune.sequence or (name,)
        letters.update(
            chr(codepoint) for member in members if (codepoint := spec.runes[member].codepoint) is not None
        )
    return frozenset(letters)


def unconfined_feature_records(spec: ResolvedSpec, config: str) -> tuple[str, ...]:
    """Return the policy records gated on one of `config`'s features (`when: feature:`) that restrict no slot of their window to the runes their feature renames (`raw_rename_map`), each named by its provenance. A record restricts a slot when it belongs to such a rune, which the text then names, or when its `left:` condition names families and each of them is such a rune, or, for a refuse, extend or contract record, when its `right:` condition does. The left slot holds the left neighbor's settled rune and the right slot the raw letter after the position, and in a text without such a rune neither slot can hold one. A prefer or resolve record's `right:` does not count, because the simulated prospect settles a deeper letter with its right slot `UNKNOWN`, which leaves the condition undecided, and those two kinds treat an undecided condition as firing, while the other three need a definite match. A class or a `then:` hop does not count either: a class's members come from the registry or a rune's group, and a hop past a boundary reads `#NA`, which the engine resolves permissively.

    Unlock rows need no check, since a rune with an unlock row for a feature is renamed under it. So when this returns nothing, no record or unlock row that reads one of `config`'s features fires on a window of a text that names none of `renamed_runes`, and that text settles as it does under `default`.
    """
    features = features_for_config(config)
    unconfined: list[str] = []
    for name, rune in spec.runes.items():
        for kind in ("refuse", "prefer", "extend", "contract", "resolve"):
            for index, record in enumerate(getattr(rune.policy, kind)):
                feature = record.when.feature
                if feature is None or feature not in features:
                    continue
                renamed = frozenset(raw_rename_map(spec, frozenset({feature})))
                conditions = (
                    (record.when.left,)
                    if kind in ("prefer", "resolve")
                    else (record.when.left, record.when.right)
                )
                if name in renamed or any(
                    condition is not None and condition.family and renamed.issuperset(condition.family)
                    for condition in conditions
                ):
                    continue
                unconfined.append(
                    str(record.provenance) if record.provenance else f"{name}:policy.{kind}[{index}]"
                )
    return tuple(unconfined)


def merge_unit_results(config: str, results: Iterable[ConformanceConfigResult]) -> ConformanceConfigResult:
    """Merge the results of `config`'s units, each the texts of one last symbol or a slice of a targeted run's texts, which split its texts between them, into the result one run over all of those texts returns. Sequences and shaping runs are summed. Divergence counts are summed by kind, in the order of each kind's earliest `first_seen`, which is the order a single run meets them. The exemplars are ordered by their text's length, then its product-order rank, then the order the checks found them, which is the order a single run records them, and the first `EXEMPLAR_LIMIT` are kept: each unit keeps its own first `EXEMPLAR_LIMIT`, so no divergence among the first `EXEMPLAR_LIMIT` overall is missing. Notes are concatenated in the caller's order and the comparison modes merged, so the result does not depend on which unit finished first when the caller passes them in a fixed order."""
    merged = ConformanceConfigResult(config=config)
    counts: dict[str, int] = {}
    first_seen: dict[str, tuple[int, int, int]] = {}
    exemplars: list[DivergenceExemplar] = []
    modes: set[str] = set()
    for result in results:
        assert result.config == config, (result.config, config)
        merged.sequences += result.sequences
        merged.shaping_runs += result.shaping_runs
        for kind, count in result.divergences_by_kind.items():
            counts[kind] = counts.get(kind, 0) + count
        for kind, seen in result.first_seen.items():
            first_seen[kind] = min(first_seen.get(kind, seen), seen)
        exemplars.extend(result.exemplars)
        merged.notes.extend(result.notes)
        modes.update(result.modes)
    order = sorted(counts, key=first_seen.__getitem__)
    merged.divergences_by_kind = {kind: counts[kind] for kind in order}
    merged.first_seen = {kind: first_seen[kind] for kind in order}
    exemplars.sort(key=lambda exemplar: (exemplar.length, exemplar.rank))
    merged.exemplars = exemplars[:EXEMPLAR_LIMIT]
    merged.modes = sorted(modes)
    return merged


def merge_conformance_results(font_path: Path, results: Iterable[ConformanceConfigResult]) -> ConformReport:
    """Merge per-configuration results into one ConformReport. `sequences` comes from the first result, which sweeps every text: the per-edit sweep sweeps the same texts in every settlement configuration, and the deep sweep, which sweeps some configurations only over the texts that contain their trigger letters (`sweep_texts`), passes `default`'s result first, in `ACCEPTANCE_CONFIGS` order. The overlay's shorter sweep and the texts a configuration skips show only in the shaping runs. Shaping runs are summed, divergence counts are summed by kind in the order each kind first appears, and exemplars and notes are concatenated in the caller's configuration order, the exemplars up to `EXEMPLAR_LIMIT`. Each result keeps its own first `EXEMPLAR_LIMIT` divergences, so the merged exemplars are the first `EXEMPLAR_LIMIT` of every configuration's divergences in that order. The comparison modes are merged and appended in sorted order, so the report does not depend on which configuration finished first."""
    report = ConformReport(font=str(font_path))
    results = list(results)
    report.sequences = results[0].sequences if results else 0
    modes: set[str] = set()
    for result in results:
        report.shaping_runs += result.shaping_runs
        for kind, count in result.divergences_by_kind.items():
            report.divergences_by_kind[kind] = report.divergences_by_kind.get(kind, 0) + count
        report.exemplars.extend(result.exemplars[: EXEMPLAR_LIMIT - len(report.exemplars)])
        report.notes.extend(result.notes)
        modes.update(result.modes)
    report.notes.extend(sorted(modes))
    return report
