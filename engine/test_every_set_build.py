"""A whole build that makes, checks and ships the table `every-set` (`ams-build run`, `engine/build-blood/run_build.blood`), over six letters of the rune files with the real kernel, asked for by the switch a build reads (`every_set.ASKED`): what it answers and writes, that it reuses the table, and that a build which does not ask for it afterward leaves what one over an empty directory does. The build package's own tests hold the refusals and what goes wrong, over a stand-in for the kernel, and engine/test_run_build_exec.py the request and the answers taken."""

import hashlib
import itertools
import json
from pathlib import Path
from typing import Any

import pytest

from engine.pipeline import (
    conform,
    every_set,
    model,
    run_build,
    run_build_exec,
    run_build_gates,
    spec_load,
    table,
    table_build_exec,
)
from engine.test_deep_sweep import _write_heads
from engine.tools import deep_replay, deep_sweep, sweep_binary, sweep_run_exec

LETTERS = ("qsAh", "qsIt", "qsOwe", "qsOy", "qsTea", "qsTea_qsOy")
# Letters whose table has rules that read a letter before and four after, the ones the targeted sweep takes, the three letters the sets change and a ligature of one among them.
DEEP_LETTERS = ("qsIt", "qsMay", "qsNo", "qsOwe", "qsOy", "qsTea", "qsTea_qsOy", "qsUtter")
CONFIGS = list(conform.SETTLEMENT_CONFIGS)
TABLES = [*CONFIGS, every_set.TABLE]
# Every combination of the four sets that is none of the configurations.
COMBINATIONS = [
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
]


@pytest.fixture(scope="module")
def spec():
    table_build_exec.ensure_built()
    return spec_load.narrowed(spec_load.load_default_spec(), LETTERS)


@pytest.fixture
def asked(monkeypatch):
    """Turns the switch on, and off again for a build that does not ask."""

    def turn(on: bool) -> None:
        monkeypatch.setattr(every_set, "ASKED", on)

    turn(True)
    return turn


def _request(spec, directory: Path, stamp: str) -> dict[str, Any]:
    directory.mkdir(exist_ok=True)
    return run_build.run_request(spec, directory, stamp, commit=None)


def _answer(request: dict[str, Any]) -> run_build_exec.Answer:
    return run_build_exec.run(request, say=lambda _line: None)


def _built(spec, directory: Path, stamp: str) -> tuple[run_build_exec.Answer, bool]:
    """The answer of a build that passes, its record settled, and whether it reused the tables."""
    request = _request(spec, directory, stamp)
    answer = _answer(request)
    assert answer.red is None, answer.red
    run_build._settle_table_reuse(directory, spec, request["tables"]["reuse"]["lines"], answer.pending)
    return answer, any("kernel_build_tables" in line and "reused=true" in line for line in answer.lines)


def test_a_build_ships_the_table_for_every_combination(spec, asked, tmp_path):
    directory = tmp_path / "build"
    answer, reused = _built(spec, directory, "run-1")
    assert not reused
    assert answer.summary is not None and answer.summary["every_set_rules"] > 0
    assert answer.summary["configs"] == CONFIGS
    assert list(answer.peaks["walks"]) == TABLES
    assert answer.peaks["combinations"]["walks"] > 0

    def summary(name: str) -> dict:
        return json.loads((directory / name).read_text())

    replay = summary("replay_summary.json")
    assert list(replay["configs"]) == CONFIGS
    assert list(replay["combinations"]) == COMBINATIONS
    # A text names a letter of each set, so the texts of four sets are few and not none.
    assert all(counts["texts"] > 0 for counts in replay["combinations"].values())
    for name in ("witness_summary.json", "emitted_order_summary.json"):
        assert sorted(summary(name)["configs"]) == sorted(TABLES)

    again, reused = _built(spec, directory, "run-2")
    assert reused and "combinations" not in again.peaks
    assert summary("replay_summary.json")["walked"] is False

    asked(False)
    without, reused = _built(spec, directory, "run-3")
    assert not reused and without.summary is not None and "every_set_rules" not in without.summary
    fresh = tmp_path / "fresh"
    _built(spec, fresh, "run-3")
    assert not [path.name for path in directory.iterdir() if every_set.TABLE in path.name]
    for name in ("Senior-Regular.otf", "Senior.fea"):
        assert (directory / name).read_bytes() == (fresh / name).read_bytes()


def test_a_pass_over_the_gates_alone_reads_the_table_for_every_combination(spec, asked, tmp_path):
    """The defect gates run again over the tables the build ran them over, so a pass refuses a build that is without that one, or with one of another stamp, and answers the defects the build answered."""
    directory = tmp_path / "build"
    answer, _reused = _built(spec, directory, "run-1")
    base = run_build_gates.gates_only_base(directory, "run-1")
    assert isinstance(base, run_build_gates.GatesOnlyBase), base
    assert list(base.tables) == CONFIGS
    chain = run_build.crate_glyph_chain(spec, directory, list(base.tables), "run-1").chain
    assert answer.summary is not None
    assert chain.summary == {key: answer.summary[key] for key in chain.summary}
    assert "every_set_rules" in chain.summary

    joins = directory / f"joins-{every_set.TABLE}.tsv"
    text = joins.read_text()
    joins.unlink()
    refused = run_build_gates.gates_only_base(directory, "run-1")
    assert isinstance(refused, str) and joins.name in refused
    joins.write_text(text)
    assert run_build.serialized_tables(directory, "run-1") is not None
    (directory / f"windows-{every_set.TABLE}.head.json.gz").unlink()
    assert run_build.serialized_tables(directory, "run-1") is None
    assert isinstance(run_build_gates.gates_only_base(directory, "run-1"), str)
    asked(False)
    assert run_build.serialized_tables(directory, "run-1") is not None


def test_a_build_that_goes_red_after_its_font_ships_nothing(spec, asked, tmp_path):
    """The font is made and read back while the last walk of the shipped order is still to find something, and the answer, which names no table as the one that ships, is taken for the red it is. The font stays, as it does after any late red, without the summary that would let a reader take it for a passing build's."""
    directory = tmp_path / "build"
    request = _request(spec, directory, "run-1")
    real = request["gates"]["kernel"]
    kernel = tmp_path / "kernel"
    kernel.write_text(f"""#!/bin/sh
case "$*" in
*--config={every_set.TABLE}*) echo "ams-kernel: a row" >&2; exit 3 ;;
esac
exec "{real}" "$@"
""")
    kernel.chmod(0o755)
    request = json.loads(json.dumps(request).replace(json.dumps(real), json.dumps(str(kernel))))
    request["tables"]["reuse"]["lines"]["binary"] = hashlib.sha256(kernel.read_bytes()).hexdigest()
    answer = _answer(request)
    assert answer.red is not None and answer.red.stage == "shipped_order", answer.red
    assert answer.red.finding and answer.red.message.endswith("ams-kernel: a row")
    assert answer.stages["glyph_chain"] == "passed"
    assert answer.summary is None and answer.pending is None
    assert (directory / "Senior-Regular.otf").exists()
    assert not (directory / "pipeline_summary.json").exists()


def _targeted_texts(spec, directory: Path) -> tuple[dict[str, list[str]], int]:
    """The texts the targeted mode is to shape under each combination, in the order a unit walks them, counted here from the rules of the head of `every-set` rather than read from the driver, and how many of those rules there are."""
    alphabet = list(conform.spec_alphabet(spec))
    rank = {symbol: at for at, symbol in enumerate(alphabet)}
    boundaries = {
        label: chr(spec.registry.boundary_tokens[name].codepoint)
        for name, label in (("space", "space"), ("zwnj", "uni200C"), ("namer-dot", "periodcentered"))
    }
    own = {rune: frozenset(model.relevant_marker_features(spec, rune)) for rune in spec.runes}

    def spelled(rune: str) -> str:
        parts = spec.runes[rune].sequence or (rune,) if rune in spec.runes else ()
        return "".join(chr(spec.runes[part].codepoint) for part in parts) or boundaries[rune]

    reads: dict[str, frozenset[str]] = {symbol: frozenset() for symbol in alphabet}
    for rune, sets in own.items():
        for symbol in spelled(rune):
            reads[symbol] |= sets

    def letters(labels, on: frozenset[str]) -> set[str]:
        """The spellings of the labels a text under `on` can hold: each letter with exactly its own sets of `on`."""
        found = set()
        for label in labels:
            rune, _, sets = label.partition("@")
            if frozenset(sets.split("_") if sets else ()) == on & own.get(rune, frozenset()):
                found.add(spelled(rune))
        return found

    _stamp, decision = table.read_windows_head(directory, every_set.TABLE)
    rules = [
        (rule, certificate)
        for rule, certificate in zip(decision.rules, decision.certificates, strict=True)
        if deep_sweep.targeted_rule(rule)
    ]
    texts = {}
    for config in deep_sweep.targeted_configs(spec):
        on = frozenset(conform.features_for_config(config))
        wanted = set()

        def needed(text: str, on: frozenset[str] = on) -> bool:
            return on <= frozenset[str]().union(*(reads[symbol] for symbol in text))

        for rule, certificate in rules:
            settled = {spelled(label.partition(".")[0]) for label in rule.backtrack or ()}
            slots = [(rule.input_glyph,), rule.look1, rule.look2, rule.look3, rule.look4]
            for parts in itertools.product(settled, *(letters(slot or (), on) for slot in slots)):
                context = "".join(parts)
                wanted.update(
                    text for text in ("", *alphabet) if needed(text + context) for text in [text + context]
                )
            tokens = [letters([token], on) for token in certificate]
            if all(tokens) and needed(whole := "".join(token.pop() for token in tokens)):
                wanted.add(whole)
        texts[config] = sorted(wanted, key=lambda text: (len(text), [rank[symbol] for symbol in text]))
    return texts, len(rules)


def test_the_targeted_sweep_shapes_the_table_s_own_rules_under_every_combination(
    asked, tmp_path, monkeypatch
):
    """Each combination shapes the texts of the rules its sets pick, and no text one of its sets changes nothing in. The font the table ships in passes, and the font folded from the configurations' tables, built over the same letters, fails under a combination it has no table for and under no configuration it has one for."""
    table_build_exec.ensure_built()
    spec = spec_load.narrowed(spec_load.load_default_spec(), DEEP_LETTERS)
    shipped, alone = tmp_path / "shipped", tmp_path / "alone"
    _built(spec, shipped, "run-1")
    texts, count = _targeted_texts(spec, shipped)
    asked(False)
    _built(spec, alone, "run-1")
    assert count and all(texts[config] for config in conform.SETTLEMENT_CONFIGS)

    def swept(directory: Path) -> sweep_run_exec.Answer:
        monkeypatch.setattr(run_build, "OUT_DIR", directory)
        asked(directory == shipped)
        with sweep_run_exec.facts_written(
            spec, directory, "run-1", directory / "kern-classes.json", "ams-targeted-"
        ) as facts:
            asked(True)
            inputs = deep_sweep.SweepInputs(spec, facts, directory / sweep_run_exec.FONT_NAME)
            # The font without the table is held to the rules of the one with it.
            monkeypatch.setattr(run_build, "OUT_DIR", shipped)
            plan = deep_sweep.plan_targeted(inputs, 1_000_000, {every_set.TABLE: count})
            assert dict(plan.texts) == {config: len(held) for config, held in texts.items()}
            return deep_sweep.run_targeted(inputs, plan, 2)

    monkeypatch.setattr(conform, "COMBINED_CONFIGS_SWEPT", True)
    monkeypatch.setattr(deep_sweep, "TARGETED_UNIT_TEXTS", 10**9)
    planned: list[dict] = []
    plan = sweep_run_exec.plan
    monkeypatch.setattr(sweep_run_exec, "plan", lambda request: planned.append(plan(request)) or planned[-1])
    answer = swept(shipped)
    assert answer.passed
    assert {unit["config"]: unit["digest"] for unit in planned[0]["units"]} == {
        config: hashlib.sha256(
            "".join(" ".join(f"{ord(symbol):X}" for symbol in text) + "\n" for text in held).encode()
        ).hexdigest()
        for config, held in texts.items()
        if held
    }
    wrong = {result["config"] for result in swept(alone).results if result["divergences_by_kind"]}
    assert wrong and wrong <= set(conform.combined_configs(spec))


def test_the_targeted_sweep_refuses_a_request_that_leaves_a_combination_out(
    spec, asked, tmp_path, monkeypatch
):
    """The rules of the table that ships are for every combination, so a sweep without one of them would shape nothing for the rules only that one reaches and still pass."""
    directory = tmp_path / "build"
    _built(spec, directory, "run-1")
    monkeypatch.setattr(run_build, "OUT_DIR", directory)
    monkeypatch.setattr(conform, "COMBINED_CONFIGS_SWEPT", False)
    with sweep_run_exec.facts_written(
        spec, directory, "run-1", directory / "kern-classes.json", "ams-targeted-"
    ) as facts:
        inputs = deep_sweep.SweepInputs(spec, facts, directory / sweep_run_exec.FONT_NAME)
        with pytest.raises(sweep_binary.SweepRunError, match=r"every-set .* covers no ss0"):
            deep_sweep.plan_targeted(inputs, 1_000_000, {every_set.TABLE: 1})


def test_the_targeted_sweep_refuses_a_guard_certificate_in_the_table_that_ships(
    spec, asked, tmp_path, monkeypatch
):
    """A guard certificate says which configuration's own table a rule is guarded against, and `every-set` belongs to no configuration."""
    directory = tmp_path / "build"
    _built(spec, directory, "run-1")
    monkeypatch.setattr(conform, "COMBINED_CONFIGS_SWEPT", True)
    rule = table.Rule(
        "qsTea", ("qsIt.sole",), ("qsTea@ss05",), ("qsOwe",), ("qsIt",), ("qsAh",), "qsTea.full", (), False
    )
    guard = ("#guard", "default", "qsIt", "qsTea", "qsTea", "qsOwe", "qsIt", "qsAh")
    _write_heads(
        tmp_path,
        {every_set.TABLE: table.DecisionTable(every_set.TABLE, rules=(rule,), certificates=(guard,))},
    )
    with sweep_run_exec.facts_written(
        spec, directory, "run-1", directory / "kern-classes.json", "ams-targeted-"
    ) as facts:
        monkeypatch.setattr(run_build, "OUT_DIR", tmp_path / "engine" / "out" / "build")
        inputs = deep_sweep.SweepInputs(spec, facts, directory / sweep_run_exec.FONT_NAME)
        with pytest.raises(sweep_binary.SweepRunError, match="every-set: a rule carries a guard certificate"):
            deep_sweep.plan_targeted(inputs, 1_000_000, {every_set.TABLE: 1})


@pytest.mark.parametrize(
    ("look3", "certificate", "message"),
    [
        (
            ("qsTea", "qsTea@ss03"),
            ("qsIt", "qsTea@ss05", "qsOwe", "qsIt", "qsTea@ss05", "qsAh"),
            "every-set: rule 2 is one no text holds, since it asks for one set both on and off: input qsTea with ss05 on and ss03 off, lookahead 3 qsTea with ss03, ss05 off or qsTea with ss03 on and ss05 off",
        ),
        (
            ("qsTea", "qsTea@ss05"),
            ("qsIt", "qsTea@ss05", "qsOwe", "qsIt", "qsTea", "qsAh"),
            "every-set: rule 2 has a certificate no text holds, since it asks for one set both on and off: qsTea with ss05 on and ss03 off, qsTea with ss03, ss05 off",
        ),
        (
            ("qsTea", "qsTea@ss05"),
            ("qsIt", "qsTea@ss05", "qsOwe", "qsIt", "qsTea@ss05", "qsAh"),
            None,
        ),
    ],
    ids=["a rule", "a certificate", "a label of a rule"],
)
def test_the_targeted_sweep_refuses_a_rule_no_text_holds_in_the_table_that_ships(
    spec, asked, tmp_path, monkeypatch, look3, certificate, message
):
    """Every configuration passes by a rule or a certificate that asks for one set both on and off, so the sweep would end green having shaped nothing for it. The plan refuses the table and says which letters ask for it. A rule some combination reaches stands, though one slot also lists the letter as another combination has it."""
    directory = tmp_path / "build"
    _built(spec, directory, "run-1")
    monkeypatch.setattr(conform, "COMBINED_CONFIGS_SWEPT", True)
    held = table.Rule(
        "qsTea@ss05", ("qsIt.sole",), ("qsOwe",), ("qsIt",), ("qsAh",), ("qsAh",), "qsTea.full", (), False
    )
    rule = table.Rule(
        "qsTea@ss05", ("qsIt.sole",), ("qsOwe",), ("qsIt",), look3, ("qsAh",), "qsTea.full", (), False
    )
    certificates = (("qsIt", "qsTea@ss05", "qsOwe", "qsIt", "qsAh", "qsAh"), certificate)
    _write_heads(
        tmp_path,
        {
            every_set.TABLE: table.DecisionTable(
                every_set.TABLE, rules=(held, rule), certificates=certificates
            )
        },
    )
    with sweep_run_exec.facts_written(
        spec, directory, "run-1", directory / "kern-classes.json", "ams-targeted-"
    ) as facts:
        monkeypatch.setattr(run_build, "OUT_DIR", tmp_path / "engine" / "out" / "build")
        inputs = deep_sweep.SweepInputs(spec, facts, directory / sweep_run_exec.FONT_NAME)
        if message is None:
            plan = deep_sweep.plan_targeted(inputs, 1_000_000, {every_set.TABLE: 2})
            assert dict(plan.texts)["ss05"] > 0
            return
        with pytest.raises(sweep_binary.SweepRunError) as refused:
            deep_sweep.plan_targeted(inputs, 1_000_000, {every_set.TABLE: 2})
        assert message in str(refused.value)


def test_the_deep_replay_holds_the_table_that_ships_to_every_combination(spec, asked, tmp_path, monkeypatch):
    """At the deep replay's length, a walk takes from each combination exactly the texts it counts for it and finds the table right under all of them, the configurations included. A wrong rule only a combination reaches is found, where the configurations' own tables show nothing."""
    directory = tmp_path / "build"
    _built(spec, directory, "run-1")
    monkeypatch.setattr(run_build, "OUT_DIR", directory)
    replayed = deep_replay.walks(spec, 5)
    assert [walk.config for walk in replayed if walk.every_set] == [*CONFIGS, *COMBINATIONS]

    def walked(walks) -> tuple[dict[str, dict[str, int]], list[str]]:
        units = deep_replay.walk_units(spec, walks, 5)
        counts, _peaks, disagreements = deep_replay.run_units(
            spec, units, max_length=5, width=2, memo_windows=1_000_000
        )
        return counts, [error for _walk, error in disagreements]

    counts, disagreements = walked(replayed)
    assert disagreements == []
    every = deep_replay.every_text(spec, 5)
    for walk in replayed:
        assert (counts[walk.name]["texts"], counts[walk.name]["skipped"]) == (walk.texts, every - walk.texts)
    # A first rule for ·It with ss04 before ·Owe with ss07, which no configuration has on together, that answers with ·Ah.
    path = directory / f"settlement-{every_set.TABLE}.tsv"
    lines = path.read_text(encoding="utf-8").splitlines()
    first = next(at for at, line in enumerate(lines) if line.split("\t")[0] == "qsIt@ss04")
    wrong = dict.fromkeys(lines[1].split("\t"), "-") | {
        "input": "qsIt@ss04",
        "lookahead1": "qsOwe@ss07",
        "outcome": "qsAh.sole",
        "provenance": "",
    }
    lines.insert(first, "\t".join(wrong.values()))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert walked([walk for walk in replayed if walk.config in CONFIGS])[1] == []
    found = walked(replayed)[1]
    assert found and all(": ss04+ss07: " in error for error in found)
