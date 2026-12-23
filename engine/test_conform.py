"""Tests for conform.py: the alphabet and the configuration rosters, which partition the acceptance configurations by the registry, and the combinations, which with the settlement configurations are every subset of the registry's settlement sets. The conformance sweep itself, its merges, its summary and the kern assignment its facts carry are the crates' (engine/sweep-rs/tests/sweep_font.rs and sweep_run.rs, the unit tests of engine/sweep-rs/src/sweep_run.rs, and engine/build-rs/tests/sweep_facts.rs); what the deep sweep makes of the plan-time check is engine/test_deep_sweep.py's."""

import dataclasses
import importlib.util
import itertools

import pytest

from engine.pipeline import conform
from engine.pipeline.fixtures import mini_spec


@pytest.fixture(scope="module")
def spec():
    return mini_spec()


class TestAlphabet:
    def test_twelve_symbols(self, spec):
        alphabet = conform.spec_alphabet(spec)
        assert sorted(ord(ch) for ch in alphabet) == [
            0x0020,
            0x00B7,
            0x200C,
            0xE650,
            0xE652,
            0xE653,
            0xE65A,
            0xE665,
            0xE667,
            0xE670,
            0xE679,
            0xE67A,
        ]

    def test_features_for_config(self):
        assert conform.features_for_config("default") == frozenset()
        assert conform.features_for_config("ss02+ss03") == frozenset({"ss02", "ss03"})


class TestIsolatedOverlay:
    """`OVERLAY_CONFIGS` is exactly the acceptance configurations whose features activate an `overlay: isolated` taste set, `COSMETIC_CONFIGS` exactly the rest that hold an `overlay: cosmetic` set, and `SETTLEMENT_CONFIGS` the others. For an overlay configuration the conformance sweep takes everything from the registry and the font's `hmtx`, and never calls the crate; a cosmetic configuration settles as its settlement configuration does. The live registry knows every acceptance configuration's features."""

    def test_the_rosters_partition_the_acceptance_set_by_the_registry(self, spec):
        from engine.pipeline.model import cosmetic_features, isolated_overlay_active
        from engine.pipeline.spec_load import load_default_spec

        assert (
            conform.SETTLEMENT_CONFIGS + conform.OVERLAY_CONFIGS + conform.COSMETIC_CONFIGS
            == conform.ACCEPTANCE_CONFIGS
        )
        assert not set(conform.SETTLEMENT_CONFIGS) & set(conform.OVERLAY_CONFIGS)
        for registry_spec in (spec, load_default_spec()):
            overlays = tuple(
                config
                for config in conform.ACCEPTANCE_CONFIGS
                if isolated_overlay_active(registry_spec, conform.features_for_config(config))
            )
            assert overlays == conform.OVERLAY_CONFIGS
        live = load_default_spec()
        for config in conform.ACCEPTANCE_CONFIGS:
            assert conform.features_for_config(config) <= set(live.registry.features), config
        cosmetic = tuple(
            config
            for config in conform.ACCEPTANCE_CONFIGS
            if conform.features_for_config(config) & cosmetic_features(live)
            and not isolated_overlay_active(live, conform.features_for_config(config))
        )
        assert cosmetic == conform.COSMETIC_CONFIGS


def _gated(kind: str, **when):
    """The mini spec with ·May, a letter no set renames, given one `kind` record gated on ss04, which renames ·It alone, under the conditions `when`."""
    from engine.pipeline.model import Policy, PolicyRecord, Provenance, When

    spec = mini_spec()
    record = PolicyRecord(
        kind=kind,
        when=When(feature="ss04", **when),
        provenance=Provenance("qsMay.yaml", f"policy.{kind}[0]"),
    )
    may = dataclasses.replace(spec.runes["qsMay"], policy=dataclasses.replace(Policy(), **{kind: (record,)}))
    return dataclasses.replace(spec, runes={**spec.runes, "qsMay": may})


class TestConfinedRecords:
    """Which records gated on a set `unconfined_feature_records` takes as confined to the letters the set renames, on a letter it does not rename."""

    @pytest.mark.parametrize("kind", ["refuse", "extend", "contract", "resolve", "prefer"])
    def test_the_right_slot_confines_every_kind_but_a_prefer(self, kind):
        """A right slot naming only ·It confines a refuse, an extend, a contract and a resolve. It does not confine a prefer, which fires while the slot is undecided in the simulated prospect, so ss04 then gives a combination no group. One more family in the slot confines nothing."""
        from engine.pipeline.model import Condition

        named = (f"qsMay.yaml:policy.{kind}[0]",)
        spec = _gated(kind, right=Condition(family=("qsIt",)))
        assert conform.renamed_runes(spec, "ss04") == {"qsIt"}
        assert conform.unconfined_feature_records(spec, "ss04") == (named if kind == "prefer" else ())
        tea, it = frozenset({"qsTea"}), frozenset({"qsIt"})
        assert conform.combined_groups(spec, "ss03+ss04") == ((tea,) if kind == "prefer" else (tea, it))
        wider = _gated(kind, right=Condition(family=("qsIt", "qsTea")))
        assert conform.unconfined_feature_records(wider, "ss04") == named

    @pytest.mark.parametrize("kind", ["refuse", "extend", "contract", "resolve", "prefer"])
    def test_the_left_slot_confines_none(self, kind):
        from engine.pipeline.model import Condition

        spec = _gated(kind, left=Condition(family=("qsIt",)))
        assert conform.unconfined_feature_records(spec, "ss04") == (f"qsMay.yaml:policy.{kind}[0]",)


def _uncovered(spec) -> set[frozenset[str]]:
    """The subsets of the sets `spec`'s registry gives no `overlay:` that are neither a settlement configuration nor a combination."""
    sets = [name for name, info in spec.registry.features.items() if info.overlay is None]
    every = {
        frozenset(subset) for size in range(len(sets) + 1) for subset in itertools.combinations(sets, size)
    }
    configs = (*conform.SETTLEMENT_CONFIGS, *conform.combined_configs(spec))
    held = [conform.features_for_config(config) for config in configs]
    assert len(set(held)) == len(held) and set(held) <= every
    return every - set(held)


class TestCombinations:
    """`combined_configs` gives every subset of the registry's settlement sets that no settlement configuration holds, once each."""

    @pytest.fixture(scope="class")
    def live(self):
        from engine.pipeline.spec_load import load_default_spec

        return load_default_spec()

    def test_the_settlement_configurations_and_the_combinations_are_every_subset(self, live):
        """A set added to the registry fails here until a settlement configuration turns it on, which puts every subset that holds it among the combinations."""
        assert _uncovered(live) == set()

    def test_a_set_no_settlement_configuration_turns_on_is_uncovered_until_one_does(self, live, monkeypatch):
        """The made-up set is ss99, a tag no font can have, since OpenType's stylistic sets end at ss20."""
        from engine.pipeline.model import FeatureInfo

        registry = dataclasses.replace(
            live.registry, features={**live.registry.features, "ss99": FeatureInfo(kind="capability")}
        )
        fifth = dataclasses.replace(live, registry=registry)
        uncovered = _uncovered(fifth)
        assert frozenset({"ss99"}) in uncovered and all("ss99" in subset for subset in uncovered)
        assert len(uncovered) == len(conform.SETTLEMENT_CONFIGS) + len(conform.combined_configs(live))
        monkeypatch.setattr(conform, "SETTLEMENT_CONFIGS", (*conform.SETTLEMENT_CONFIGS, "ss99"))
        assert _uncovered(fifth) == set()

    def test_the_settlement_sets_are_the_ones_the_font_gives_marker_copies(self, live):
        """The registry's sets without an `overlay:` are the sets some letter has a marker copy for (`model.relevant_marker_features`), which is how the font tells one combination from another, and each renames a letter and confines its records to it, so each gives a combination a group. ss03 and ss05 rename one letter, so a combination of the two and another set asks for two letters."""
        from engine.pipeline.model import relevant_marker_features

        marked = {feature for name in live.runes for feature in relevant_marker_features(live, name)}
        assert set(conform.settlement_sets(live)) == marked
        for config in conform.combined_configs(live):
            groups = conform.combined_groups(live, config)
            assert set(groups) == {
                conform.renamed_runes(live, feature) for feature in conform.features_for_config(config)
            }
        assert len(conform.combined_groups(live, "ss03+ss04+ss05")) == 2

    @pytest.mark.parametrize("on", [False, True])
    def test_a_build_makes_the_table_for_them_exactly_when_the_sweeps_cover_them(self, monkeypatch, on):
        """One edit turns both on, so no build ships the table for every combination with its combinations unswept, and no sweep holds the combinations to a font without it."""
        monkeypatch.setattr(conform, "COMBINED_CONFIGS_SWEPT", on)
        found = importlib.util.find_spec("engine.pipeline.every_set")
        assert found is not None and found.loader is not None
        fresh = importlib.util.module_from_spec(found)
        found.loader.exec_module(fresh)
        assert fresh.ASKED is on

    def test_the_switch_decides_whether_the_sweeps_cover_them(self, live, monkeypatch):
        """Off, the sweeps cover the acceptance configurations and no combination has a trigger; on, they cover every combination and each cosmetic set beside every settlement set as well, after the acceptance configurations, which stay as they are."""
        monkeypatch.setattr(conform, "COMBINED_CONFIGS_SWEPT", False)
        assert conform.swept_configs(live) == conform.ACCEPTANCE_CONFIGS
        assert conform.combined_triggers(live) == {}
        monkeypatch.setattr(conform, "COMBINED_CONFIGS_SWEPT", True)
        combined = conform.combined_configs(live)
        assert conform.swept_configs(live) == (
            *conform.ACCEPTANCE_CONFIGS,
            "+".join(sorted({*conform.settlement_sets(live), "ss06"})),
            *combined,
        )
        assert set(conform.combined_triggers(live)) == set(combined)
