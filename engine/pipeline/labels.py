"""What the modules that read a spec share of its configurations: a configuration's feature set, and the configurations the font is accepted under. The program states the same configurations for its own (`engine/build-blood/build_inputs.blood`), which engine/test_labels.py holds to these."""

from __future__ import annotations

from collections.abc import Collection

# The combinations of settlement sets that reports name: the `configs` column of kern.tsv, the kern inventory, the review's units and the sweeps' labels. Each is a configuration the font is accepted under; none has a table of its own, since the one table, `every-set` (`table.TABLE`), covers every combination.
SETTLEMENT_CONFIGS = ("default", "ss03", "ss04", "ss05", "ss03+ss05", "ss07")
# The configurations that hold a set the registry marks `overlay: isolated`. Nothing settles under them.
OVERLAY_CONFIGS = ("ss10",)
# The configurations that hold a cosmetic set (`model.cosmetic_features`), each of which settles as its settlement configuration does: ss06 as `default`, ss06+ss07 as ss07. A cosmetic set only redraws unjoined shapes after settlement.
COSMETIC_CONFIGS = ("ss06", "ss06+ss07")
# Every configuration the font is accepted under.
ACCEPTANCE_CONFIGS = SETTLEMENT_CONFIGS + OVERLAY_CONFIGS + COSMETIC_CONFIGS


def features_for_config(config: str) -> frozenset[str]:
    return frozenset() if config == "default" else frozenset(config.split("+"))


def reported_configs(sets: Collection[str]) -> tuple[str, ...]:
    """Return the configurations kern.tsv and the kern inventory name for a table of the sets `sets`: those of `SETTLEMENT_CONFIGS` whose sets are all among them, in that order. That is all of them for the build's table over the whole alphabet, and `default` alone for a table with no sets, such as a configuration built alone."""
    held = frozenset(sets)
    return tuple(config for config in SETTLEMENT_CONFIGS if features_for_config(config) <= held)
