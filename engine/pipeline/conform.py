"""The conformance sweep's shared vocabulary.

The conformance sweep shapes every text up to a maximum length with HarfBuzz and compares the result with the kernel's settlement of the same text. It runs in the binaries: the build binary writes the facts every unit reads (`ams-build sweep-facts`, `engine/build-rs/src/sweep_facts.rs`), and the sweep binary's driver cuts the units, runs each as one `ams-sweep sweep-font` process (`engine/sweep-rs/src/sweep.rs` holds the per-text loop and its checks), merges their results and writes the summary (`ams-sweep sweep-run`, `engine/sweep-rs/src/sweep_run.rs`); `run_build_gates.run_font_conformance` and `engine/tools/deep_sweep.py` ask it for their runs through `engine/tools/sweep_run_exec.py`. The comparison allows no exception, so any divergence is a compiler defect. This module holds what the Python side of every sweep shares: the configurations the font is accepted under and the length each is swept to (`SETTLEMENT_CONFIGS`, `OVERLAY_CONFIGS`, `COSMETIC_CONFIGS`, `SWEEP_MAX_LENGTH`, `OVERLAY_MAX_LENGTH`, `COSMETIC_MAX_LENGTH`), which `engine/tools/calibrate_budgets.py` reads from this file with `ast`, so they stay module-scope tuples here; the letters a configuration's texts must hold for the deep sweep to shape them, and the plan-time check that lets it skip the others (`renamed_runes`, `trigger_letters`, `unconfined_feature_records`); and the error the build's witness stage raises (`WitnessError`).

The isolated-overlay configuration (ss10, `OVERLAY_CONFIGS`) has no settlement to compare against. Read-back checks on every build that the ss10 input substitution covers every letter cmap glyph and that no copy appears in any formation sequence, marker line, ZWNJ lock class, or settlement input. So under ss10 every letter renders as its copy at its `hmtx` advance plus its kern, and nothing forms or attaches. The conformance sweep checks this at `OVERLAY_MAX_LENGTH`: single letters show that each letter maps to its copy, and pairs show that no pair forms or joins, and that each moves by exactly its kern.

A cosmetic configuration (ss06 and ss06+ss07, `COSMETIC_CONFIGS`) settles as its settlement configuration does and redraws each unjoined cell of a stance with a `cosmetic:` record after every settlement lookup. The sweep walks it whole to `COSMETIC_MAX_LENGTH`, settling under its settlement features (`model.settlement_features`) and expecting those names with the cosmetic copies substituted (`model.cosmetic_renames`, which the facts carry). Read-back checks that each cosmetic lookup is registered under its set alone, runs after every other lookup, and substitutes only anchorless cell glyphs by same-advance anchorless copies, and spec_load keeps every cosmetic set out of the conditions and unlocks, so the short sweep covers every text.

**Kerning.** At a break the kern lookup adds the stage's value to the first glyph's advance, across a ZWNJ as at any other break, and a space or the namer dot between two letters leaves the two unkerned. The namer dot is itself a kern glyph when the registry lists it (`model.ScriptRegistry.kern_glyphs`), and then a letter and the dot beside it are a break like any other, checked against the same assignment; the sweep's texts hold no other kern glyph. HarfBuzz's cursive attachment sets an attached glyph's offset and advance from its entry anchor without changing their difference, so at every slot that does not exit into a join, `x_advance − x_offset` is the glyph's `hmtx` advance plus that kern (`sweep.rs`'s `check_break_advances`). A shaped break between two letters whose sides are no facing pair in the stage's assignment is a divergence of its own (`kern-side`): the stage missed a break HarfBuzz reaches, even when each glyph has its sides from other breaks. A text split at a ZWNJ equals its segments shaped alone once the kern across the split is added to the slot before it (`check_split_buffer`). These checks read the assignment the font was compiled from, `kern-classes.json` beside it, which the facts carry; read-back has already checked that the font's kern lookup gives exactly that assignment.

The conformance sweep does not check rule coverage; other stages do. Read-back (engine/build-rs/src/readback.rs) checks that the compiled font holds every emitted rule at its planned position. The crate's fold fails the table build on any rule that no replayed row first-matches (`fold::assert_outcome_partition`). The witness stage (the crate's `witness-rules` subcommand, `engine/kernel-rs/src/witness.rs`, run by `run_build.run_rule_witnesses` over the certificates the crate writes beside the rules) settles a string that fires each rule. The crate's `replay-strings` subcommand (`engine/kernel-rs/src/replay.rs`, `run_build.run_replay_strings`) checks enumeration completeness: whether each live raw window a string reaches is one the fixpoint enumerated with its slot restrictions satisfied, or one it left at `#NA` or never reached, which the font handles with a wildcard or default rule. It replays the settled-window walk and the first-matching rule over the persisted rules at `run_build.REPLAY_MAX_LENGTH` on every build, over every text after a code or structure change and, after a rune edit, over the texts naming an edited rune or a rune whose records read one (`run_build.replay_families`).

What only the conformance sweep checks is what needs the real binary: HarfBuzz's application semantics (lookup interaction across features, backtrack reading settled glyphs across subtable breaks, default-ignorable skipping, class matching, Extension indirection) and whether the 6-slot window abstraction is sufficient. Certificates cannot test the second, because they are built from that abstraction. `make conform-deep` (engine/tools/deep_sweep.py) runs the same sweep, split-buffer check included, at maximum length 5 or more on demand, less the texts a configuration other than `default` settles and shapes as `default` does. It becomes due when the behavior classes the build crate's emission enumerates (`behavior_classes` in `engine/build-rs/src/emit_gsub.rs`), the font-compilation code, the sweep's own code or the uharfbuzz version changes, so a rune edit that adds no new rule shape does not make it due. Read-back's boundary-glyphs stage checks the ZWNJ glyph's zero advance and empty outline once per build, so the conformance sweep does not check them per shaped slot.

The crate does all settlement. Nothing here re-derives a settled cell.
"""

from __future__ import annotations

from collections.abc import Iterable

# `features_for_config` and `spec_alphabet` are re-exported: the sweeps' callers read them as `conform.features_for_config` and `conform.spec_alphabet`.
from engine.pipeline.labels import features_for_config, spec_alphabet
from engine.pipeline.model import ResolvedSpec, raw_rename_map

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


class WitnessError(Exception):
    """A settlement rule whose certificate does not fire it: the certificate text, settled through the crate, fires some other rule or none at the input it names. That means the worklist's slot restrictions or the fold's rule order is wrong."""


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
