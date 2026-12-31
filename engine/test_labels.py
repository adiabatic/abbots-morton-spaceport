"""Tests for the configurations of labels.py, which the registry's sets partition, which the program states as they do, and which with the combinations of the sets that none of them names are every subset of the sets the table combines; and for a spec's alphabet (`spec_dumps.spec_alphabet`)."""

import dataclasses
import itertools
import re
from pathlib import Path

import pytest

from engine.fixtures import spec_dumps, spec_facts
from engine.pipeline import labels
from engine.pipeline.fixtures import mini_spec

REPO_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def spec():
    return mini_spec()


class TestAlphabet:
    def test_twelve_symbols(self, spec):
        alphabet = spec_dumps.spec_alphabet(spec)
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
        assert labels.features_for_config("default") == frozenset()
        assert labels.features_for_config("ss02+ss03") == frozenset({"ss02", "ss03"})


class TestIsolatedOverlay:
    """`OVERLAY_CONFIGS` is exactly the acceptance configurations whose features activate an `overlay: isolated` taste set, `COSMETIC_CONFIGS` exactly the rest that hold an `overlay: cosmetic` set, and `SETTLEMENT_CONFIGS` the others. For an overlay configuration the conformance sweep takes everything from the registry and the font's `hmtx`, and never calls the kernel; a cosmetic configuration settles as its settlement configuration does. The live registry knows every acceptance configuration's features."""

    def test_the_rosters_partition_the_acceptance_set_by_the_registry(self, spec):
        from engine.pipeline.model import cosmetic_features
        from engine.pipeline.spec_load import load_default_spec

        assert (
            labels.SETTLEMENT_CONFIGS + labels.OVERLAY_CONFIGS + labels.COSMETIC_CONFIGS
            == labels.ACCEPTANCE_CONFIGS
        )
        assert not set(labels.SETTLEMENT_CONFIGS) & set(labels.OVERLAY_CONFIGS)
        for registry_spec in (spec, load_default_spec()):
            overlays = tuple(
                config
                for config in labels.ACCEPTANCE_CONFIGS
                if spec_facts.isolated_overlay_active(registry_spec, labels.features_for_config(config))
            )
            assert overlays == labels.OVERLAY_CONFIGS
        live = load_default_spec()
        for config in labels.ACCEPTANCE_CONFIGS:
            assert labels.features_for_config(config) <= set(live.registry.features), config
        cosmetic = tuple(
            config
            for config in labels.ACCEPTANCE_CONFIGS
            if labels.features_for_config(config) & cosmetic_features(live)
            and not spec_facts.isolated_overlay_active(live, labels.features_for_config(config))
        )
        assert cosmetic == labels.COSMETIC_CONFIGS


def _every_subset(spec) -> set[frozenset[str]]:
    """Every subset of the sets `spec`'s table combines, the empty one included."""
    sets = spec_facts.table_sets(spec)
    return {
        frozenset(subset) for size in range(len(sets) + 1) for subset in itertools.combinations(sets, size)
    }


def _named(spec) -> list[frozenset[str]]:
    """The sets of each configuration a report names under `spec`'s table and each combination, in order."""
    configs = (*labels.reported_configs(spec_facts.table_sets(spec)), *spec_facts.combined_configs(spec))
    return [labels.features_for_config(config) for config in configs]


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
        assert spec_facts.combined_configs(live) == (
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
        combined = spec_facts.combined_configs(mini)
        assert "ss02" in spec_facts.table_sets(mini) and not {"ss07", "ss08"} & set(
            spec_facts.table_sets(mini)
        )
        assert combined[0] == "ss02" and "ss02+ss03+ss04+ss05" in combined
        assert not any({"ss07", "ss08"} & labels.features_for_config(config) for config in combined)

    def test_the_settlement_sets_are_the_ones_the_font_gives_marker_copies(self, live):
        """The registry's sets without an `overlay:` are the sets some letter has a marker copy for (`model.relevant_marker_features`), which is how the font tells one combination from another."""
        from engine.pipeline.model import relevant_marker_features

        marked = {feature for name in live.runes for feature in relevant_marker_features(live, name)}
        assert set(_settlement_sets(live)) == marked

    def test_the_table_combines_the_settlement_sets_and_reports_every_configuration(self, live):
        assert spec_facts.table_sets(live) == _settlement_sets(live)
        assert labels.reported_configs(spec_facts.table_sets(live)) == labels.SETTLEMENT_CONFIGS

    def test_a_narrowed_alphabet_reports_only_the_configurations_of_the_sets_its_letters_have(self, live):
        """A build over some of the letters, as `AMS_RUNES` asks for, combines only the sets those letters have marker copies for, as the kernel's table does, so the chain's request names no configuration of another set."""
        dropped = {"ss04", "ss07"}
        runes = {
            name: rune
            for name, rune in live.runes.items()
            if not dropped & set(live.marker_features.get(name, ()))
        }
        narrowed = dataclasses.replace(live, runes=runes)
        assert not dropped & set(spec_facts.table_sets(narrowed))
        reported = labels.reported_configs(spec_facts.table_sets(narrowed))
        assert "default" in reported and not any(
            dropped & labels.features_for_config(config) for config in reported
        )
        assert reported == tuple(
            config for config in labels.SETTLEMENT_CONFIGS if not dropped & labels.features_for_config(config)
        )
        assert labels.reported_configs(()) == ("default",)


def test_the_program_states_the_same_configurations():
    """What the program names in the kern table and the inventory and sweeps, in `engine/build-blood/build_inputs.blood`, is what the Python that reads them takes them for."""
    source = (REPO_ROOT / "engine" / "build-blood" / "build_inputs.blood").read_text()

    def strings(name: str) -> tuple[str, ...]:
        (found,) = re.findall(rf"^pub const {name}: [^=]+= (.+)$", source, re.M)
        return tuple(re.findall(r'"([^"]*)"', found))

    assert strings("SETTLEMENT_CONFIGS") == labels.SETTLEMENT_CONFIGS
    assert strings("OVERLAY_CONFIG") == labels.OVERLAY_CONFIGS
    assert strings("COSMETIC_CONFIGS") == labels.COSMETIC_CONFIGS
