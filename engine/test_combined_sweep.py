"""Tests of the sweeps over the combinations of stylistic sets no settlement configuration holds (`conform.combined_configs`): whole gate:conform sweeps by the real program over fonts of the mini alphabet, and the counts of the texts each combination needs against every text spelled. The roster itself is engine/test_conform.py's, the driver's units and counts are also held by the sweep package's own tests (engine/sweep-blood/sweep_request_tests.blood), and the deep sweep's plan by engine/test_deep_sweep.py."""

import itertools
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.fixtures import chain_runs, compile_runs, drawn_glyphs, sweep_runs, table_runs
from engine.pipeline import conform, kernel_io
from engine.pipeline.labels import spec_alphabet
from engine.test_emission import edit_head
from engine.test_kern_inventory import write_tables
from engine.test_sweep_boundary import _redrawn, build_mini_spec
from engine.test_sweep_boundary import one_driver as one_driver
from engine.tools import skip_keys, sweep_run_exec

STAMP = "combined-sweep"
MAX_LENGTH = 3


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
    """A build of the mini alphabet, without a kern lookup: the font and the table the facts are written over, under `directory`, and the spec with ss06's redrawing (`_redrawn`). With `short`, the font ships the table without the rules only a combination of ss04 and one of ·Tea's sets reaches (`_short`)."""
    spec = build_mini_spec()
    kernel = directory / "kernel"
    tables, _digest = table_runs.build_tables(spec, kernel, inputs=STAMP)
    spec = _redrawn(spec, drawn_glyphs.mint_cell_glyphs(spec, tables[0]))
    if short:
        edit_head(kernel, _short)
    emission = chain_runs.emission(spec, kernel, inputs=STAMP)
    out = directory / "build"
    out.mkdir()
    compile_runs.build_font(emission.glyphs, emission.code(kern=False), out / sweep_run_exec.FONT_NAME)
    write_tables(out, tables, STAMP)
    return SimpleNamespace(spec=spec, out=out)


@pytest.fixture(scope="module")
def short(tmp_path_factory) -> SimpleNamespace:
    """The mini alphabet's font of the one table without the rules only a combination of ss04 and one of ·Tea's sets reaches."""
    return build(tmp_path_factory.mktemp("short"), short=True)


@pytest.fixture(scope="module")
def every(tmp_path_factory) -> SimpleNamespace:
    """The mini alphabet's font of the one table."""
    return build(tmp_path_factory.mktemp("every"))


def swept(built: SimpleNamespace) -> sweep_run_exec.Answer:
    """gate:conform's sweep over `built`, for a test that holds `one_driver`."""
    return sweep_runs.conform_sweep(built.spec, built.out, MAX_LENGTH, 4, STAMP, None)


def diverging(answer: sweep_run_exec.Answer) -> dict[str, dict[str, int]]:
    """The configurations an answer counts divergences under, with the divergences by kind."""
    return {
        result["config"]: result["divergences_by_kind"]
        for result in answer.results
        if result["divergences_by_kind"]
    }


@pytest.mark.usefixtures("one_driver")
class TestTheConformSweep:
    """gate:conform's sweep over the two fonts, each unit a `sweep-font` process of the driver's."""

    def test_the_combinations_fail_a_font_without_the_rules_only_they_reach(self, short):
        """·Tea and ·It are the mini letters the sets rename, ·Tea under ss02, ss03 and ss05 and ·It under ss04. No settlement configuration turns on ss04 beside one of ·Tea's sets, so without the table's rules for those copies together the font shapes `·Tea·It` otherwise than the kernel settles it under every combination that does. The sweep reports those combinations and ss06 beside every settlement set, and nothing under any other configuration."""
        answer = swept(short)
        assert not answer.passed
        both = {config for config in answer.sequences_by_config if with_it_and_tea(short.spec, config)}
        found = diverging(answer)
        assert set(found) == both and "ss03+ss04" in both and "ss02+ss03+ss04+ss05+ss06" in both
        assert all(set(kinds) == {"name"} for kinds in found.values())
        first, *_ = next(result for result in answer.results if result["config"] == "ss03+ss04")["exemplars"]
        assert (first["text"], first["got"]) == ("\ue652\ue670", "qsTea.full")

    def test_the_combinations_pass_the_font_of_the_one_table(self, every):
        """The sweep passes the font of the whole table under every configuration, and each combination shapes exactly the texts that hold a letter of each of its groups."""
        answer = swept(every)
        assert answer.passed and diverging(answer) == {}
        assert list(answer.sequences_by_config) == list(conform.swept_configs(every.spec))
        assert answer.sequences_by_config["ss03+ss04"] == 2 + (12**3 - 2 * 11**3 + 10**3)

    def test_the_texts_a_combination_skips_hold_no_divergence_of_its_own(self, short, monkeypatch):
        """Given no trigger group, each combination shapes every text, and finds the divergences it finds over the texts that need it and no more: a text without a letter of one of its sets shapes and settles as a smaller subset's units compare it."""
        needed = swept(short)
        monkeypatch.setattr(conform, "combined_groups", lambda spec, config: ())
        whole = swept(short)
        assert diverging(whole) == diverging(needed)
        assert whole.sequences_by_config["ss03+ss04"] == whole.sequences_by_config["default"]
        assert needed.sequences_by_config["ss03+ss04"] < whole.sequences_by_config["ss03+ss04"]


def test_every_combinations_texts_are_the_ones_spelling_every_text_finds():
    """`sweep_run_exec.expected_texts` counts for each combination, at each maximum length to `CONFORM_MAX_LENGTH_DEFAULT`, the texts of the mini alphabet that hold a letter of each of its groups, as spelling every text does, and past `conform.COMBINED_MAX_LENGTH` no more than at it; a combination of sets that rename one letter between them needs one letter, not two."""
    spec = build_mini_spec()
    alphabet = spec_alphabet(spec)
    triggers = conform.combined_triggers(spec)
    assert set(triggers) == set(conform.combined_configs(spec))
    assert triggers["ss03+ss04+ss05"] == triggers["ss03+ss04"] == (frozenset("\ue652"), frozenset("\ue670"))
    assert triggers["ss02+ss03"] == (frozenset("\ue652"),)
    spelled = dict.fromkeys(triggers, 0)
    for longest in range(1, skip_keys.CONFORM_MAX_LENGTH_DEFAULT + 1):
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
def test_both_drivers_plan_one_unit_a_combination_and_count_its_texts_as_this_side_does(tmp_path):
    """Over the mini alphabet the driver cuts one unit for each combination and one for ss06 beside every settlement set, for gate:conform's request and the deep sweep's alike, and counts for each configuration the texts `expected_texts` counts, the combinations no longer than `conform.COMBINED_MAX_LENGTH`."""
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
        assert len(planned["units"]) == sweep_runs.expected_units(spec)
        for config in (*conform.combined_configs(spec), *conform.cosmetic_combined_configs(spec)):
            (unit,) = [unit for unit in planned["units"] if unit["config"] == config]
            assert unit["last"] is None and unit["texts"] == planned["config_texts"][config]


def test_a_set_whose_record_reaches_past_its_letters_gives_no_group(monkeypatch):
    """A record of ss04's, or of ss02's, that names no letter its set renames can fire in a text without ·It, so a combination holding ss04 must shape the texts without ·It too: ss04 gives no group, ·Tea's sets still give theirs, and a combination of such sets alone is given no trigger and shapes every text."""
    spec = build_mini_spec()
    monkeypatch.setattr(
        conform,
        "unconfined_feature_records",
        lambda spec, config: ("qsFee.yaml:policy.extend[0]",) if config in ("ss02", "ss04") else (),
    )
    assert conform.combined_groups(spec, "ss03+ss04") == (frozenset({"qsTea"}),)
    triggers = conform.combined_triggers(spec)
    assert "ss02+ss04" not in triggers and triggers["ss03+ss04"] == (frozenset("\ue652"),)
    counted = sweep_run_exec.expected_texts(spec, 3, triggers)
    assert counted["ss02+ss04"] == counted["default"]


def test_the_expected_settlement_is_the_specs_own():
    """The request lists each combination with its own features as the features it settles under, and the spec its units settle over is the dump of the spec the sweep was given, the same file its settlement configurations read."""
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
