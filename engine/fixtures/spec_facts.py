"""Facts of a spec that tests hold the program or the rune files to, each worked out here from the spec alone: the features a settlement reads (`capability_features`), the combinations of stylistic sets its table is for (`table_sets`, `combined_configs`), the marker renaming of a configuration (`raw_rename_map`), whether a configuration is an isolated overlay (`isolated_overlay_active`), and the records gated on a set that can fire in a text without a letter the set renames (`unconfined_records`)."""

from __future__ import annotations

from collections.abc import Collection
from itertools import combinations

from engine.pipeline.labels import SETTLEMENT_CONFIGS, features_for_config
from engine.pipeline.model import ResolvedSpec, locked_glyph_name, marker_glyph_name, relevant_marker_features


def capability_features(spec: ResolvedSpec) -> list[str]:
    """Return every feature tag a settlement can read, sorted: the ones a stance's unlocks are gated on and the ones an unlock's or a policy record's `when:` names. The late-formation guard quantifies over the same ones (`capability_features` in `engine/kernel-blood/guard.blood`)."""
    features: set[str] = set()
    for rune in spec.runes.values():
        unlocks = [unlock for stance in rune.stances.values() for unlock in stance.surface.unlocks]
        features.update(unlock.feature for unlock in unlocks)
        policy = rune.policy
        records = (*policy.refuse, *policy.prefer, *policy.extend, *policy.contract, *policy.resolve)
        whens = [unlock.when for unlock in unlocks] + [record.when for record in records]
        features.update(when.feature for when in whens if when is not None and when.feature is not None)
    return sorted(features)


def table_sets(spec: ResolvedSpec) -> tuple[str, ...]:
    """Return the sets the build's table combines, sorted: those some rune of the spec has marker copies for (`ResolvedSpec.marker_features`), as the kernel picks them (`sets_of` in `engine/kernel-blood/every_set.blood`)."""
    return tuple(sorted({name for sets in spec.marker_features.values() for name in sets}))


def combined_configs(spec: ResolvedSpec) -> tuple[str, ...]:
    """Return every nonempty subset of the sets the table combines that no settlement configuration names, the smallest first and then in name order, each by its sets joined with `+`."""
    named = {features_for_config(config) for config in SETTLEMENT_CONFIGS}
    sets = table_sets(spec)
    return tuple(
        "+".join(subset)
        for size in range(1, len(sets) + 1)
        for subset in combinations(sets, size)
        if frozenset(subset) not in named
    )


def raw_rename_map(spec: ResolvedSpec, features: frozenset[str]) -> dict[str, str]:
    """Return the map from raw labels to their marker copies under `features`: each rune with marker copies for an active set maps to its marker copy, and its locked copy to the marker's locked copy."""
    renames: dict[str, str] = {}
    for rune_name in spec.runes:
        relevant = frozenset(relevant_marker_features(spec, rune_name)) & features
        if relevant:
            marker = marker_glyph_name(rune_name, relevant)
            renames[rune_name] = marker
            renames[locked_glyph_name(rune_name)] = locked_glyph_name(marker)
    return renames


def isolated_overlay_active(spec: ResolvedSpec, features: Collection[str]) -> bool:
    """Return whether any of `features` is registered with `overlay: isolated` (ss10), under which nothing settles and every junction is a break."""
    return any(
        feature in spec.registry.features and spec.registry.features[feature].overlay == "isolated"
        for feature in features
    )


def renamed_runes(spec: ResolvedSpec, features: frozenset[str]) -> frozenset[str]:
    """Return the runes with a marker copy for one of `features`."""
    return frozenset(name for name in raw_rename_map(spec, features) if name in spec.runes)


def unconfined_records(spec: ResolvedSpec, features: frozenset[str]) -> list[str]:
    """Return each policy record gated on one of `features` that belongs to no rune the feature renames and whose `right:` is not of such runes alone, by where it is written. A prefer's `right:` does not count, since settlement decides a prefer before it knows the right slot of a letter it looks ahead to. A text that names none of the renamed runes settles as it does with the feature off where there is no such record."""
    found = []
    for name, rune in spec.runes.items():
        for kind in ("refuse", "prefer", "extend", "contract", "resolve"):
            for record in getattr(rune.policy, kind):
                feature = record.when.feature
                if feature is None or feature not in features:
                    continue
                renamed = renamed_runes(spec, frozenset({feature}))
                right = record.when.right
                named = right is not None and bool(right.family) and renamed.issuperset(right.family)
                if name not in renamed and (kind == "prefer" or not named):
                    found.append(str(record.provenance))
    return found
