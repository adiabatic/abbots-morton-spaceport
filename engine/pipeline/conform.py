"""The conformance sweeps' vocabulary on the Python side: the configurations a sweep covers, the letters each needs in a text, and the lengths.

The conformance sweep shapes every text up to a maximum length with HarfBuzz and compares the result with the kernel's settlement of the same text. It runs in `ams`: the font builder writes the facts every unit reads (`ams sweep-facts`, `engine/build-blood/sweep_facts.blood`), and the sweep driver cuts the units, runs each as one `ams sweep sweep-font` process (`engine/sweep-blood/sweep.blood` holds the per-text loop and its checks), merges their results and writes the summary (`ams sweep sweep-run`, `engine/sweep-blood/sweep_run.blood`); `ams conform` (`engine/build-blood/conform_gate.blood`) makes gate:conform's run in its own process, and `engine/tools/deep_sweep.py` asks the driver for its runs through `engine/tools/sweep_run_exec.py`. The comparison allows no exception, so any divergence is a compiler defect. This module holds what the deep sweep and the deep replay plan by and the review server's kern stage names its configurations by. gate:conform takes none of it, since the program states the same configurations and lengths for its own (`engine/build-blood/conform_gate.blood`, which engine/test_sweep_boundary.py holds to these): the configurations the font is accepted under and the lengths of the ones a deeper sweep takes no deeper (`SETTLEMENT_CONFIGS`, `OVERLAY_CONFIGS`, `COSMETIC_CONFIGS`, `OVERLAY_MAX_LENGTH`, `COSMETIC_MAX_LENGTH`); the combinations of stylistic sets `SETTLEMENT_CONFIGS` does not name and the texts each needs (`combined_configs`, `combined_triggers`); and the letters a configuration's texts must hold for the deep sweep to shape them, and the plan-time check that lets it skip the others (`renamed_runes`, `trigger_letters`, `unconfined_feature_records`).

The isolated-overlay configuration (ss10, `OVERLAY_CONFIGS`) has no settlement to compare against. Read-back checks on every build that the ss10 input substitution covers every letter cmap glyph and that no copy appears in any formation sequence, marker line, ZWNJ lock class, or settlement input. So under ss10 every letter renders as its copy at its `hmtx` advance plus its kern, and nothing forms or attaches. The conformance sweep checks this at `OVERLAY_MAX_LENGTH`: single letters show that each letter maps to its copy, and pairs show that no pair forms or joins, and that each moves by exactly its kern.

A cosmetic configuration (ss06 and ss06+ss07, `COSMETIC_CONFIGS`) settles as its settlement configuration does and redraws each unjoined cell of a stance with a `cosmetic:` record after every settlement lookup. The sweep walks it whole to `COSMETIC_MAX_LENGTH`, settling under its settlement features (`model.settlement_features`) and expecting those names with the cosmetic copies substituted (the facts' `cosmetic`). Read-back checks that each cosmetic lookup is registered under its set alone, runs after every other lookup, and substitutes only anchorless cell glyphs by same-advance anchorless copies, and spec_load keeps every cosmetic set out of the conditions and unlocks, so the short sweep covers every text.

**Combinations.** A reader can turn on any subset of the settlement sets, and `SETTLEMENT_CONFIGS` holds only some of the subsets. `combined_configs` gives the rest, derived from the registry. The font's settlement rules come from the one table, `every-set`, which covers every subset, and the sweeps cover the rest too: each combination is one unit over the texts that hold a letter from each of its sets' groups, a set's group being the letters its marker lookup renames (`combined_groups`), up to `COMBINED_MAX_LENGTH` however deep the sweep goes. A text that lacks every letter of one of the sets shapes and settles as it does with that set off, so a smaller subset's units compare it. ss03 and ss05 both rename ·Tea, so a combination that holds both asks for one ·Tea and not two. A combination settles through the kernel under its own features over the spec the runes give, as every settlement configuration does, so its expected names owe nothing to how the font's tables were made. With the combinations, the sweeps also take each cosmetic set beside every settlement set (`cosmetic_combined_configs`), whole at `COSMETIC_MAX_LENGTH`.

**Kerning.** At a break the kern lookup adds the stage's value to the first glyph's advance, across a ZWNJ as at any other break, and a space or the namer dot between two letters leaves the two unkerned. A letter is kerned before a space, by the one value the build gives them all (`set_word_space` in `engine/build-blood/kern_stage.blood`), and so is a space before another. The namer dot is itself a kern glyph when the registry lists it (`model.ScriptRegistry.kern_glyphs`), and then a letter and the dot beside it are a break like any other, checked against the same assignment; the sweep's texts hold no other kern glyph. HarfBuzz's cursive attachment sets an attached glyph's offset and advance from its entry anchor without changing their difference, so at every slot that does not exit into a join, `x_advance − x_offset` is the glyph's `hmtx` advance plus that kern (`check_break_advances` in `engine/sweep-blood/sweep.blood`). A shaped break between two letters whose sides are no facing pair in the stage's assignment is a divergence of its own (`kern-side`): the stage missed a break HarfBuzz reaches, even when each glyph has its sides from other breaks. A text split at a ZWNJ equals its segments shaped alone once the kern across the split is added to the slot before it (`check_split_buffer`). These checks read the assignment the font was compiled from, `kern-classes.json` beside it, which the facts carry; read-back has already checked that the font's kern lookup gives exactly that assignment.

The conformance sweep does not check rule coverage; other stages do. Read-back (`engine/build-blood/readback.blood`) checks that the compiled font holds every emitted rule at its planned position. The kernel's fold fails the table build on any rule that no replayed row first-matches (`check_reached` in `engine/kernel-blood/first_rows.blood`). The witness stage (the kernel's `witness-rules` subcommand, `engine/kernel-blood/witness.blood`, run by the build over the certificates the kernel writes beside the rules) settles a string that fires each rule. The kernel's `replay-strings` subcommand (`engine/kernel-blood/replay.blood`) checks enumeration completeness: whether each live raw window a string reaches is one the enumeration took with its slot restrictions satisfied, or one it left at `#NA` or never reached, which the font handles with a wildcard or default rule. It replays the settled-window walk and the first-matching rule over the persisted rules on every build, to the length `REPLAY_MAX_LENGTH` in `engine/build-blood/build_inputs.blood` gives, over every text after an edit to the program or a structure change and, after a rune edit, over the texts naming an edited rune or a rune whose records read one (`engine/build-blood/gates_narrow.blood`).

What only the conformance sweep checks is what needs the real binary: HarfBuzz's application semantics (lookup interaction across features, backtrack reading settled glyphs across subtable breaks, default-ignorable skipping, class matching, Extension indirection) and whether the 6-slot window abstraction is sufficient. Certificates cannot test the second, because they are built from that abstraction. `make conform-deep` (engine/tools/deep_sweep.py) runs the same sweep, split-buffer check included, at maximum length 5 or more on demand, less the texts a configuration other than `default` settles and shapes as `default` does. It becomes due when the behavior classes the emission enumerates (`behavior_classes` in `engine/build-blood/emit_gsub.blood`), the code that makes or sweeps the font or the HarfBuzz the program links changes, so a rune edit that adds no new rule shape does not make it due. Read-back's boundary-glyphs stage checks the ZWNJ glyph's zero advance and empty outline once per build, so the conformance sweep does not check them per shaped slot.

The kernel does all settlement. Nothing here re-derives a settled cell.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable
from itertools import combinations

# `features_for_config` and `spec_alphabet` are re-exported: the sweeps' callers read them as `conform.features_for_config` and `conform.spec_alphabet`.
from engine.pipeline.labels import features_for_config, spec_alphabet
from engine.pipeline.model import ResolvedSpec, cosmetic_features, raw_rename_map

# The combinations of settlement sets that reports name: the `configs` column of kern.tsv, the kern inventory, the review's units and the deep sweeps' labels. Each is a configuration the font is accepted under; none has a table of its own, since the one table, `every-set` (`table.TABLE`), covers every combination.
SETTLEMENT_CONFIGS = ("default", "ss03", "ss04", "ss05", "ss03+ss05", "ss07")
# The isolated-overlay taste configurations (`model.isolated_overlay_active`). Nothing settles under them, so they have no table. The conformance sweep covers them at `OVERLAY_MAX_LENGTH`, relying on read-back's isolation check. `engine/test_conform.py` checks that this tuple matches the registry's `overlay: isolated` features.
OVERLAY_CONFIGS = ("ss10",)
# The configurations that hold a cosmetic set (`model.cosmetic_features`), each of which settles as its settlement configuration does (`model.settlement_features`): ss06 as `default`, ss06+ss07 as ss07. A cosmetic set only redraws unjoined shapes after settlement, so these have no table and no review units. The conformance sweep shapes each to `COSMETIC_MAX_LENGTH` against its settlement configuration's stream with the cosmetic copies substituted, and read-back checks the cosmetic lookups themselves (`check_cosmetic` in `engine/build-blood/readback_gsub.blood`). `engine/test_conform.py` checks that this tuple is exactly the acceptance configurations that hold a cosmetic set.
COSMETIC_CONFIGS = ("ss06", "ss06+ss07")
# Every configuration the font is accepted under.
ACCEPTANCE_CONFIGS = SETTLEMENT_CONFIGS + OVERLAY_CONFIGS + COSMETIC_CONFIGS
# The overlay sweep's length, whatever the conformance sweep's maximum length. Single letters show that each cmap glyph maps to its copy, and pairs show that no pair forms, joins, or moves. Together with read-back's isolation check, that covers every text.
OVERLAY_MAX_LENGTH = 2
# The cosmetic sweep's length, whatever the conformance sweep's maximum length. Every state of a redrawn stance appears by length 3 (unjoined, entered, exiting, both, and after a ZWNJ or the namer dot), and kerning reads only neighbors, so a font whose cosmetic lookup substitutes only unjoined cells after settlement (read-back) and a spec whose conditions name no cosmetic set (spec_load) shape every longer text as its settlement configuration does with the same substitutions.
COSMETIC_MAX_LENGTH = 3

# The combinations' length in a sweep that goes deeper; a shorter sweep takes them to its own maximum length. One unit walks a combination whole, and at length 6 its texts would be tens of times as many.
COMBINED_MAX_LENGTH = 5


def table_sets(spec: ResolvedSpec) -> tuple[str, ...]:
    """Return the sets the build's table combines, sorted: those some rune of the spec has marker copies for (`ResolvedSpec.marker_features`), as the kernel picks them (`sets_of` in `engine/kernel-blood/every_set.blood`). Over the whole alphabet those are the sets the registry gives no `overlay:`, which are the ones that change what letters settle to, and on a narrowed one they can be fewer."""
    return tuple(sorted({name for sets in spec.marker_features.values() for name in sets}))


def reported_configs(sets: Collection[str]) -> tuple[str, ...]:
    """Return the configurations kern.tsv and the kern inventory name for a table of the sets `sets`: those of `SETTLEMENT_CONFIGS` whose sets are all among them, in that order. That is all of them for the build's table over the whole alphabet, and `default` alone for a table with no sets, such as a configuration built alone."""
    held = frozenset(sets)
    return tuple(config for config in SETTLEMENT_CONFIGS if features_for_config(config) <= held)


def combined_configs(spec: ResolvedSpec) -> tuple[str, ...]:
    """Return the combinations: every nonempty subset of the sets the table combines (`table_sets`) that `SETTLEMENT_CONFIGS` does not name, smallest first and then in name order, each named by its sets sorted and joined by `+`. ss03 and ss05 are separate members of a subset though both rename ·Tea, as the font gives ·Tea a copy for each and one for both."""
    built = {features_for_config(config) for config in SETTLEMENT_CONFIGS}
    sets = table_sets(spec)
    return tuple(
        "+".join(subset)
        for size in range(1, len(sets) + 1)
        for subset in combinations(sets, size)
        if frozenset(subset) not in built
    )


def cosmetic_combined_configs(spec: ResolvedSpec) -> tuple[str, ...]:
    """Return each cosmetic set beside every settlement set `combined_configs` combines, named as it names them. A cosmetic set redraws unjoined letters after settlement whatever the letters settled under, so one configuration with every settlement set on shows it over the combinations' settlement."""
    names = ("+".join(sorted({*table_sets(spec), name})) for name in sorted(cosmetic_features(spec)))
    return tuple(name for name in names if name not in COSMETIC_CONFIGS)


def swept_configs(spec: ResolvedSpec) -> tuple[str, ...]:
    """Return every configuration the sweeps cover, in the order their requests and summaries list them: `ACCEPTANCE_CONFIGS`, `cosmetic_combined_configs` and then `combined_configs`."""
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
    """Return the groups of runes a text must name a rune of each of for the combination `config` to need it: for each of its sets, the runes that set renames (`renamed_runes`), a group two sets share given once. A text that names no rune of a set's group reaches the settlement lookup with the glyphs it has with that set off, and settles as it does with that set off, because every record gated on the set belongs to a rune of the group or has one on its right. So a smaller subset's units compare that text. The first half rests on read-back as well: it holds the font to one renaming lookup for each set, registered under that set alone and making exactly the planned substitutions (`check_single_stage` in `engine/build-blood/readback_gsub.blood`), so turning a set on changes no glyph outside its group. A set for which that is not so, one with a record that fails `unconfined_feature_records`, or that renames nothing, gives no group, and the texts without its letters stay in this combination's sweep."""
    groups: dict[frozenset[str], None] = {}
    for feature in sorted(features_for_config(config)):
        runes = renamed_runes(spec, feature)
        if runes and not unconfined_feature_records(spec, feature):
            groups[runes] = None
    return tuple(groups)


def combined_triggers(spec: ResolvedSpec) -> dict[str, tuple[frozenset[str], ...]]:
    """Return the trigger groups of each combination the sweeps cover: the characters of each of its groups of runes (`combined_groups`, `trigger_letters`), one of each of which a text must hold. A combination with no group is left out, and its unit shapes every text."""
    groups = {
        config: tuple(trigger_letters(spec, runes) for runes in combined_groups(spec, config))
        for config in combined_configs(spec)
    }
    return {config: letters for config, letters in groups.items() if letters}
