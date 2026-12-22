"""Tests of the sweeps over the combinations of stylistic sets no settlement configuration holds (`conform.combined_configs`), with `conform.COMBINED_CONFIGS_SWEPT` on: whole gate:conform sweeps in the binaries over fonts of the mini alphabet, and the counts of the texts each combination needs against every text spelled. The roster itself is engine/test_conform.py's, the driver's units and counts are also held by the unit tests of engine/sweep-rs/src/sweep_run.rs, and the deep sweep's plan by engine/test_deep_sweep.py."""

import itertools
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.pipeline import (
    compile_exec,
    conform,
    emit_gpos,
    emit_gsub,
    every_set,
    fixtures,
    glyph_chain_exec,
    kernel_exec,
    kernel_io,
    minting,
    table,
)
from engine.pipeline.labels import spec_alphabet
from engine.test_kern_inventory import write_tables
from engine.test_sweep_boundary import _redrawn, build_mini_spec
from engine.test_sweep_boundary import one_driver as one_driver
from engine.tools import sweep_run_exec

STAMP = "combined-sweep"
MAX_LENGTH = 3


def tables_together(spec, configs, directory: Path) -> dict[str, tuple]:
    """`configs`' decision and join tables, built in one crate process so that each table takes in the windows the others would answer wrongly in one shipped lookup (`engine/kernel-rs/src/crossconfig.rs`), as a build's are."""
    kernel_exec.ensure_built()
    kernel_exec.build_table_files(
        kernel_io.spec_bytes(spec),
        directory,
        list(configs),
        inputs=STAMP,
        threads=2,
        symbols=len(spec_alphabet(spec)),
    )
    built = {}
    for config in configs:
        with kernel_exec.windows_payload(directory, config).open("rt", encoding="utf-8") as handle:
            _stamp, decision = table.read_windows(handle)
        built[config] = (decision, table.read_join_tsv(directory / f"joins-{config}.tsv"))
    return built


def build(spec, configs, directory: Path) -> SimpleNamespace:
    """A build of the mini alphabet whose one settlement lookup is folded from `configs`' tables, without a kern lookup: the font and the settlement configurations' tables the facts are written over, under `directory`, and the spec with ss06's redrawing (`_redrawn`)."""
    tables = tables_together(spec, configs, directory / "kernel")
    cells = minting.mint_cell_glyphs(spec, tables)
    spec = _redrawn(spec, cells)
    bare, copies, ss10_copies = minting.mint_raw_glyphs(spec)
    cosmetic, substitutions = fixtures.mint_cosmetic_glyphs(spec, cells)
    glyphs = {**cells, **bare, **copies, **cosmetic}
    plan = emit_gsub.emit_gsub(
        spec,
        tables,
        glyphs={**cells, **bare},
        ss10_copies=ss10_copies,
        cosmetic_substitutions=substitutions,
    )
    fea = plan.fea_text + "\n" + emit_gpos.emit_gpos(glyphs, spec=spec)
    out = directory / "build"
    out.mkdir()
    compile_exec.build_font(
        {**glyphs, **glyph_chain_exec.namer_dot_glyphs()}, fea, out / sweep_run_exec.FONT_NAME
    )
    write_tables(out, {config: tables[config] for config in conform.SETTLEMENT_CONFIGS}, STAMP)
    return SimpleNamespace(spec=spec, out=out)


@pytest.fixture(scope="module")
def six(tmp_path_factory) -> SimpleNamespace:
    """The mini alphabet's font folded from the settlement configurations' tables alone."""
    return build(build_mini_spec(), conform.SETTLEMENT_CONFIGS, tmp_path_factory.mktemp("six"))


@pytest.fixture(scope="module")
def every(tmp_path_factory) -> SimpleNamespace:
    """The mini alphabet's font folded from the settlement configurations' tables and each combination's own."""
    spec = build_mini_spec()
    configs = (*conform.SETTLEMENT_CONFIGS, *conform.combined_configs(spec))
    return build(spec, configs, tmp_path_factory.mktemp("every"))


def swept(built: SimpleNamespace) -> sweep_run_exec.Answer:
    """gate:conform's sweep over `built`, for a test that holds `one_driver`."""
    return sweep_run_exec.conform_sweep(built.spec, built.out, MAX_LENGTH, 4, STAMP, None, say=None)


def diverging(answer: sweep_run_exec.Answer) -> dict[str, dict[str, int]]:
    """The configurations an answer counts divergences under, with the divergences by kind."""
    return {
        result["config"]: result["divergences_by_kind"]
        for result in answer.results
        if result["divergences_by_kind"]
    }


@pytest.fixture
def configurations_alone(monkeypatch):
    """A build that makes the settlement configurations' tables and not `every-set`, whatever `every_set.ASKED` is."""
    monkeypatch.setattr(every_set, "ASKED", False)


@pytest.mark.usefixtures("one_driver", "configurations_alone")
class TestTheConformSweep:
    """gate:conform's sweep over the two fonts, each unit a `sweep-font` process of the driver's."""

    def test_the_combinations_fail_a_font_folded_from_the_settlement_configurations_alone(
        self, six, monkeypatch
    ):
        """·Tea and ·It are the mini letters the sets rename, ·Tea under ss03 and ss05 and ·It under ss04. No settlement configuration turns on ss04 beside one of ·Tea's sets, so a lookup folded from their tables has no rule for those copies together and leaves `·Tea·It` unjoined under every combination that does, where the kernel joins it. The sweep reports those combinations and ss06 beside every settlement set, and nothing under any other configuration."""
        monkeypatch.setattr(conform, "COMBINED_CONFIGS_SWEPT", True)
        answer = swept(six)
        assert not answer.passed
        both = {
            config
            for config in answer.sequences_by_config
            if "ss04" in config and ("ss03" in config or "ss05" in config)
        }
        found = diverging(answer)
        assert set(found) == both and "ss03+ss04" in both and "ss03+ss04+ss05+ss06+ss07" in both
        assert all(set(kinds) == {"name"} for kinds in found.values())
        first, *_ = next(result for result in answer.results if result["config"] == "ss03+ss04")["exemplars"]
        assert (first["text"], first["got"]) == ("\ue652\ue670", "qsTea.full")

    def test_the_combinations_pass_a_font_folded_from_their_own_tables_too(self, every, monkeypatch):
        """With each combination's own table in the fold the same sweep passes under every configuration, and each combination shapes exactly the texts that hold a letter of each of its groups."""
        monkeypatch.setattr(conform, "COMBINED_CONFIGS_SWEPT", True)
        answer = swept(every)
        assert answer.passed and diverging(answer) == {}
        assert list(answer.sequences_by_config) == list(conform.swept_configs(every.spec))
        assert answer.sequences_by_config["ss03+ss04"] == 2 + (12**3 - 2 * 11**3 + 10**3)

    def test_the_texts_a_combination_skips_hold_no_divergence_of_its_own(self, six, monkeypatch):
        """Given no trigger group, each combination shapes every text, and finds the divergences it finds over the texts that need it and no more: a text without a letter of one of its sets shapes and settles as a smaller subset's units compare it."""
        monkeypatch.setattr(conform, "COMBINED_CONFIGS_SWEPT", True)
        needed = swept(six)
        monkeypatch.setattr(conform, "combined_groups", lambda spec, config: ())
        whole = swept(six)
        assert diverging(whole) == diverging(needed)
        assert whole.sequences_by_config["ss03+ss04"] == whole.sequences_by_config["default"]
        assert needed.sequences_by_config["ss03+ss04"] < whole.sequences_by_config["ss03+ss04"]

    def test_with_the_switch_off_the_sweep_covers_the_acceptance_configurations_alone(self, six, monkeypatch):
        """With the switch off the font folded from the settlement configurations alone passes, no combination among the answer's configurations."""
        monkeypatch.setattr(conform, "COMBINED_CONFIGS_SWEPT", False)
        answer = swept(six)
        assert answer.passed
        assert tuple(answer.sequences_by_config) == conform.ACCEPTANCE_CONFIGS
        assert answer.units == 3 + 6 * len(spec_alphabet(six.spec))


def test_every_combinations_texts_are_the_ones_spelling_every_text_finds(monkeypatch):
    """`sweep_run_exec.expected_texts` counts for each combination, at each maximum length to `SWEEP_MAX_LENGTH`, the texts of the mini alphabet that hold a letter of each of its groups, as spelling every text does, and past `conform.COMBINED_MAX_LENGTH` no more than at it; a combination of sets that rename one letter between them needs one letter, not two."""
    monkeypatch.setattr(conform, "COMBINED_CONFIGS_SWEPT", True)
    spec = build_mini_spec()
    alphabet = spec_alphabet(spec)
    triggers = conform.combined_triggers(spec)
    assert set(triggers) == set(conform.combined_configs(spec))
    assert triggers["ss03+ss04+ss05"] == triggers["ss03+ss04"] == (frozenset("\ue652"), frozenset("\ue670"))
    assert triggers["ss03+ss07"] == (frozenset("\ue652"),)
    spelled = dict.fromkeys(triggers, 0)
    for longest in range(1, conform.SWEEP_MAX_LENGTH + 1):
        for text in itertools.product(alphabet, repeat=longest):
            held = frozenset(text)
            for config, groups in triggers.items():
                spelled[config] += all(held & group for group in groups)
        counted = sweep_run_exec.expected_texts(spec, longest, triggers)
        assert {config: counted[config] for config in triggers} == spelled
    deepest = sweep_run_exec.expected_texts(spec, conform.COMBINED_MAX_LENGTH, triggers)
    deeper = sweep_run_exec.expected_texts(spec, conform.COMBINED_MAX_LENGTH + 1, triggers)
    assert all(deeper[config] == deepest[config] > spelled[config] for config in triggers)
    assert deeper["default"] > deepest["default"]


@pytest.mark.parametrize(
    "groups",
    [(), ("a",), ("a", "b"), ("ab", "bc"), ("a", "b", "cd"), ("ab", "abc", "e"), ("a", "z")],
    ids="-".join,
)
def test_the_texts_that_hold_a_letter_of_each_group_are_counted_as_spelling_them_counts(groups):
    """`sweep_run_exec.texts_holding` agrees with spelling every text for groups that share letters, hold one another, or hold a letter the alphabet does not."""
    letters = [frozenset(group) for group in groups]
    for length in range(1, 6):
        spelled = sum(
            all(group & frozenset(text) for group in letters)
            for text in itertools.product("abcde", repeat=length)
        )
        assert sweep_run_exec.texts_holding("abcde", letters, length) == spelled


@pytest.mark.usefixtures("one_driver")
def test_both_drivers_plan_one_unit_a_combination_and_count_its_texts_as_this_side_does(
    monkeypatch, tmp_path
):
    """Over the mini alphabet the driver cuts one unit for each combination and one for ss06 beside every settlement set, for gate:conform's request and the deep sweep's alike, and counts for each configuration the texts `expected_texts` counts, the combinations no longer than `conform.COMBINED_MAX_LENGTH`."""
    monkeypatch.setattr(conform, "COMBINED_CONFIGS_SWEPT", True)
    spec = build_mini_spec()
    triggers = conform.combined_triggers(spec)
    facts = tmp_path / "facts.json"
    points = ", ".join(str(ord(symbol)) for symbol in spec_alphabet(spec))
    facts.write_text(f'{{"format": "ams-sweep-facts/2", "alphabet": [{points}]}}')
    for driver, longest in (("conform", 4), ("deep", 6)):
        request = sweep_run_exec.request_document(
            spec,
            facts,
            tmp_path / "font.otf",
            tmp_path / "summary.json",
            driver=driver,
            jobs=1,
            texts=sweep_run_exec.exhaustive_texts(longest, triggers),
        )
        planned = sweep_run_exec.plan(request)
        assert planned["config_texts"] == sweep_run_exec.expected_texts(spec, longest, triggers)
        assert len(planned["units"]) == sweep_run_exec.expected_units(spec)
        for config in (*conform.combined_configs(spec), *conform.cosmetic_combined_configs(spec)):
            (unit,) = [unit for unit in planned["units"] if unit["config"] == config]
            assert unit["last"] is None and unit["texts"] == planned["config_texts"][config]


def test_a_set_whose_record_reaches_past_its_letters_gives_no_group(monkeypatch):
    """A record of ss04's that names no letter ss04 renames can fire in a text without ·It, so a combination holding ss04 must shape the texts without ·It too: ss04 gives no group, ·Tea's sets still give theirs, and a combination of such sets alone is given no trigger and shapes every text."""
    monkeypatch.setattr(conform, "COMBINED_CONFIGS_SWEPT", True)
    spec = build_mini_spec()
    monkeypatch.setattr(
        conform,
        "unconfined_feature_records",
        lambda spec, config: ("qsFee.yaml:policy.extend[0]",) if config in ("ss04", "ss07") else (),
    )
    assert conform.combined_groups(spec, "ss03+ss04") == (frozenset({"qsTea"}),)
    triggers = conform.combined_triggers(spec)
    assert "ss04+ss07" not in triggers and triggers["ss03+ss04"] == (frozenset("\ue652"),)
    counted = sweep_run_exec.expected_texts(spec, 3, triggers)
    assert counted["ss04+ss07"] == counted["default"]


def test_the_expected_settlement_is_the_specs_own(monkeypatch):
    """The request lists each combination with its own features as the features it settles under, and the spec its units settle over is the dump of the spec the sweep was given, the same file its settlement configurations read."""
    monkeypatch.setattr(conform, "COMBINED_CONFIGS_SWEPT", True)
    spec = build_mini_spec()
    entries = {entry["name"]: entry for entry in sweep_run_exec.config_entries(spec)}
    for config in conform.combined_configs(spec):
        assert entries[config] == {
            "name": config,
            "roster": "combined",
            "features": config.split("+"),
            "settle_features": config.split("+"),
            "cosmetic": False,
            "overlay": False,
        }
    request = sweep_run_exec.request_document(
        spec,
        Path("facts.json"),
        Path("font.otf"),
        Path("summary.json"),
        driver="conform",
        jobs=1,
        texts=sweep_run_exec.exhaustive_texts(3),
    )
    assert Path(request["spec"]).read_bytes() == kernel_io.spec_bytes(spec)
    assert request["combined_max_length"] == conform.COMBINED_MAX_LENGTH
