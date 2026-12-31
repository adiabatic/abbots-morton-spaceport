"""Tests for conform.py: the alphabet and the configuration rosters, which partition the acceptance configurations by the registry, and the combinations, which with the settlement configurations are every subset of the registry's settlement sets. The conformance sweep itself, its merges, its summary and the kern assignment its facts carry are the packages' (engine/sweep-blood/sweep_run_tests.blood and engine/build-blood/sweep_facts_cases_tests.blood) and engine/test_program_runs_units.py's; what the deep sweep makes of the plan-time check is engine/test_deep_sweep.py's."""

import dataclasses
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
    """`OVERLAY_CONFIGS` is exactly the acceptance configurations whose features activate an `overlay: isolated` taste set, `COSMETIC_CONFIGS` exactly the rest that hold an `overlay: cosmetic` set, and `SETTLEMENT_CONFIGS` the others. For an overlay configuration the conformance sweep takes everything from the registry and the font's `hmtx`, and never calls the kernel; a cosmetic configuration settles as its settlement configuration does. The live registry knows every acceptance configuration's features."""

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


def _every_subset(spec) -> set[frozenset[str]]:
    """Every subset of the sets `spec`'s table combines, the empty one included."""
    sets = conform.table_sets(spec)
    return {
        frozenset(subset) for size in range(len(sets) + 1) for subset in itertools.combinations(sets, size)
    }


def _named(spec) -> list[frozenset[str]]:
    """The sets of each configuration a report names under `spec`'s table and each combination, in order."""
    configs = (*conform.reported_configs(conform.table_sets(spec)), *conform.combined_configs(spec))
    return [conform.features_for_config(config) for config in configs]


def _settlement_sets(spec) -> tuple[str, ...]:
    """The stylistic sets the registry gives no `overlay:`, sorted: the ones that change what letters settle to."""
    return tuple(sorted(name for name, info in spec.registry.features.items() if info.overlay is None))


class TestCombinations:
    """`combined_configs` gives every subset of the table's sets that no settlement configuration names, once each."""

    @pytest.fixture(scope="class")
    def live(self):
        from engine.pipeline.spec_load import load_default_spec

        return load_default_spec()

    @pytest.mark.parametrize("which", ["live", "mini"])
    def test_the_reported_configurations_and_the_combinations_are_every_subset_once(self, live, which):
        spec = live if which == "live" else mini_spec()
        named = _named(spec)
        assert len(set(named)) == len(named) and set(named) == _every_subset(spec)

    def test_the_live_combinations_are_the_ten_of_four_sets_that_no_configuration_names(self, live):
        assert conform.combined_configs(live) == (
            "ss03+ss04",
            "ss03+ss07",
            "ss04+ss05",
            "ss04+ss07",
            "ss05+ss07",
            "ss03+ss04+ss05",
            "ss03+ss04+ss07",
            "ss03+ss05+ss07",
            "ss04+ss05+ss07",
            "ss03+ss04+ss05+ss07",
        )

    def test_a_set_no_settlement_configuration_names_is_combined_alone_and_with_the_rest(self):
        """The mini spec's ss02 has marker copies and no configuration of its own, so the table combines it and the combinations hold it alone and beside every other set; ss07 and ss08, which no letter has copies for, are in none."""
        mini = mini_spec()
        combined = conform.combined_configs(mini)
        assert "ss02" in conform.table_sets(mini) and not {"ss07", "ss08"} & set(conform.table_sets(mini))
        assert combined[0] == "ss02" and "ss02+ss03+ss04+ss05" in combined
        assert not any({"ss07", "ss08"} & conform.features_for_config(config) for config in combined)

    def test_the_settlement_sets_are_the_ones_the_font_gives_marker_copies(self, live):
        """The registry's sets without an `overlay:` are the sets some letter has a marker copy for (`model.relevant_marker_features`), which is how the font tells one combination from another, and each renames a letter and confines its records to it, so each gives a combination a group. ss03 and ss05 rename one letter, so a combination of the two and another set asks for two letters."""
        from engine.pipeline.model import relevant_marker_features

        marked = {feature for name in live.runes for feature in relevant_marker_features(live, name)}
        assert set(_settlement_sets(live)) == marked
        for config in conform.combined_configs(live):
            groups = conform.combined_groups(live, config)
            assert set(groups) == {
                conform.renamed_runes(live, feature) for feature in conform.features_for_config(config)
            }
        assert len(conform.combined_groups(live, "ss03+ss04+ss05")) == 2

    def test_the_table_combines_the_settlement_sets_and_reports_every_configuration(self, live):
        assert conform.table_sets(live) == _settlement_sets(live)
        assert conform.reported_configs(conform.table_sets(live)) == conform.SETTLEMENT_CONFIGS

    def test_a_narrowed_alphabet_reports_only_the_configurations_of_the_sets_its_letters_have(self, live):
        """A build over some of the letters, as `AMS_RUNES` asks for, combines only the sets those letters have marker copies for, as the kernel's table does, so the chain's request names no configuration of another set."""
        dropped = {"ss04", "ss07"}
        runes = {
            name: rune
            for name, rune in live.runes.items()
            if not dropped & set(live.marker_features.get(name, ()))
        }
        narrowed = dataclasses.replace(live, runes=runes)
        assert not dropped & set(conform.table_sets(narrowed))
        reported = conform.reported_configs(conform.table_sets(narrowed))
        assert "default" in reported and not any(
            dropped & conform.features_for_config(config) for config in reported
        )
        assert reported == tuple(
            config
            for config in conform.SETTLEMENT_CONFIGS
            if not dropped & conform.features_for_config(config)
        )
        assert conform.reported_configs(()) == ("default",)

    def test_the_sweeps_cover_them(self, live):
        """The sweeps cover every combination and each cosmetic set beside every settlement set, after the acceptance configurations, and each combination has its triggers."""
        combined = conform.combined_configs(live)
        assert conform.swept_configs(live) == (
            *conform.ACCEPTANCE_CONFIGS,
            "+".join(sorted({*_settlement_sets(live), "ss06"})),
            *combined,
        )
        assert set(conform.combined_triggers(live)) == set(combined)
