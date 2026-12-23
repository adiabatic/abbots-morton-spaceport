"""GSUB emission: the settlement tables transcribed as positive rules, whose backtrack matches settled glyphs, since GSUB backtrack sees the glyphs substituted earlier in the pass, and whose lookahead matches raw ones.

Lookups are defined in the order they must apply, because definition order fixes their LookupList indices, and both HarfBuzz and CoreText apply lookups from different features in index order.

1. The ss10 input substitution: single substitutions from each letter's raw cmap glyph to its anchor-free `.ss10` copy. It comes first so that under ss10 it runs before formation. The copies appear in no formation sequence, marker line, ZWNJ lock class, or settlement input, so under ss10 no ligature forms, nothing settles, and each letter keeps its own cluster.
2. Formation: a type-4 lookup over the registry's ligature sequences. A ligature that the late-formation guard (`engine/kernel-rs/src/guard.rs`) ever blocks moves into its own chaining-context lookup, `qs_formation_guarded`, which runs first. Its generated `ignore sub` rows implement the guard over the two raw lookahead slots. ZWNJ-explicit forming rows come before them, because HarfBuzz skips a ZWNJ in contextual matching and a guard class could otherwise match across one. The verdicts come from one `guard-sweep` call to the kernel crate, which does not depend on the configuration, so formation can run before the marker substitutions.
3. The stylistic-set marker substitutions (unlock sets and policy-only sets): unconditional, one lookup per set, after formation so that turning on a set cannot undo a ligature. Composite markers represent several sets on at once.
4. The ZWNJ lock: `sub uni200C @qs_lock_input' by @qs_lock_output`. The input class holds every rune, ligature runes included, and every marker copy (`_lock_input_members`), and the output class each one's `.noentry` copy (`model.locked_glyph_name`), so no rune follows a ZWNJ raw. A rune with an entry on some stance settles from its lock output to `.locked` cells, which have no entry anchor; a rune with none settles from it to its ordinary cells.
5. The settlement rows' outcome lookups, registered in no feature and referenced by name from those rows. Each is a single substitution, and lookup k holds each input glyph's k-th distinct outcome, for the input glyphs whose rows name that many, so there are as many as the most outcomes any input glyph has (`_settle_outcome_lookups`). feaLib resolves `lookup NAME` through a dict, while an inline `by` makes it rescan every rule since the last `subtable;` for a compatible inner lookup, which is quadratic in the rows per family.
6. One settlement lookup, `qs_settle`, of chained-context rows of the form `sub <backtrack> X' lookup NAME <lookahead>;`, with a `subtable;` break between input families and positive rules only. It is marked `useExtension` so that its per-rule format-3 subtables sit behind 32-bit Extension offsets. Without it, the depth-4 rules push the uint16 subtable-offset headroom below read-back's floor (`SUBTABLE_OFFSET_HEADROOM_FLOOR` in engine/build-rs/src/readback.rs).
7. The namer-dot calt, after settlement: the dot is lowered before a Short letter, except before a ZWNJ and after a mid-word glyph. It is emitted here because Senior's namer-dot calt is the emission's: the font compile writes none of its own. Its follower class includes the ss10 copies of the Short letters, so the dot still lowers under ss10. The mid-word glyphs (`namer_midword`, the Latin letters and digits the glyph files hold, `midword_glyphs` in engine/build-rs/src/junior.rs) are the exception: after one, a `·` is a mid-word middot, as in Catalan `l·l`, and keeps its height. A ZWNJ between the two ends the word, and the dot after it lowers. HarfBuzz reads the mid-word row's backtrack through a ZWNJ, so a lowering row that names the ZWNJ comes ahead of the mid-word row. A font without Latin glyphs has neither row. `namer_dot_lookup` writes the lookup and its classes, which Junior's namer dot repeats under names without the `qs_` prefix (engine/build-rs/src/junior.rs).
8. One single-substitution lookup per cosmetic set (`model.cosmetic_features`), `qs_<set>_cosmetic`, registered under that set alone: each unjoined cell glyph a `cosmetic:` record redraws to its cosmetic copy, which the glyph chain mints (the build crate's, `engine/build-rs/src/mint.rs`). It comes last, so every settlement row and the namer dot have read the cell glyph before it is redrawn, and the set changes no join.

The rules are read by duck typing against `table.Rule`: `input_glyph`, `backtrack`, `look1` to `look4` (tuples of glyph labels or None), `outcome`, `joint`, and `provenance`. `look3` and `look4` are read with `getattr`, so tables without them still work. A live `look3` compiles to a third lookahead class after `look2`, the raw third slot a depth-3 record reads, and a live `look4` to a fourth. Senior's rules are those of one table that covers every combination of the stylistic sets, `every-set`, which a caller passes wrapped as `EverySet`. Its alphabet has a letter for each state of the letters the sets change, so its raw labels name their sets themselves, and each is spelled as the marker copy that state has in the font (`every_set_renames`).

In its place a caller can pass the configurations' tables, `tables_by_config`, for a font that covers those configurations alone. Their rule lists are folded into one by exact-duplicate union, after each configuration's raw labels are renamed to its marker copies (`model.raw_rename_map`). Two rules with the same window key and different outcomes raise EmitError.

Nothing else differs between the two forms: the marker copies, formation, the sort key, the class names and every check are the same. The caller chooses the form, and the configurations' tables do not fold with that one.

Before returning, `emit_gsub` asserts that no locked copy or ZWNJ lock output appears in a raw lookahead class, that every glyph a rule names is in the planned glyph set, that the only `ignore sub` rows are the namer-dot lookup's ZWNJ guard and mid-word row and the generated late-formation guard rows, and that every emitted row and every table rule are matched to each other (`_assert_fold_sources`). It also asserts that no settlement rule can match across a ZWNJ under HarfBuzz's skip (`_assert_no_match_across_zwnj`): every rule's input is a lock input or a lock output, every lookahead member is a boundary glyph or a lock input, a rule whose input is a lock output has no backtrack unless it names `uni200C`, and every class that names `space` or `periodcentered` names `uni200C` too. No rule sets a lookahead slot past a free one (`_assert_no_lookahead_gap`), no guarded ligature starts inside a plain one's sequence, or inside a guarded one where that one's guard blocks it, and no ligature's sequence takes a ligature (`_check_formation_order`), and no guarded sequence begins another ligature's (`_refuse_a_shared_longer_ligature`).

Besides the FEA text, the plan holds a structured copy of every stage: the ss10 input map, the guarded formation rows and plain ligatures, the per-feature marker substitutions, the settlement rows, the namer-dot stage and its mid-word class, the calt lookup order, and the cosmetic substitutions. Each structured row is recorded where its FEA line is appended, so the two are always in the same order. Read-back checks the compiled font against the crate's copy of it (engine/build-rs/src/readback.rs). Nothing is parsed back out of the FEA text.

The build emits through the build crate's port of this module (`engine/build-rs/src/emit_gsub.rs`, which `engine/build-rs/src/emit.rs` runs in the after-tables run's process), which also writes the shipped settlement order the shipped-order walk reads and the behavior classes the deep sweep's key reads, and hands read-back, which runs in the crate too (`engine/build-rs/src/readback.rs`), the plan this module's `GsubPlan` holds. This module's emitter is what `engine/tools/scratch_build.py` runs over a candidate's build, which leaves no windows heads for the crate to read the tables through, and what the tests that compile a font of their own run, and `engine/test_python_emitters.py` holds its texts to the crate's.
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass, field
from typing import Any, Collection, Iterable, Mapping

from engine.pipeline import kernel_exec
from engine.pipeline.minting import marker_states
from engine.pipeline.model import (
    MARKER_TAG_SEPARATOR,
    CellId,
    GlyphRecord,
    ResolvedSpec,
    locked_glyph_name,
    marker_glyph_name,
    marker_tag_name,
    raw_rename_map,
    relevant_marker_features,
)
from engine.pipeline.settle import RightToken


class EmitError(Exception):
    pass


# The name of the one table that covers every combination of the stylistic sets (`EverySet`). It is not a configuration's name.
EVERY_SET = "every-set"


@dataclass(frozen=True)
class EverySet:
    """The table `every-set` as the emitter takes it, in place of the configurations' tables. Each letter a stylistic set changes has a raw label for each state of its sets: `qsTea` with none on, `qsTea@ss03_ss05` with both, `qsTea@ss03.noentry` after a ZWNJ. Settled labels name no set, since a settled glyph's name keeps none. `table` must be named `every-set` and carry what a crate-built table carries for the order check: `fold_order`, holding that name alone, and one of `buckets` for each rule."""

    table: Any


# The format of `behavior_classes.json`, which the build crate's emission writes (`behavior_text` in engine/build-rs/src/emit.rs) and `artifact_cycle.deep_sweep_skip_lines` reads.
BEHAVIOR_CLASSES_FORMAT = "ams-behavior-classes/1"


@dataclass(frozen=True)
class FormationRow:
    """One emitted row of the guarded formation lookup as glyph sets: the marked input sequence, the lookahead slots nearest first (a literal glyph is a one-member set), and the rune the row forms, or None for an `ignore sub` row."""

    sequence: tuple[str, ...]
    lookahead: tuple[frozenset[str], ...]
    ligature: str | None


@dataclass(frozen=True)
class SettleRule:
    """One emitted settlement row as glyph sets: the input glyph, the backtrack class if any, the non-empty lookahead slots in emitted order, and the outcome. `sources` lists the table rules folded into this row as `(configuration name, rule index in that configuration's table)` pairs, in fold order."""

    input_glyph: str
    backtrack: frozenset[str] | None
    lookahead: tuple[frozenset[str], ...]
    outcome: str
    sources: tuple[tuple[str, int], ...] = ()


@dataclass
class GsubPlan:
    fea_text: str
    class_definitions: list[str] = field(default_factory=list)
    rule_count: int = 0
    marker_glyphs: dict[str, str] = field(default_factory=dict)  # marker glyph -> base raw glyph
    locked_glyphs: dict[str, str] = field(default_factory=dict)  # locked copy -> raw glyph
    named_glyphs: frozenset[str] = frozenset()
    ss10_input: dict[str, str] = field(default_factory=dict)  # raw cmap glyph -> .ss10 copy
    formation_guarded_rows: tuple[FormationRow, ...] = ()
    formation_plain: tuple[tuple[tuple[str, ...], str], ...] = ()  # (components, ligature)
    marker_lines: dict[str, dict[str, str]] = field(default_factory=dict)  # feature -> {source: target}
    settle_rules: tuple[SettleRule, ...] = ()
    namer_dot_stage: tuple[str, str, frozenset[str]] | None = None  # (dot, lowered, followers)
    namer_midword: frozenset[str] = frozenset()  # the backtrack class of the namer dot's mid-word row
    calt_stages: tuple[str, ...] = ()  # lookup names in calt definition order
    cosmetic_lines: dict[str, dict[str, str]] = field(
        default_factory=dict
    )  # cosmetic set -> {cell glyph: copy}


class _ClassRegistry:
    def __init__(self) -> None:
        self.by_members: dict[tuple[str, ...], str] = {}
        self.definitions: list[str] = []

    def ref(self, members: tuple[str, ...], hint: str) -> str:
        if len(members) == 1:
            return members[0]
        members = tuple(sorted(members))
        name = self.by_members.get(members)
        if name is None:
            name = f"@{hint}"
            suffix = 0
            while any(line.startswith(name + " ") for line in self.definitions):
                suffix += 1
                name = f"@{hint}_{suffix}"
            self.by_members[members] = name
            self.definitions.append(f"{name} = [{' '.join(members)}];")
        return name


def _fea_safe(label: str) -> str:
    return "".join(ch if (ch.isalnum() or ch in "._") else "_" for ch in label)


def _marker_lookups(
    spec: ResolvedSpec,
) -> tuple[dict[str, list[str]], dict[str, str], dict[str, dict[str, str]]]:
    """Return the marker substitution lines per stylistic set, the marker glyphs mapped to their runes, and the same substitutions as source-to-target maps for read-back. The lookup for set F maps the bare rune and every marker state over the sets before F to that state plus F, so several sets on at once compose in definition order."""
    per_feature: dict[str, list[str]] = {}
    per_feature_pairs: dict[str, dict[str, str]] = {}
    marker_glyphs: dict[str, str] = {}
    all_features = sorted(
        {feature for rune_name in spec.runes for feature in relevant_marker_features(spec, rune_name)}
    )
    for rune_name in spec.runes:
        relevant = relevant_marker_features(spec, rune_name)
        if not relevant:
            continue
        for glyph in marker_states(rune_name, relevant):
            marker_glyphs[glyph] = rune_name
        for index, feature in enumerate(sorted(relevant, key=all_features.index)):
            earlier = tuple(sorted(relevant, key=all_features.index)[:index])
            lines = per_feature.setdefault(feature, [])
            pairs = per_feature_pairs.setdefault(feature, {})
            for mask in range(1 << len(earlier)):
                state = frozenset(f for bit, f in enumerate(earlier) if mask & (1 << bit))
                source = marker_glyph_name(rune_name, state)
                target = marker_glyph_name(rune_name, state | {feature})
                lines.append(f"    sub {source} by {target};")
                pairs[source] = target
    return per_feature, marker_glyphs, per_feature_pairs


def _marker_names(spec: ResolvedSpec) -> frozenset[str]:
    """Every marker copy and its locked copy. A rule with one of these in a lookahead slot is sorted ahead of the bare-label rules that would otherwise match its windows first."""
    _per_feature, marker_glyphs, _pairs = _marker_lookups(spec)
    return frozenset(marker_glyphs) | frozenset(locked_glyph_name(name) for name in marker_glyphs)


def every_set_renames(spec: ResolvedSpec) -> dict[str, str]:
    """The glyph each raw label of the table `every-set` that names a letter's sets stands for: `qsTea@ss03_ss05` is the marker copy qsTea.ss03_ss05, and `qsTea@ss03_ss05.noentry` that copy's locked copy. A label that names no set is its own glyph, so the bare rune is not here."""
    renames: dict[str, str] = {}
    for rune_name in spec.runes:
        for glyph, state in marker_states(rune_name, relevant_marker_features(spec, rune_name)).items():
            label = f"{rune_name}{MARKER_TAG_SEPARATOR}{'_'.join(sorted(state))}"
            renames[label] = glyph
            renames[locked_glyph_name(label)] = locked_glyph_name(glyph)
    return renames


def _formation_lines(
    spec: ResolvedSpec,
    registry: _ClassRegistry,
    guard_verdicts: Mapping[tuple[str, RightToken, RightToken], bool],
) -> tuple[list[str], list[str], list[str], list[FormationRow], list[tuple[tuple[str, ...], str]]]:
    """Formation lines split by the late-formation guard. Returns the guarded chaining-context lookup lines, the plain type-4 lookup lines, the generated `ignore sub` statements (exempt from the no-`ignore sub` check), the guarded rows as glyph sets, and the plain (components, ligature) pairs. Each structured row is appended next to the line it describes.

    `guard_verdicts` is the crate's full `guard-sweep` result over the two raw slots after the sequence. For each follower of a ligature:

    - Blocked before every letter and every boundary: a one-slot `ignore sub` over a class of such followers.
    - Blocked only before some letters, and before no boundary (a letter-blocked follower): a two-slot `ignore sub` over a class of those letters. A boundary or text edge in the second slot falls through to the forming fallback, which matches its False verdict.
    - Blocked before every boundary but not before some letters (a partly blocked follower): two-slot forming rows for the released letters, after a ZWNJ-explicit two-slot `ignore sub` and before a one-slot `ignore sub` that matches anything, text edge included.
    - Blocked before some boundaries but not others: EmitError, because the lookup cannot express it.

    A guarded ligature whose sequence begins another's, guarded or plain, is an EmitError too (`_refuse_a_shared_longer_ligature`).

    ZWNJ-explicit forming rows come before the `ignore sub` rows because HarfBuzz skips default-ignorables in contextual matching. Without them a guard class could match across a ZWNJ that the model treats as a boundary.
    """
    from engine.pipeline.settle import EDGE, NAMER_DOT, SPACE, ZWNJ

    letters = sorted(name for name, rune in spec.runes.items() if not rune.sequence)
    boundary_tokens = (EDGE, SPACE, ZWNJ, NAMER_DOT)
    guarded_lines: list[str] = []
    plain_lines: list[str] = []
    ignores: list[str] = []
    guarded_rows: list[FormationRow] = []
    plain_pairs: list[tuple[tuple[str, ...], str]] = []
    for name, rune in spec.runes.items():
        if not rune.sequence:
            continue
        full_followers: list[str] = []
        letter_blocked_followers: list[tuple[str, tuple[str, ...]]] = []
        partly_blocked_followers: list[tuple[str, tuple[str, ...]]] = []
        for follower in letters:
            follower_token = RightToken("letter", follower)
            blocked_letters = tuple(
                sorted(
                    second
                    for second in letters
                    if guard_verdicts[(name, follower_token, RightToken("letter", second))]
                )
            )
            blocked_boundaries = [
                guard_verdicts[(name, follower_token, boundary)] for boundary in boundary_tokens
            ]
            if not blocked_letters and not any(blocked_boundaries):
                continue
            if len(blocked_letters) == len(letters) and all(blocked_boundaries):
                full_followers.append(follower)
            elif all(blocked_boundaries):
                released = tuple(sorted(set(letters) - set(blocked_letters)))
                partly_blocked_followers.append((follower, released))
            elif any(blocked_boundaries):
                raise EmitError(
                    f"late-formation guard for {name} before {follower} blocks at some but not all boundary second slots — inexpressible in the pre-marker formation lookup"
                )
            else:
                letter_blocked_followers.append((follower, blocked_letters))
        if not full_followers and not letter_blocked_followers and not partly_blocked_followers:
            plain_lines.append(f"    sub {' '.join(rune.sequence)} by {name};")
            plain_pairs.append((tuple(rune.sequence), name))
            continue
        sequence = tuple(rune.sequence)
        marked_input = " ".join(f"{part}'" for part in rune.sequence)
        guarded_lines.append(f"    sub {marked_input} uni200C by {name};")
        guarded_rows.append(FormationRow(sequence, (frozenset({"uni200C"}),), name))
        for follower, _blocked in letter_blocked_followers:
            guarded_lines.append(f"    sub {marked_input} {follower} uni200C by {name};")
            guarded_rows.append(FormationRow(sequence, (frozenset({follower}), frozenset({"uni200C"})), name))
        for follower, _released in partly_blocked_followers:
            line = f"ignore sub {marked_input} {follower} uni200C;"
            guarded_lines.append(f"    {line}")
            guarded_rows.append(FormationRow(sequence, (frozenset({follower}), frozenset({"uni200C"})), None))
            ignores.append(line)
        for follower, released in partly_blocked_followers:
            for second in released:
                guarded_lines.append(f"    sub {marked_input} {follower} {second} by {name};")
                guarded_rows.append(
                    FormationRow(sequence, (frozenset({follower}), frozenset({second})), name)
                )
        if full_followers:
            ref = registry.ref(tuple(full_followers), f"qs_form_guard_{_fea_safe(name)}")
            line = f"ignore sub {marked_input} {ref};"
            guarded_lines.append(f"    {line}")
            guarded_rows.append(FormationRow(sequence, (frozenset(full_followers),), None))
            ignores.append(line)
        for follower, blocked in letter_blocked_followers:
            ref = registry.ref(blocked, f"qs_form_guard_{_fea_safe(name)}_{_fea_safe(follower)}")
            line = f"ignore sub {marked_input} {follower} {ref};"
            guarded_lines.append(f"    {line}")
            guarded_rows.append(FormationRow(sequence, (frozenset({follower}), frozenset(blocked)), None))
            ignores.append(line)
        for follower, _released in partly_blocked_followers:
            line = f"ignore sub {marked_input} {follower};"
            guarded_lines.append(f"    {line}")
            guarded_rows.append(FormationRow(sequence, (frozenset({follower}),), None))
            ignores.append(line)
        guarded_lines.append(f"    sub {marked_input} by {name};")
        guarded_rows.append(FormationRow(sequence, (), name))
    _refuse_a_shared_longer_ligature(guarded_rows, plain_pairs)
    return guarded_lines, plain_lines, ignores, guarded_rows, plain_pairs


def _refuse_a_shared_longer_ligature(
    rows: Iterable[FormationRow], plain: Iterable[tuple[tuple[str, ...], str]]
) -> None:
    """Raise EmitError when a guarded row's sequence begins another ligature's, guarded or `plain`. The feature compiler gathers the ligatures the guarded rows form into one nested ligature lookup, and a shaper does not hold a nested lookup to the glyphs its row matched, so the shorter ligature's row would form the longer ligature wherever the longer sequence's other letters follow. A plain ligature forms in a lookup after the guarded one, so a guarded row whose sequence begins its forms the shorter ligature first, where settlement takes the longer. One is refused whatever its guard blocks, a guard that blocks the shorter ligature before the longer's next letter among them."""
    formed = list(dict.fromkeys((row.sequence, row.ligature) for row in rows if row.ligature is not None))
    for shorter, short in formed:
        for longer, long in formed:
            if len(longer) > len(shorter) and longer[: len(shorter)] == shorter:
                raise EmitError(
                    f"the guarded formation of {short} ({' '.join(shorter)}) begins that of {long} ({' '.join(longer)}): the two share one ligature lookup, in which a shaper takes the longest ligature that matches, so a row that guards {short} would form {long} — inexpressible in the pre-marker formation lookup"
                )
        for longer, long in plain:
            if len(longer) > len(shorter) and longer[: len(shorter)] == shorter:
                raise EmitError(
                    f"the guarded formation of {short} ({' '.join(shorter)}) begins the plain one of {long} ({' '.join(longer)}): the guarded lookup runs first, so {short} would form where settlement forms {long} — inexpressible in the pre-marker formation lookup"
                )


def _check_formation_order(
    spec: ResolvedSpec, plain: Iterable[tuple[tuple[str, ...], str]], guarded: Collection[FormationRow]
) -> None:
    """Raise EmitError for ligatures whose formation the font's two lookups cannot make as settlement does, reading the text from the left and forming the longest ligature that its guard allows at each letter. The guarded lookup runs over the whole text before the plain one, so a guarded ligature that starts inside a plain one's sequence takes its letters first; one that starts at the plain one's first letter is `_refuse_a_shared_longer_ligature`'s to refuse, or parts from it. A guard's `ignore sub` row takes the letters it matches, as a row that forms a ligature does, so the guarded lookup never tries a ligature that starts inside a blocked one: a guarded ligature is refused wherever it can start inside a guarded one, itself among them, at letters the other's guard blocks, whether or not its own guard then blocks it too. A sequence that takes a ligature forms from an earlier formation's output, which settlement never reads: it forms the text's own letters."""
    for name, rune in spec.runes.items():
        for part in rune.sequence or ():
            if part in spec.runes and spec.runes[part].sequence:
                raise EmitError(
                    f"the formation of {name} takes {part}, which is itself a ligature, and settlement forms a ligature from the text's letters alone: spell {name}'s sequence in letters"
                )
    formed = list(dict.fromkeys((row.sequence, row.ligature) for row in guarded if row.ligature is not None))
    names = dict(formed)
    for row in guarded:
        if row.ligature is not None:
            continue
        name = names.get(row.sequence, "_".join(row.sequence))
        window = [frozenset({part}) for part in row.sequence] + list(row.lookahead)
        for start in range(1, len(row.sequence)):
            for other_sequence, other in formed:
                if all(letter in members for letter, members in zip(other_sequence, window[start:])):
                    raise EmitError(
                        f"the guard of {name} ({' '.join(row.sequence)}) blocks it where {other} ({' '.join(other_sequence)}) starts at the {row.sequence[start]} inside it: the row that blocks {name} takes its letters, so the font never tries {other} there, where settlement can form it — inexpressible in the pre-marker formation lookup"
                    )
    for sequence, name in plain:
        for other_sequence, other in formed:
            for start in range(1, len(sequence)):
                shared = min(len(other_sequence), len(sequence) - start)
                if sequence[start : start + shared] == other_sequence[:shared]:
                    raise EmitError(
                        f"the guarded formation of {other} ({' '.join(other_sequence)}) starts at {sequence[start]} inside the plain formation of {name} ({' '.join(sequence)}): the font forms every guarded ligature before any plain one, so it would form {other} where settlement forms {name} — inexpressible in the pre-marker formation lookups"
                    )


def _lock_input_members(spec: ResolvedSpec) -> list[str]:
    """The ZWNJ lock's input class: every rune, ligature runes included, and every marker copy of one, whether or not it has an entry. The crate files every input's rows after a ZWNJ under its lock output (`engine/kernel-rs/src/fixpoint.rs`), and the glyph chain mints the copy (the build crate's, `engine/build-rs/src/mint.rs`)."""
    members: list[str] = []
    for rune_name in spec.runes:
        members.append(rune_name)
        for glyph in marker_states(rune_name, relevant_marker_features(spec, rune_name)):
            members.append(glyph)
    return sorted(members)


@dataclass(frozen=True)
class _FoldedRule:
    input_glyph: str
    backtrack: tuple[str, ...] | None
    look1: tuple[str, ...] | None
    look2: tuple[str, ...] | None
    look3: tuple[str, ...] | None
    look4: tuple[str, ...] | None
    outcome: str
    provenance: tuple[str, ...]
    joint: bool
    sources: tuple[tuple[str, int], ...] = ()


def _config_features(config) -> frozenset[str]:
    if isinstance(config, str):
        return frozenset(config.split("+")) - {"default"}
    return frozenset(config)


def _config_name(config) -> str:
    """The configuration's name as `conform.ACCEPTANCE_CONFIGS` writes it. A name passes through, the empty feature set is `default`, and any other set is its members sorted and joined with `+`."""
    if isinstance(config, str):
        return config
    features = sorted(config)
    return "+".join(features) if features else "default"


def _lookahead_tags(rule) -> list[str]:
    """The marker tags in a rule's lookahead classes (`model.marker_tag_name`)."""
    return [
        member
        for slot in (rule.look1, rule.look2, getattr(rule, "look3", None), getattr(rule, "look4", None))
        for member in slot or ()
        if MARKER_TAG_SEPARATOR in member
    ]


def _renamed(rule, renames: dict[str, str]):
    """The rule with its raw labels renamed to their marker copies (`renames`: a configuration's from `model.raw_rename_map`, the table `every-set`'s from `every_set_renames`) and its marker tags spelled as the copies they name (`model.marker_tag_name`)."""
    if not renames and not _lookahead_tags(rule):
        return rule

    def relabel(member: str) -> str:
        if member in renames:
            return renames[member]
        spelled = marker_tag_name(member)
        return spelled if spelled is not None else member

    def slot(members: tuple[str, ...] | None) -> tuple[str, ...] | None:
        if members is None:
            return None
        return tuple(relabel(member) for member in members)

    return _FoldedRule(
        input_glyph=relabel(rule.input_glyph),
        backtrack=slot(rule.backtrack),
        look1=slot(rule.look1),
        look2=slot(rule.look2),
        look3=slot(getattr(rule, "look3", None)),
        look4=slot(getattr(rule, "look4", None)),
        outcome=relabel(rule.outcome),
        provenance=tuple(rule.provenance or ()),
        joint=bool(getattr(rule, "joint", False)),
    )


def _as_folded(rule, sources: tuple[tuple[str, int], ...]) -> _FoldedRule:
    def slot(members) -> tuple[str, ...] | None:
        return tuple(members) if members is not None else None

    return _FoldedRule(
        input_glyph=rule.input_glyph,
        backtrack=slot(rule.backtrack),
        look1=slot(rule.look1),
        look2=slot(rule.look2),
        look3=slot(getattr(rule, "look3", None)),
        look4=slot(getattr(rule, "look4", None)),
        outcome=rule.outcome,
        provenance=tuple(rule.provenance or ()),
        joint=bool(getattr(rule, "joint", False)),
        sources=sources,
    )


def _tables_in_fold_order(tables: Mapping | EverySet) -> list[tuple[Any, Any]]:
    """The tables whose rules ship, each with its configuration, in the order `_fold_rules` visits them: the configurations sorted by their sorted feature lists, or the table `every-set` alone. Raises EmitError for that table among the configurations', whose raw labels stand for other glyphs than its own."""
    if isinstance(tables, EverySet):
        return [(EVERY_SET, tables.table)]
    if EVERY_SET in tables:
        raise EmitError(
            f"{EVERY_SET} is among the configurations' tables, and it is not a configuration: its rules ship in place of theirs, never folded with them"
        )
    return [
        (config, table[0] if isinstance(table, (tuple, list)) else table)
        for config, table in sorted(tables.items(), key=lambda item: sorted(_config_features(item[0])))
    ]


def _fold_rules(tables_by_config: Mapping | EverySet, spec: ResolvedSpec | None = None) -> list[_FoldedRule]:
    """Fold the per-configuration tables into the one rule list the settlement lookup ships. Each row's `sources` names every table rule with the same window key, in fold order.

    The crate's exchange (`engine/kernel-rs/src/crossconfig.rs`) decides which windows each table takes from the others by where this fold and `_ordered_settle_rules` ship each rule, so a crate-built table carries the crate's model of that: the order its build expects this fold to visit the build's configurations in (`fold_order`) and each rule's sort key (`buckets`). With a spec, every such table is checked against the order shipped here (`_check_shipping`, `_check_bucket`), so the model cannot drift from the emitter unnoticed. A hand-built table carries neither and is not checked.

    The table `every-set` folds alone, so each of its rules is a row unless two are equal, and its rows keep its rules' order. It takes no part in the exchange, but its rules ship in the same order, sorted by the same key, so it carries the same two fields, and it is refused without them (`_check_every_set`).
    """
    rules: list[_FoldedRule] = []
    positions: dict[tuple, int] = {}
    marker_names = _marker_names(spec) if spec is not None else frozenset()
    every_set = isinstance(tables_by_config, EverySet)
    ordered = _tables_in_fold_order(tables_by_config)
    visiting = [config for config, _table in ordered]
    for config, table in ordered:
        if every_set:
            if spec is None:
                raise EmitError(
                    f"{EVERY_SET}: its labels name their sets, which only a spec can spell as glyphs"
                )
            _check_every_set(table)
            renames = every_set_renames(spec)
        else:
            _check_shipping(spec, config, table, visiting)
            renames = raw_rename_map(spec, _config_features(config))
        buckets = getattr(table, "buckets", ())
        for index, raw_rule in enumerate(getattr(table, "rules", ())):
            if every_set:
                _check_states(spec, raw_rule, renames)
            else:
                _check_tags(spec, config, raw_rule)
            rule = _renamed(raw_rule, renames)
            if spec is not None and buckets:
                _check_bucket(config, index, rule, buckets[index], marker_names)
            key = (
                rule.input_glyph,
                rule.backtrack,
                rule.look1,
                rule.look2,
                getattr(rule, "look3", None),
                getattr(rule, "look4", None),
            )
            source = (_config_name(config), index)
            position = positions.get(key)
            if position is None:
                positions[key] = len(rules)
                rules.append(_as_folded(rule, (source,)))
                continue
            folded = rules[position]
            if folded.outcome != rule.outcome:
                raise EmitError(
                    f"feature fold conflict at {key}: {folded.outcome} vs {rule.outcome} — the marker encoding cannot express this"
                )
            rules[position] = dataclasses.replace(folded, sources=folded.sources + (source,))
    return rules


def _check_shipping(spec: ResolvedSpec | None, config, table, visiting: list) -> None:
    """Raise EmitError where a crate-built table's model of the shipped order disagrees with `_fold_rules`: a bucket list that is not one per rule, or a `fold_order` (the crate's `Spellings::rank` order over the configurations its build named) that puts the configurations folded here in another order than `visiting`, the order `_fold_rules` visits them in. Tables from separate builds each name only their own build's configurations, so only those are compared."""
    if spec is None:
        return
    buckets = getattr(table, "buckets", ())
    rules = getattr(table, "rules", ())
    if buckets and len(buckets) != len(rules):
        raise EmitError(
            f"{_config_name(config)}: the table carries {len(buckets)} rule buckets for {len(rules)} rules"
        )
    expected: tuple[str, ...] = tuple(getattr(table, "fold_order", ()))
    if not expected:
        return
    folded = [_config_name(other) for other in visiting]
    if [name for name in folded if name in expected] != [name for name in expected if name in folded]:
        raise EmitError(
            f"{_config_name(config)}: the crate's exchange expects the fold to visit {list(expected)} in that order, but the emitter visits {folded}; `Spellings::rank` in engine/kernel-rs/src/crossconfig.rs and `_fold_rules` disagree"
        )


def _check_every_set(table) -> None:
    """Raise EmitError where the table `every-set` does not carry the order it was written for: its own name, a `fold_order` that holds that name alone, since no other table's rules ship beside its own, and one bucket for each rule. A configuration's table can go without the last two; this one cannot, so its order is always checked."""
    if table.config != EVERY_SET:
        raise EmitError(f"{EVERY_SET}: the table given for it is {table.config}'s")
    fold_order = tuple(getattr(table, "fold_order", ()))
    if fold_order != (EVERY_SET,):
        raise EmitError(
            f"{EVERY_SET}: the table's fold order is {list(fold_order)}, and it ships alone, so its fold order is {[EVERY_SET]}"
        )
    buckets, rules = getattr(table, "buckets", ()), getattr(table, "rules", ())
    if len(buckets) != len(rules):
        raise EmitError(f"{EVERY_SET}: the table carries {len(buckets)} rule buckets for {len(rules)} rules")


def _check_states(spec: ResolvedSpec | None, rule, renames: Mapping[str, str]) -> None:
    """Raise EmitError for a label of the table `every-set` that names sets the spec gives no marker copy for. `renames` holds every label that has one (`every_set_renames`), so any other label that names sets is refused, in whichever slot it stands: a set the letter does not have, a letter no set changes, or sets out of name order. A label of a letter that has not settled, with sets or without, in the locked form or not, is refused in the two places where only a settled letter stands, the backtrack and the outcome: there it would name a glyph the lookup never leaves, or leave one no later rule reads. The message says the letter and its sets, not the label."""
    if spec is None:
        return
    slots = (
        ((rule.input_glyph,), None),
        (rule.backtrack, "before it"),
        (rule.look1, None),
        (rule.look2, None),
        (getattr(rule, "look3", None), None),
        (getattr(rule, "look4", None), None),
        ((rule.outcome,), "as its outcome"),
    )
    ruled = renames.get(rule.input_glyph, rule.input_glyph.partition(MARKER_TAG_SEPARATOR)[0])
    for label, settled in ((member, settled) for slot, settled in slots for member in slot or ()):
        letter, _separator, state = label.removesuffix(".noentry").partition(MARKER_TAG_SEPARATOR)
        if MARKER_TAG_SEPARATOR not in label or label in renames:
            if settled is not None and letter in spec.runes:
                sets = f" with the sets {state.split('_')} on" if state else ""
                raise EmitError(
                    f"{EVERY_SET}: the rule for {ruled} names {letter}{sets} {settled}, where the letter has settled and is named by its stance"
                )
            continue
        relevant = relevant_marker_features(spec, letter)
        if relevant:
            has = f"has a copy for each combination of {list(relevant)}, its sets in that order"
        else:
            has = "has no copy for any set"
        raise EmitError(
            f"{EVERY_SET}: the rule for {ruled} names {letter} with the sets {state.split('_')} on, and {letter} {has}"
        )


def _check_bucket(config, index: int, rule, bucket: int, marker_names: frozenset[str]) -> None:
    """Raise EmitError when the crate's bucket for a table rule is not the bits of `_settle_sort_key` over the renamed rule."""
    backtrack_free, late = _settle_sort_key(rule, marker_names)
    shipped = (int(backtrack_free) << 1) | int(late)
    if shipped != bucket:
        placed = "table" if config == EVERY_SET else "crate's exchange"
        raise EmitError(
            f"{_config_name(config)}: rule {index} for {rule.input_glyph} sorts into bucket {shipped} here, but the {placed} placed it in bucket {bucket}; `bucket` in engine/kernel-rs/src/crossconfig.rs and `_settle_sort_key` disagree"
        )


def _check_tags(spec: ResolvedSpec | None, config, rule) -> None:
    """Raise EmitError for a marker tag in `rule` that the crate's marker partition and `model.relevant_marker_features` disagree on: a tag must name a marker rune and a subset of its marker features, and never the features `config` itself sets for it, which the crate writes as the raw label."""
    if spec is None:
        return
    features = _config_features(config)
    for tag in _lookahead_tags(rule):
        raw, _separator, state = tag.partition(MARKER_TAG_SEPARATOR)
        rune_name = raw.removesuffix(".noentry")
        relevant = (
            frozenset(relevant_marker_features(spec, rune_name)) if rune_name in spec.runes else frozenset()
        )
        named = frozenset(state.split("_")) if state else frozenset()
        if not relevant or not named <= relevant or named == relevant & features:
            raise EmitError(
                f"{_config_name(config)}: the rule for {rule.input_glyph} names the marker tag {tag}, which this spec's marker features do not give another configuration (relevant features {sorted(relevant)})"
            )


def _settle_sort_key(rule, marker_names: frozenset[str]) -> tuple[bool, bool]:
    """Where `_ordered_settle_rules` puts a renamed rule among its input's rules, lowest first: backtrack rules ahead of backtrack-free ones, and inside each, the rules whose lookahead names a marker copy (`marker_names`) or `uni200C` ahead of the rest. The crate's exchange computes the same key as a bucket (`engine/kernel-rs/src/crossconfig.rs`'s `bucket`, the bits of this tuple), and `_fold_rules` checks the two agree on every rule of a crate-built table."""
    lookahead = (rule.look1, rule.look2, getattr(rule, "look3", None), getattr(rule, "look4", None))
    early = any(label in marker_names or label == "uni200C" for slot in lookahead for label in slot or ())
    return (rule.backtrack is None, not early)


def _ordered_settle_rules(rules: Iterable, marker_names: frozenset[str] = frozenset()) -> list:
    """The folded rules in the order the settlement lines are emitted, which is the order read-back expects per input glyph and the order the shipped lookup matches in."""
    by_input: dict[str, list] = {}
    for rule in rules:
        by_input.setdefault(rule.input_glyph, []).append(rule)
    by_family: dict[str, list] = {}
    for input_glyph, input_rules in by_input.items():
        # The first matching rule wins. The order keeps two blocks, as `rulefold.rs` does: the committed rules, which carry a backtrack, then the rules that drop the left slot at a boundary. Within each block, a rule whose lookahead names a marker copy goes ahead of bare-label rules that would otherwise match its windows through a dropped slot; a marker label and the bare label it replaces never occur in the same stream, because the marker substitution is unconditional. A rule whose lookahead names uni200C, a boundary row, goes up with them, so no marker-naming rule of its table moves ahead of it. No part of this order guards a ZWNJ: HarfBuzz skips a ZWNJ that a class does not name, but the ZWNJ lock leaves no rune raw after one and no class names a lock output, so no rule matches across a ZWNJ wherever it ships (`_assert_no_match_across_zwnj`). The fold appends each configuration's rows in table order, and within one table a later rule that overlaps an earlier one never sorts ahead of it under this key: a backtrack-free rule never precedes a backtrack rule it overlaps, and between rules of one status the later one constrains only lookahead slots the earlier one constrains, with the same classes (`the_emitter_s_sort_never_moves_an_overlapping_rule_ahead` in `engine/kernel-rs/src/fold.rs` pins this). So the stable sort never moves it ahead and keeps each table's own order between overlapping rules; the table build's exchange (`engine/kernel-rs/src/crossconfig.rs`) relies on that.
        ordered = sorted(input_rules, key=lambda rule: _settle_sort_key(rule, marker_names))
        by_family.setdefault(input_glyph.split(".")[0], []).extend(ordered)
    return [rule for family_rules in by_family.values() for rule in family_rules]


def _settle_outcome_lookups(grouped: Iterable) -> tuple[dict[tuple[str, str], str], list[str]]:
    """The single-substitution lookups that hold the distinct (input glyph, outcome) pairs: a pair goes in lookup k when its outcome is the k-th its input glyph takes, in first-seen order, so no lookup maps an input glyph twice and there are as many lookups as the most outcomes any input glyph has. First-seen order keeps the FEA text deterministic. Returns the lookup name per pair and the FEA blocks that define them."""
    names: dict[tuple[str, str], str] = {}
    outcomes_seen: dict[str, int] = {}
    lines: list[list[str]] = []
    for rule in grouped:
        pair = (rule.input_glyph, rule.outcome)
        if pair in names:
            continue
        index = outcomes_seen.get(rule.input_glyph, 0)
        outcomes_seen[rule.input_glyph] = index + 1
        if index == len(lines):
            lines.append([])
        names[pair] = f"qs_settle_outcome_{index}"
        lines[index].append(f"    sub {rule.input_glyph} by {rule.outcome};")
    blocks = [
        f"lookup qs_settle_outcome_{index} {{\n" + "\n".join(subs) + f"\n}} qs_settle_outcome_{index};"
        for index, subs in enumerate(lines)
    ]
    return names, blocks


def _settle_lines(
    grouped: Iterable, registry: _ClassRegistry, outcome_lookups: Mapping[tuple[str, str], str]
) -> list[str]:
    """One FEA line per rule of an already ordered list, with a `subtable;` break wherever the input family changes. Each line names the lookup `outcome_lookups` holds for its (input glyph, outcome) pair, right after the marked input glyph as FEA requires."""
    lines: list[str] = []
    counters: dict[str, int] = {}
    current_family: str | None = None
    for rule in grouped:
        family = rule.input_glyph.split(".")[0]
        if current_family is not None and family != current_family:
            lines.append("    subtable;")
        current_family = family
        base = _fea_safe(rule.input_glyph)
        index = counters.get(base, 0)
        counters[base] = index + 1
        parts = ["sub"]
        if rule.backtrack:
            parts.append(registry.ref(tuple(rule.backtrack), f"s_{base}_bk{index}"))
        parts.append(f"{rule.input_glyph}'")
        parts.append(f"lookup {outcome_lookups[(rule.input_glyph, rule.outcome)]}")
        if rule.look1:
            parts.append(registry.ref(tuple(rule.look1), f"s_{base}_la1_{index}"))
        if rule.look2:
            parts.append(registry.ref(tuple(rule.look2), f"s_{base}_la2_{index}"))
        if getattr(rule, "look3", None):
            parts.append(registry.ref(tuple(rule.look3), f"s_{base}_la3_{index}"))
        if getattr(rule, "look4", None):
            parts.append(registry.ref(tuple(rule.look4), f"s_{base}_la4_{index}"))
        provenance = "; ".join(dict.fromkeys(str(p) for p in (rule.provenance or ()) if p))
        comment_bits = [
            bit for bit in ("joint row" if getattr(rule, "joint", False) else "", provenance) if bit
        ]
        comment = f"  # {' | '.join(comment_bits)}" if comment_bits else ""
        lines.append("    " + " ".join(parts) + ";" + comment)
    return lines


def _settle_rule_of(rule) -> SettleRule:
    """One folded rule as the plan's structured row, with its slots as glyph sets and the sources the fold recorded."""
    return SettleRule(
        input_glyph=rule.input_glyph,
        backtrack=frozenset(rule.backtrack) if rule.backtrack else None,
        lookahead=tuple(
            frozenset(slot)
            for slot in (
                rule.look1,
                rule.look2,
                getattr(rule, "look3", None),
                getattr(rule, "look4", None),
            )
            if slot
        ),
        outcome=rule.outcome,
        sources=tuple(getattr(rule, "sources", ())),
    )


def _assert_fold_sources(rules: Iterable, tables_by_config: Mapping | EverySet) -> None:
    """Check that every emitted row names at least one table rule it was folded from, that every table rule of every configuration is the source of exactly one row, and that the rows name exactly the configurations that have rules. A row with no source would ship a rule no table derived, and a table rule with no row would be missing from the font."""
    rules = list(rules)
    unsourced = [rule for rule in rules if not getattr(rule, "sources", ())]
    if unsourced:
        raise EmitError(
            f"{len(unsourced)} folded row(s) name no table rule they came from, starting at {unsourced[0].input_glyph} -> {unsourced[0].outcome}"
        )
    counts: dict[tuple[str, int], int] = {}
    for rule in rules:
        for source in rule.sources:
            counts[source] = counts.get(source, 0) + 1
    doubled = sorted(source for source, count in counts.items() if count != 1)
    if doubled:
        raise EmitError(f"{len(doubled)} table rule(s) source more than one folded row: {doubled[:5]}")
    contributing: list[str] = []
    for config, table in _tables_in_fold_order(tables_by_config):
        name = _config_name(config)
        want = set(range(len(getattr(table, "rules", ()))))
        got = {index for source_name, index in counts if source_name == name}
        if got != want:
            raise EmitError(
                f"{name}: {len(want - got)} table rule(s) fold into no emitted row, {len(got - want)} recorded source(s) name no rule of the table"
            )
        if want:
            contributing.append(name)
    named = {source_name for rule in rules for source_name, _ in rule.sources}
    if named != set(contributing):
        raise EmitError(
            f"the folded rows name configurations {sorted(named)}, not the {contributing} the fold was handed"
        )


# The glyphs a settlement class names for a boundary: the ZWNJ, the space and the namer dot.
_BOUNDARY_GLYPHS = frozenset({"uni200C", "space", "periodcentered"})


def _assert_invariants(
    rules: Iterable,
    named_glyphs: frozenset[str],
    fea: str,
    locked: frozenset[str],
    allowed_ignores: frozenset[str] = frozenset(),
) -> None:
    for rule in rules:
        for slot in (rule.look1, rule.look2, getattr(rule, "look3", None), getattr(rule, "look4", None)):
            if not slot:
                continue
            leaked = set(slot) & locked
            if leaked:
                raise EmitError(f"locked copy or ZWNJ lock output in a raw lookahead class: {sorted(leaked)}")
    missing: set[str] = set()
    for rule in rules:
        for name in (rule.input_glyph, rule.outcome):
            if name not in named_glyphs:
                missing.add(name)
        for slot in (
            rule.backtrack,
            rule.look1,
            rule.look2,
            getattr(rule, "look3", None),
            getattr(rule, "look4", None),
        ):
            for name in slot or ():
                if name not in named_glyphs and name not in _BOUNDARY_GLYPHS:
                    missing.add(name)
    if missing:
        raise EmitError(f"rules name glyphs outside the planned glyph set: {sorted(missing)}")
    selection_lines = [
        line
        for line in fea.split("\n")
        if "ignore sub" in line and line.split("#")[0].strip() not in allowed_ignores
    ]
    if selection_lines:
        raise EmitError(f"selection-semantics ignore sub leaked into the emitted FEA: {selection_lines[:3]}")


def _rule_label(rule) -> str:
    """A settlement rule as an error names it: its input glyph, its outcome, and the table rules it was folded from as `<configuration>#<rule index>`."""
    sources = "; ".join(f"{config}#{index}" for config, index in getattr(rule, "sources", ()))
    return f"{rule.input_glyph} -> {rule.outcome}" + (f" (from {sources})" if sources else "")


def _assert_no_lookahead_gap(rules: Iterable) -> None:
    """Raise EmitError for a rule that sets a lookahead slot past one it leaves free. A rule's line lists the classes of its set slots one after another, so the font would read the class past the gap one letter too early."""
    for rule in rules:
        look = (rule.look1, rule.look2, getattr(rule, "look3", None), getattr(rule, "look4", None))
        for free in range(1, len(look)):
            if look[free] and not look[free - 1]:
                raise EmitError(
                    f"settlement rule {_rule_label(rule)}: its lookahead slot {free + 1} is set and slot {free} is free, and the font's rule lists its set slots one after another, so it would read slot {free + 1}'s class at slot {free} — a fault in the crate's enumeration or its fold, not in a rune"
                )


_LOCK_CLASS_FAULT = "the ZWNJ lock's input class is every rune and every marker copy (`_lock_input_members`), so this is a fault in the emitter or the crate, not in a rune: the class misses a glyph the tables settle, or a table names a glyph that is neither"


def _assert_no_match_across_zwnj(
    rules: Iterable, lock_inputs: frozenset[str], lock_outputs: frozenset[str]
) -> None:
    """Raise EmitError wherever HarfBuzz could match a settlement rule across a ZWNJ, which splits runs, so that the letter after one is word-initial. In GSUB context matching HarfBuzz skips a ZWNJ at any backtrack or lookahead slot whose class does not name `uni200C` and tries the slot on the glyph beyond it; CoreText does not skip. The ZWNJ lock replaces every member of its input class (`lock_inputs`: every rune and every marker copy) after a ZWNJ with its lock output (`lock_outputs`), so the glyph after a ZWNJ is a lock output, a boundary glyph, or a glyph no settlement rule reads. Four checks, each raising on the first rule that fails it:

    1. Every lookahead member is a boundary glyph or a member of `lock_inputs`. No lookahead class names a lock output (`_assert_invariants`), so a lookahead class can skip a ZWNJ only onto a boundary glyph.
    2. Every rule's input is a member of `lock_inputs` or of `lock_outputs`. A lock input is its lock output after a ZWNJ, so its own rules never meet a ZWNJ before it, and no input follows a ZWNJ raw.
    3. A rule whose input is a lock output, which always follows a ZWNJ, has no backtrack, or one that names `uni200C`.
    4. Every class that names `space` or `periodcentered`, in the backtrack or a lookahead slot, names `uni200C` too, so a ZWNJ there is matched rather than skipped onto the boundary glyph after it.

    With all four, no slot of a settlement rule can skip a ZWNJ and still match, so HarfBuzz matches each rule exactly where reading `uni200C` as a literal label does, as the shipped-order walk reads it (`replay-emitted`, `engine/kernel-rs/src/shipped_order.rs`). The first three hold by construction: the lock's input class is every rune and marker copy, the tables' lookahead classes hold raw labels, and the crate files an input's rows after a ZWNJ under its lock output with the ZWNJ as their only left, so that input's rules are backtrack-free (`engine/kernel-rs/src/fixpoint.rs`, `rulefold.rs`). A failure of one of them is therefore a fault in the emitter or the crate, and no rune edit causes one. The fourth holds while every boundary class is the crate's `BOUNDARY_LOOKAHEAD_CLASS`.
    """
    for rule in rules:
        label = _rule_label(rule)
        backtrack = tuple(rule.backtrack or ())
        look = (rule.look1, rule.look2, getattr(rule, "look3", None), getattr(rule, "look4", None))
        lookahead = [tuple(members or ()) for members in look]
        slots = [("its backtrack", backtrack)]
        slots += [(f"its lookahead slot {index}", members) for index, members in enumerate(lookahead, 1)]
        for slot_name, members in slots:
            bare = sorted(set(members) & {"space", "periodcentered"})
            if bare and "uni200C" not in members:
                raise EmitError(
                    f"settlement rule {label}: {slot_name} names {' and '.join(bare)} but not uni200C, so HarfBuzz skips a ZWNJ there and tries the slot on the {bare[0]} after it, across the ZWNJ — name uni200C in every class that names a boundary glyph, so that a ZWNJ there is matched rather than skipped"
                )
        for index, members in enumerate(lookahead, 1):
            unlocked = sorted(set(members) - _BOUNDARY_GLYPHS - lock_inputs)
            if unlocked:
                shown = ", ".join(unlocked[:5])
                if len(unlocked) > 5:
                    shown += f" and {len(unlocked) - 5} more"
                raise EmitError(
                    f"settlement rule {label}: its lookahead slot {index} names {shown}, which the ZWNJ lock does not replace, so it can follow a ZWNJ raw and a class that names it can match it across a skipped ZWNJ — {_LOCK_CLASS_FAULT}"
                )
        if rule.input_glyph in lock_outputs:
            if backtrack and "uni200C" not in backtrack:
                raise EmitError(
                    f"settlement rule {label}: its input is a ZWNJ lock output, which always follows a ZWNJ, and its backtrack does not name uni200C, so HarfBuzz skips that ZWNJ and tries the backtrack on the glyph before it, across the ZWNJ — the crate files a lock output's rows with the ZWNJ as their only left, so its rules carry no backtrack, and one here is a fault in the crate's enumeration or its fold"
                )
        elif rule.input_glyph not in lock_inputs:
            raise EmitError(
                f"settlement rule {label}: its input is neither a ZWNJ lock input nor a lock output, so it follows a ZWNJ raw, where HarfBuzz tries a backtrack of its rules on the glyph before the ZWNJ and the tables' rows for it sit under a lock output the font never makes — {_LOCK_CLASS_FAULT}"
            )


@dataclass(frozen=True)
class NamerDotLookup:
    """The namer-dot lookup `namer_dot_lookup` writes: its FEA lines in order (the follower class, the mid-word class when there is one, and the lookup), the lookup's name, and its mid-word row, or None without mid-word glyphs."""

    lines: tuple[str, ...]
    name: str
    midword_ignore: str | None


def namer_dot_lookup(
    dot_glyph: str,
    lowered_glyph: str,
    followers: Iterable[str],
    midword: Iterable[str] = (),
    prefix: str = "qs_",
) -> NamerDotLookup:
    """The lookup that lowers the namer dot before a follower (stage 7), with its classes, its names starting with `prefix`: it keeps the dot's height before a ZWNJ and after a mid-word glyph, and lowers a dot after a ZWNJ even when a mid-word glyph comes before the ZWNJ. Its rows are the ZWNJ guard, then, with mid-word glyphs, the lowering row after a ZWNJ and the mid-word row, then the lowering row. `emit_gsub` writes Senior's through it and `build_family` Junior's, so the two fonts share the rule shape."""
    followers_class = f"@{prefix}namer_short_followers"
    lines = [f"{followers_class} = [{' '.join(sorted(set(followers)))}];"]
    body = [
        # HarfBuzz skips default-ignorables such as ZWNJ in contextual matching unless a rule names them. Without this ignore the dot would lower across a ZWNJ, which must act as a word boundary.
        f"    ignore sub {dot_glyph}' uni200C;"
    ]
    midword_ignore: str | None = None
    names = sorted(set(midword))
    if names:
        midword_class = f"@{prefix}namer_midword"
        lines.append(f"{midword_class} = [{' '.join(names)}];")
        midword_ignore = f"ignore sub {midword_class} {dot_glyph}' {followers_class};"
        # A dot after a ZWNJ is at a word start, but HarfBuzz reads the mid-word row's backtrack through the ZWNJ (and through any other default-ignorable), so a row that names the ZWNJ lowers the dot first. It follows the guard, so a dot between two ZWNJs keeps its height.
        body.append(f"    sub uni200C {dot_glyph}' {followers_class} by {lowered_glyph};")
        body.append(f"    {midword_ignore}")
    body.append(f"    sub {dot_glyph}' {followers_class} by {lowered_glyph};")
    name = f"{prefix}namer_dot_word_start"
    lines.append(f"lookup {name} {{\n" + "\n".join(body) + f"\n}} {name};")
    return NamerDotLookup(tuple(lines), name, midword_ignore)


def emit_gsub(
    spec: ResolvedSpec,
    tables_by_config: Mapping | EverySet,
    glyphs: Mapping[CellId, GlyphRecord] | None = None,
    ss10_copies: Mapping[str, str] | None = None,
    namer_dot: tuple[str, str] | None = ("periodcentered", "periodcentered.lowered"),
    cosmetic_substitutions: Mapping[str, Mapping[str, str]] | None = None,
    namer_midword: Iterable[str] = (),
) -> GsubPlan:
    """Emit the GSUB feature code and its structured plan from the configurations' tables, or from the table `every-set` alone (`EverySet`). `glyphs` supplies the glyph names that the rules are checked against and the namer-dot follower class. Without it, the namer-dot stage is left out. `ss10_copies` maps raw cmap glyph names to their anchor-free `.ss10` copies for the ss10 input substitution. Without it, the ss10 input substitution is left out and the FEA says so in a comment. `namer_midword` names the glyphs after which the namer dot is not lowered (stage 7)."""
    registry = _ClassRegistry()
    rules = _fold_rules(tables_by_config, spec)
    per_feature_markers, marker_glyphs, marker_pairs = _marker_lookups(spec)
    marker_names = _marker_names(spec)
    guard_verdicts = kernel_exec.guard_sweep(spec)
    formation_guarded, formation_plain, formation_ignores, guarded_rows, plain_pairs = _formation_lines(
        spec, registry, guard_verdicts
    )
    _check_formation_order(spec, plain_pairs, guarded_rows)
    grouped_rules = _ordered_settle_rules(rules, marker_names)
    outcome_lookups, outcome_blocks = _settle_outcome_lookups(grouped_rules)
    settle_lines = _settle_lines(grouped_rules, registry, outcome_lookups)
    rule_count = len(grouped_rules)

    lock_inputs = _lock_input_members(spec)
    lock_outputs = [locked_glyph_name(name) for name in lock_inputs]

    names_by_cell: dict[CellId, str] = {}
    if glyphs:
        names_by_cell = {cell: record.name for cell, record in glyphs.items()}

    parts: list[str] = []
    parts.append("# Generated by engine/pipeline/emit_gsub.py. Do not hand-edit.")
    parts.append("")
    parts.extend(registry.definitions)
    parts.append(f"@qs_lock_input = [{' '.join(lock_inputs)}];")
    parts.append(f"@qs_lock_output = [{' '.join(lock_outputs)}];")
    parts.append("")

    if ss10_copies:
        ss10_input_lines = [
            f"    sub {raw_name} by {copy_name};" for raw_name, copy_name in sorted(ss10_copies.items())
        ]
        parts.append(
            "lookup qs_ss10_isolated_input {\n" + "\n".join(ss10_input_lines) + "\n} qs_ss10_isolated_input;"
        )
        parts.append("")

    if formation_guarded:
        parts.append(
            "lookup qs_formation_guarded {\n" + "\n".join(formation_guarded) + "\n} qs_formation_guarded;"
        )
        parts.append("")
    if formation_plain or not formation_guarded:
        parts.append("lookup qs_formation {\n" + "\n".join(formation_plain) + "\n} qs_formation;")

    feature_lookup_names: dict[str, str] = {}
    for feature in sorted(per_feature_markers):
        lookup_name = f"qs_{feature}_marker"
        feature_lookup_names[feature] = lookup_name
        parts.append(
            f"\nlookup {lookup_name} {{\n" + "\n".join(per_feature_markers[feature]) + f"\n}} {lookup_name};"
        )

    parts.append("\nlookup qs_zwnj {\n    sub uni200C @qs_lock_input' by @qs_lock_output;\n} qs_zwnj;")
    if outcome_blocks:
        parts.append("\n" + "\n".join(outcome_blocks))
    parts.append("\nlookup qs_settle useExtension {\n" + "\n".join(settle_lines) + "\n} qs_settle;")

    namer_lines: list[str] = []
    namer_dot_stage: tuple[str, str, frozenset[str]] | None = None
    midword = sorted(set(namer_midword))
    midword_ignore: str | None = None
    if namer_dot is not None and names_by_cell:
        dot_glyph, lowered_glyph = namer_dot
        shorts = spec.registry.predicate_classes.get("shorts", frozenset())
        follower_names = {record_name for cell, record_name in names_by_cell.items() if cell.rune in shorts}
        if ss10_copies:
            follower_names.update(copy for raw_name, copy in ss10_copies.items() if raw_name in shorts)
        followers = sorted(follower_names)
        if followers:
            namer_dot_stage = (dot_glyph, lowered_glyph, frozenset(followers))
            namer = namer_dot_lookup(dot_glyph, lowered_glyph, followers, midword)
            namer_lines.extend(namer.lines)
            midword_ignore = namer.midword_ignore
    if namer_lines:
        parts.append("")
        parts.extend(namer_lines)

    cosmetic_lines = {
        feature: dict(sorted(pairs.items()))
        for feature, pairs in sorted((cosmetic_substitutions or {}).items())
        if pairs
    }
    for feature, pairs in cosmetic_lines.items():
        lookup_name = f"qs_{feature}_cosmetic"
        body = "\n".join(f"    sub {source} by {copy};" for source, copy in pairs.items())
        parts.append(f"\nlookup {lookup_name} {{\n{body}\n}} {lookup_name};")

    calt_lookups = []
    if formation_guarded:
        calt_lookups.append("qs_formation_guarded")
    if formation_plain or not formation_guarded:
        calt_lookups.append("qs_formation")
    calt_lookups.extend(["qs_zwnj", "qs_settle"])
    if namer_lines:
        calt_lookups.append("qs_namer_dot_word_start")
    parts.append(
        "\nfeature calt {\n" + "\n".join(f"    lookup {name};" for name in calt_lookups) + "\n} calt;"
    )

    for feature in sorted(feature_lookup_names):
        parts.append(f"\nfeature {feature} {{\n    lookup {feature_lookup_names[feature]};\n}} {feature};")

    if ss10_copies:
        parts.append("\nfeature ss10 {\n    lookup qs_ss10_isolated_input;\n} ss10;")
    else:
        parts.append("\n# ss10 input substitution skipped: no ss10 copy inventory supplied.")

    for feature in cosmetic_lines:
        parts.append(f"\nfeature {feature} {{\n    lookup qs_{feature}_cosmetic;\n}} {feature};")

    fea = "\n".join(parts) + "\n"

    named_glyphs: set[str] = set(lock_inputs) | set(lock_outputs) | set(marker_glyphs)
    named_glyphs.update(names_by_cell.values())
    named_glyphs.update(spec.runes)
    if ss10_copies:
        named_glyphs.update(ss10_copies.values())
    for pairs in cosmetic_lines.values():
        named_glyphs.update(pairs.values())
    locked_set = frozenset(name for name in named_glyphs if ".noentry" in name) | frozenset(lock_outputs)
    allowed_ignores = (
        (frozenset({f"ignore sub {namer_dot[0]}' uni200C;"}) if namer_dot is not None else frozenset())
        | frozenset(formation_ignores)
        | (frozenset({midword_ignore}) if midword_ignore is not None else frozenset())
    )
    _assert_fold_sources(grouped_rules, tables_by_config)
    _assert_invariants(rules, frozenset(named_glyphs), fea, locked_set, allowed_ignores)
    _assert_no_match_across_zwnj(grouped_rules, frozenset(lock_inputs), locked_set)
    _assert_no_lookahead_gap(grouped_rules)

    return GsubPlan(
        fea_text=fea,
        class_definitions=list(registry.definitions),
        rule_count=rule_count,
        marker_glyphs=marker_glyphs,
        locked_glyphs={locked_glyph_name(name): name for name in lock_inputs},
        named_glyphs=frozenset(named_glyphs),
        ss10_input=dict(ss10_copies) if ss10_copies else {},
        formation_guarded_rows=tuple(guarded_rows),
        formation_plain=tuple(plain_pairs),
        marker_lines={feature: dict(pairs) for feature, pairs in marker_pairs.items()},
        settle_rules=tuple(_settle_rule_of(rule) for rule in grouped_rules),
        namer_dot_stage=namer_dot_stage,
        namer_midword=frozenset(midword) if midword_ignore is not None else frozenset(),
        calt_stages=tuple(calt_lookups),
        cosmetic_lines=cosmetic_lines,
    )
