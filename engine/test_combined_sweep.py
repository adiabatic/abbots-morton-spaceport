"""Tests of the sweep's units over the combinations of stylistic sets that no settlement configuration holds (`spec_facts.combined_configs`): real `sweep-font` units over fonts of the mini alphabet, the texts each combination leaves out among them. Which combinations a sweep takes and over which texts is the build package's (`engine/build-blood/conform_gate_tests.blood`), and how the driver cuts and counts them the sweep package's (`engine/sweep-blood/sweep_request_tests.blood`)."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.fixtures import chain_runs, compile_runs, drawn_glyphs, spec_facts, sweep_facts, table_runs
from engine.pipeline import kernel_io, labels
from engine.test_emission import edit_head
from engine.test_kern_inventory import write_tables
from engine.test_sweep_boundary import _redrawn, build_mini_spec
from engine.test_sweep_boundary import one_driver as one_driver
from engine.tools import ams_program

STAMP = "combined-sweep"
MAX_LENGTH = 3
# The mini letters the sets rename: ·Tea under ss02, ss03 and ss05, and ·It under ss04.
TEA, IT = "U+E652", "U+E670"


def with_it_and_tea(spec, config: str) -> bool:
    """Whether a configuration turns one of ·It's sets on beside one of ·Tea's, which no settlement configuration does: the combinations whose ·Tea copy meets ·It's copy."""
    sets = set(config.split("+"))
    return bool(sets & set(spec.marker_features["qsIt"])) and bool(sets & set(spec.marker_features["qsTea"]))


def _short(head: dict) -> None:
    """Take ·It's copies out of the lookahead of each rule for a copy of ·Tea, so the table has no rule for the two copies together, and leave out a rule with nothing else there, with its certificate and mask."""
    kept = []
    for at, rule in enumerate(head["rules"]):
        if rule[0].startswith("qsTea@") and rule[2] and any(label.startswith("qsIt@") for label in rule[2]):
            rule[2] = [label for label in rule[2] if not label.startswith("qsIt@")]
            if not rule[2]:
                continue
        kept.append(at)
    for key in ("rules", "certificates"):
        if key in head:
            head[key] = [head[key][at] for at in kept]
    head["combinations"]["rules"] = [head["combinations"]["rules"][at] for at in kept]


def build(directory: Path, *, short: bool = False) -> SimpleNamespace:
    """A build of the mini alphabet, without a kern lookup: its font, the facts a unit reads for it and the spec's dump, under `directory`, and the spec with ss06's redrawing (`_redrawn`). With `short`, the font ships the table without the rules only a combination of ss04 and one of ·Tea's sets reaches (`_short`)."""
    spec = build_mini_spec()
    kernel = directory / "kernel"
    tables, _digest = table_runs.build_tables(spec, kernel, inputs=STAMP)
    spec = _redrawn(spec, drawn_glyphs.mint_cell_glyphs(spec, tables[0]))
    if short:
        edit_head(kernel, _short)
    emission = chain_runs.emission(spec, kernel, inputs=STAMP)
    font = directory / "Senior-Regular.otf"
    compile_runs.build_font(emission.glyphs, emission.code(kern=False), font)
    write_tables(directory / "tables", tables, STAMP)
    facts = sweep_facts.sweep_facts(directory / "facts.json", font, spec, directory / "tables", STAMP, None)
    dump = directory / "spec.json"
    kernel_io.write_spec(spec, dump)
    return SimpleNamespace(spec=spec, font=font, facts=facts, dump=dump)


@pytest.fixture(scope="module")
def short(tmp_path_factory) -> SimpleNamespace:
    """The mini alphabet's font of the one table without the rules only a combination of ss04 and one of ·Tea's sets reaches."""
    return build(tmp_path_factory.mktemp("short"), short=True)


@pytest.fixture(scope="module")
def every(tmp_path_factory) -> SimpleNamespace:
    """The mini alphabet's font of the one table."""
    return build(tmp_path_factory.mktemp("every"))


def unit(built: SimpleNamespace, config: str, groups: tuple[str, ...] = ()) -> dict:
    """The answer of the unit that sweeps every text of up to `MAX_LENGTH` symbols under a combination, or those that hold a letter of each of `groups`."""
    features = "" if config == "default" else config.replace("+", ",")
    settled = ",".join(sorted(set(features.split(",")) - {"ss06", ""}))
    flags = [f"--max-length={MAX_LENGTH}", f"--config={config}"]
    flags += [f"--features={features}"] if features else []
    flags += [f"--settle-features={settled}"] if settled else []
    flags += [f"--triggers={letters}" for letters in groups]
    return json.loads(
        ams_program.output(
            "sweep", ["sweep-font", str(built.dump), str(built.facts), str(built.font), *flags]
        )
    )


def groups_of(spec, config: str) -> tuple[str, ...]:
    """The letters a text needs under a combination: one that its ·Tea sets rename and one that ss04 does."""
    sets = set(config.split("+"))
    named = ((TEA, spec.marker_features["qsTea"]), (IT, spec.marker_features["qsIt"]))
    return tuple(letter for letter, own in named if sets & set(own))


@pytest.mark.usefixtures("one_driver")
class TestTheUnits:
    """Units over the two fonts, each a `sweep-font` process."""

    def test_the_combinations_fail_a_font_without_the_rules_only_they_reach(self, short):
        """No settlement configuration turns on ss04 beside one of ·Tea's sets, so without the table's rules for those copies together the font shapes `·Tea·It` otherwise than the kernel settles it under every combination that does. The units report those combinations and ss06 beside every settlement set, and nothing under any other configuration."""
        cosmetic = "+".join((*spec_facts.table_sets(short.spec), "ss06"))
        configs = [*labels.reported_configs(spec_facts.table_sets(short.spec)), cosmetic]
        configs += spec_facts.combined_configs(short.spec)
        answers = {config: unit(short, config) for config in configs}
        found = {config for config, answer in answers.items() if answer["divergences_by_kind"]}
        assert found == {config for config in configs if with_it_and_tea(short.spec, config)}
        assert "ss03+ss04" in found and "ss02+ss03+ss04+ss05+ss06" in found
        assert all(set(answers[config]["divergences_by_kind"]) == {"name"} for config in found)
        first, *_ = answers["ss03+ss04"]["exemplars"]
        assert (first["text"], first["got"]) == ("\ue652\ue670", "qsTea.full")

    def test_the_combinations_pass_the_font_of_the_one_table(self, every):
        """The units pass the font of the whole table under every combination, and each shapes exactly the texts that hold a letter of each of its groups."""
        for config in spec_facts.combined_configs(every.spec):
            groups = groups_of(every.spec, config)
            answer = unit(every, config, groups)
            assert answer["divergences_by_kind"] == {}, config
            one = sum(12**length - 11**length for length in range(1, MAX_LENGTH + 1))
            both = 2 + (12**3 - 2 * 11**3 + 10**3)
            assert answer["sequences"] == (one if len(groups) == 1 else both), config

    def test_the_texts_a_combination_skips_hold_no_divergence_of_its_own(self, short):
        """Over every text, each combination finds the divergences it finds over the texts that need it and no more: a text without a letter of one of its sets shapes and settles as a smaller subset's units compare it."""
        for config in spec_facts.combined_configs(short.spec):
            whole, needed = unit(short, config), unit(short, config, groups_of(short.spec, config))
            assert whole["divergences_by_kind"] == needed["divergences_by_kind"], config
            assert whole["sequences"] > needed["sequences"]
