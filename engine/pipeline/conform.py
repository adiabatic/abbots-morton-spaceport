"""The conformance sweep's shared vocabulary.

The conformance sweep shapes every text up to a maximum length with HarfBuzz and compares the result with the kernel's settlement of the same text. It runs in the binaries: the build binary writes the facts every unit reads (`ams-build sweep-facts`, `engine/build-rs/src/sweep_facts.rs`), and the sweep binary's driver cuts the units, runs each as one `ams-sweep sweep-font` process (`engine/sweep-rs/src/sweep.rs` holds the per-text loop and its checks), merges their results and writes the summary (`ams-sweep sweep-run`, `engine/sweep-rs/src/sweep_run.rs`); `run_build_gates.run_font_conformance` and `engine/tools/deep_sweep.py` ask it for their runs through `engine/tools/sweep_run_exec.py`. The comparison allows no exception, so any divergence is a compiler defect. This module holds what the Python side of every sweep shares: the configurations the font is accepted under and the length each is swept to (`SETTLEMENT_CONFIGS`, `OVERLAY_CONFIGS`, `COSMETIC_CONFIGS`, `SWEEP_MAX_LENGTH`, `OVERLAY_MAX_LENGTH`, `COSMETIC_MAX_LENGTH`), which `engine/tools/calibrate_budgets.py` reads from this file with `ast`, so they stay module-scope tuples here; the combinations of stylistic sets with no settlement table of their own, the switch that puts them in the sweeps, and the texts each needs (`combined_configs`, `COMBINED_CONFIGS_SWEPT`, `combined_triggers`); the letters a configuration's texts must hold for the deep sweep to shape them, and the plan-time check that lets it skip the others (`renamed_runes`, `trigger_letters`, `unconfined_feature_records`); and the error the build's witness stage raises (`WitnessError`).

The isolated-overlay configuration (ss10, `OVERLAY_CONFIGS`) has no settlement to compare against. Read-back checks on every build that the ss10 input substitution covers every letter cmap glyph and that no copy appears in any formation sequence, marker line, ZWNJ lock class, or settlement input. So under ss10 every letter renders as its copy at its `hmtx` advance plus its kern, and nothing forms or attaches. The conformance sweep checks this at `OVERLAY_MAX_LENGTH`: single letters show that each letter maps to its copy, and pairs show that no pair forms or joins, and that each moves by exactly its kern.

A cosmetic configuration (ss06 and ss06+ss07, `COSMETIC_CONFIGS`) settles as its settlement configuration does and redraws each unjoined cell of a stance with a `cosmetic:` record after every settlement lookup. The sweep walks it whole to `COSMETIC_MAX_LENGTH`, settling under its settlement features (`model.settlement_features`) and expecting those names with the cosmetic copies substituted (`model.cosmetic_renames`, which the facts carry). Read-back checks that each cosmetic lookup is registered under its set alone, runs after every other lookup, and substitutes only anchorless cell glyphs by same-advance anchorless copies, and spec_load keeps every cosmetic set out of the conditions and unlocks, so the short sweep covers every text.

**Combinations.** A reader can turn on any subset of the settlement sets, and `SETTLEMENT_CONFIGS` holds only some of the subsets. `combined_configs` gives the rest, derived from the registry. The sweeps cover them when `COMBINED_CONFIGS_SWEPT` is true, which is also when a build makes the table `every-set` for them and ships it (`every_set.ASKED`): each combination is one unit over the texts that hold a letter from each of its sets' groups, a set's group being the letters its marker lookup renames (`combined_groups`), up to `COMBINED_MAX_LENGTH` however deep the sweep goes. A text that lacks every letter of one of the sets shapes and settles as it does with that set off, so a smaller subset's units compare it. ss03 and ss05 both rename ·Tea, so a combination that holds both asks for one ·Tea and not two. A combination settles through the kernel under its own features over the spec the runes give, as every settlement configuration does, so its expected names owe nothing to how the font's tables were made. With the combinations, the sweeps also take each cosmetic set beside every settlement set (`cosmetic_combined_configs`), whole at `COSMETIC_MAX_LENGTH`.

**Kerning.** At a break the kern lookup adds the stage's value to the first glyph's advance, across a ZWNJ as at any other break, and a space or the namer dot between two letters leaves the two unkerned. The namer dot is itself a kern glyph when the registry lists it (`model.ScriptRegistry.kern_glyphs`), and then a letter and the dot beside it are a break like any other, checked against the same assignment; the sweep's texts hold no other kern glyph. HarfBuzz's cursive attachment sets an attached glyph's offset and advance from its entry anchor without changing their difference, so at every slot that does not exit into a join, `x_advance − x_offset` is the glyph's `hmtx` advance plus that kern (`sweep.rs`'s `check_break_advances`). A shaped break between two letters whose sides are no facing pair in the stage's assignment is a divergence of its own (`kern-side`): the stage missed a break HarfBuzz reaches, even when each glyph has its sides from other breaks. A text split at a ZWNJ equals its segments shaped alone once the kern across the split is added to the slot before it (`check_split_buffer`). These checks read the assignment the font was compiled from, `kern-classes.json` beside it, which the facts carry; read-back has already checked that the font's kern lookup gives exactly that assignment.

The conformance sweep does not check rule coverage; other stages do. Read-back (engine/build-rs/src/readback.rs) checks that the compiled font holds every emitted rule at its planned position. The crate's fold fails the table build on any rule that no replayed row first-matches (`fold::assert_outcome_partition`). The witness stage (the crate's `witness-rules` subcommand, `engine/kernel-rs/src/witness.rs`, run by the build over the certificates the crate writes beside the rules) settles a string that fires each rule. The crate's `replay-strings` subcommand (`engine/kernel-rs/src/replay.rs`) checks enumeration completeness: whether each live raw window a string reaches is one the fixpoint enumerated with its slot restrictions satisfied, or one it left at `#NA` or never reached, which the font handles with a wildcard or default rule. It replays the settled-window walk and the first-matching rule over the persisted rules at `run_build_exec.REPLAY_MAX_LENGTH` on every build, over every text after a code or structure change and, after a rune edit, over the texts naming an edited rune or a rune whose records read one (`engine/build-rs/src/table_gates/narrow.rs`).

What only the conformance sweep checks is what needs the real binary: HarfBuzz's application semantics (lookup interaction across features, backtrack reading settled glyphs across subtable breaks, default-ignorable skipping, class matching, Extension indirection) and whether the 6-slot window abstraction is sufficient. Certificates cannot test the second, because they are built from that abstraction. `make conform-deep` (engine/tools/deep_sweep.py) runs the same sweep, split-buffer check included, at maximum length 5 or more on demand, less the texts a configuration other than `default` settles and shapes as `default` does. It becomes due when the behavior classes the build crate's emission enumerates (`behavior_classes` in `engine/build-rs/src/emit_gsub.rs`), the font-compilation code, the sweep's own code or the uharfbuzz version changes, so a rune edit that adds no new rule shape does not make it due. Read-back's boundary-glyphs stage checks the ZWNJ glyph's zero advance and empty outline once per build, so the conformance sweep does not check them per shaped slot.

The crate does all settlement. Nothing here re-derives a settled cell.
"""

from __future__ import annotations

from collections.abc import Iterable
from itertools import combinations

# `features_for_config` and `spec_alphabet` are re-exported: the sweeps' callers read them as `conform.features_for_config` and `conform.spec_alphabet`.
from engine.pipeline.labels import features_for_config, spec_alphabet
from engine.pipeline.model import ResolvedSpec, cosmetic_features, raw_rename_map

# The configurations letters settle under. Each has its own settlement table, join table, window enumeration, and rule-witness run. One crate `build-tables` process enumerates them all, `default` first and the others as deltas over it or from scratch beside it.
SETTLEMENT_CONFIGS = ("default", "ss03", "ss04", "ss05", "ss03+ss05", "ss07")
# The isolated-overlay taste configurations (`model.isolated_overlay_active`). Nothing settles under them, so they have no table. The conformance sweep covers them at `OVERLAY_MAX_LENGTH`, relying on read-back's isolation check. `engine/test_conform.py` checks that this tuple matches the registry's `overlay: isolated` features.
OVERLAY_CONFIGS = ("ss10",)
# The configurations that hold a cosmetic set (`model.cosmetic_features`), each of which settles as its settlement configuration does (`model.settlement_features`): ss06 as `default`, ss06+ss07 as ss07. A cosmetic set only redraws unjoined shapes after settlement, so these have no table and no review units. The conformance sweep shapes each to `COSMETIC_MAX_LENGTH` against its settlement configuration's stream with the cosmetic copies substituted (`model.cosmetic_renames`), and read-back checks the cosmetic lookups themselves (`check_cosmetic` in engine/build-rs/src/readback.rs). `engine/test_conform.py` checks that this tuple is exactly the acceptance configurations that hold a cosmetic set.
COSMETIC_CONFIGS = ("ss06", "ss06+ss07")
# Every configuration the font is accepted under: what the conformance sweep shapes and the Manual pins replay against.
ACCEPTANCE_CONFIGS = SETTLEMENT_CONFIGS + OVERLAY_CONFIGS + COSMETIC_CONFIGS
# Whether the font's rules come from the table for every combination of stylistic sets, which a build then makes, checks and ships (`every_set.ASKED` is this value), and whether the sweeps cover the combinations (`swept_configs`). The two go together: a font whose settlement lookup is folded from the `SETTLEMENT_CONFIGS` tables alone shapes some texts wrongly under a combination, which the sweeps would report, and a font with the table is only checked under them by the sweeps that cover them. Setting it to True is the only edit that turns both on: the build's requests, the sweeps' units, their counts, their arguments and the runs' reports all follow from it, and the edit makes a build, gate:conform and the deep sweep due, since their keys hash this file. The switch must be a source line in a file the tables' stamp hashes (`fingerprint.table_code_paths`), never an environment variable or a line in a file only the gates read: were it to move without the stamp, a `--kern-only` pass (`engine/pipeline/run_build.py`) could take the tables of a build that made `every-set` as current and publish a font of the six tables over it.
COMBINED_CONFIGS_SWEPT = False
SWEEP_MAX_LENGTH = 4
# The overlay sweep's length, whatever the conformance sweep's maximum length. Single letters show that each cmap glyph maps to its copy, and pairs show that no pair forms, joins, or moves. Together with read-back's isolation check, that covers every text.
OVERLAY_MAX_LENGTH = 2
# The cosmetic sweep's length, whatever the conformance sweep's maximum length. Every state of a redrawn stance appears by length 3 (unjoined, entered, exiting, both, and after a ZWNJ or the namer dot), and kerning reads only neighbors, so a font whose cosmetic lookup substitutes only unjoined cells after settlement (read-back) and a spec whose conditions name no cosmetic set (spec_load) shape every longer text as its settlement configuration does with the same substitutions.
COSMETIC_MAX_LENGTH = 3

# The combinations' length in a sweep that goes deeper; a shorter sweep takes them to its own maximum length. One unit walks a combination whole, and at length 6 its texts would be tens of times as many.
COMBINED_MAX_LENGTH = 5


class WitnessError(Exception):
    """A settlement rule whose certificate does not fire it: the certificate text, settled through the crate, fires some other rule or none at the input it names. That means the worklist's slot restrictions or the fold's rule order is wrong."""


def settlement_sets(spec: ResolvedSpec) -> tuple[str, ...]:
    """Return the stylistic sets the registry gives no `overlay:`, sorted: the ones that change what letters settle to. The font gives each of them its marker copies (`model.relevant_marker_features`), and `engine/test_conform.py` checks that the live registry's are exactly the sets with copies."""
    return tuple(sorted(name for name, info in spec.registry.features.items() if info.overlay is None))


def _covered_sets(spec: ResolvedSpec) -> tuple[str, ...]:
    """Return the registry's settlement sets that some configuration of `SETTLEMENT_CONFIGS` turns on."""
    built = frozenset[str]().union(*map(features_for_config, SETTLEMENT_CONFIGS))
    return tuple(name for name in settlement_sets(spec) if name in built)


def combined_configs(spec: ResolvedSpec) -> tuple[str, ...]:
    """Return the combinations: every subset of the registry's settlement sets that `SETTLEMENT_CONFIGS` does not hold, smallest first and then in name order, each named by its sets sorted and joined by `+`. ss03 and ss05 are separate members of a subset though both rename ·Tea, as the font gives ·Tea a copy for each and one for both.

    A set no configuration of `SETTLEMENT_CONFIGS` turns on is in none of them: it needs a settlement table of its own first, which the review reads. `engine/test_conform.py` fails while the registry holds such a set, and once the set is in `SETTLEMENT_CONFIGS` its combinations are here with no list to extend.
    """
    built = {features_for_config(config) for config in SETTLEMENT_CONFIGS}
    sets = _covered_sets(spec)
    return tuple(
        "+".join(subset)
        for size in range(1, len(sets) + 1)
        for subset in combinations(sets, size)
        if frozenset(subset) not in built
    )


def cosmetic_combined_configs(spec: ResolvedSpec) -> tuple[str, ...]:
    """Return each cosmetic set beside every settlement set `combined_configs` combines, named as it names them. A cosmetic set redraws unjoined letters after settlement whatever the letters settled under, so one configuration with every settlement set on shows it over the combinations' settlement."""
    names = ("+".join(sorted({*_covered_sets(spec), name})) for name in sorted(cosmetic_features(spec)))
    return tuple(name for name in names if name not in COSMETIC_CONFIGS)


def swept_configs(spec: ResolvedSpec) -> tuple[str, ...]:
    """Return every configuration the sweeps cover, in the order their requests and summaries list them: `ACCEPTANCE_CONFIGS`, and with `COMBINED_CONFIGS_SWEPT` on, `cosmetic_combined_configs` and then `combined_configs`."""
    if not COMBINED_CONFIGS_SWEPT:
        return ACCEPTANCE_CONFIGS
    return ACCEPTANCE_CONFIGS + cosmetic_combined_configs(spec) + combined_configs(spec)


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
    """Return the policy records gated on one of `config`'s features (`when: feature:`) that are not confined to the runes their feature renames (`raw_rename_map`), each named by its provenance. A record is confined when it belongs to such a rune, which the text then names, or when it is a refuse, extend, contract or resolve record whose `right:` condition names families and each of them is such a rune. The right slot holds the raw letter after the position, so in a text without such a rune it cannot hold one.

    A prefer record's `right:` does not count, because the simulated prospect settles a deeper letter with its right slot `UNKNOWN`, which leaves the condition undecided, and a prefer treats an undecided condition as firing. A refuse, extend or contract record needs a definite match, and the right slot is always known when a resolve record is consulted. A `left:` condition confines no record of any kind: a set-gated record of a letter the set does not rename has to name the renamed letter on its right. A class or a `then:` hop does not count either: a class's members come from the registry or a rune's group, and a hop past a boundary reads `#NA`, which the engine resolves permissively.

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
                right = record.when.right
                confined_right = (
                    kind != "prefer"
                    and right is not None
                    and bool(right.family)
                    and renamed.issuperset(right.family)
                )
                if name in renamed or confined_right:
                    continue
                unconfined.append(
                    str(record.provenance) if record.provenance else f"{name}:policy.{kind}[{index}]"
                )
    return tuple(unconfined)


def combined_groups(spec: ResolvedSpec, config: str) -> tuple[frozenset[str], ...]:
    """Return the groups of runes a text must name a rune of each of for the combination `config` to need it: for each of its sets, the runes that set renames (`renamed_runes`), a group two sets share given once. A text that names no rune of a set's group reaches the settlement lookup with the glyphs it has with that set off, and settles as it does with that set off, because every record gated on the set belongs to a rune of the group or has one on its right. So a smaller subset's units compare that text. The first half rests on read-back as well: it holds the font to one renaming lookup for each set, registered under that set alone and making exactly the planned substitutions (the marker stages in engine/build-rs/src/readback.rs), so turning a set on changes no glyph outside its group. A set for which that is not so, one with a record that fails `unconfined_feature_records`, or that renames nothing, gives no group, and the texts without its letters stay in this combination's sweep."""
    groups: dict[frozenset[str], None] = {}
    for feature in sorted(features_for_config(config)):
        runes = renamed_runes(spec, feature)
        if runes and not unconfined_feature_records(spec, feature):
            groups[runes] = None
    return tuple(groups)


def combined_triggers(spec: ResolvedSpec) -> dict[str, tuple[frozenset[str], ...]]:
    """Return the trigger groups of each combination the sweeps cover: the characters of each of its groups of runes (`combined_groups`, `trigger_letters`), one of each of which a text must hold. A combination with no group is left out, and its unit shapes every text. Empty while `COMBINED_CONFIGS_SWEPT` is off."""
    if not COMBINED_CONFIGS_SWEPT:
        return {}
    groups = {
        config: tuple(trigger_letters(spec, runes) for runes in combined_groups(spec, config))
        for config in combined_configs(spec)
    }
    return {config: letters for config, letters in groups.items() if letters}
