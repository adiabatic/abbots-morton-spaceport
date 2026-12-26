"""A whole build of the table `every-set` (`ams-build run`, `engine/build-blood/run_build.blood`), over six letters of the rune files with the real kernel: what it answers and writes, that it reuses the table, that a pass over the gates alone reads it, and that the deep tools hold it to every combination. The build package's own tests hold the refusals and what goes wrong, over a stand-in for the kernel, and engine/test_run_build_exec.py the request and the answers taken."""

import gzip
import hashlib
import itertools
import json
import shutil
from pathlib import Path
from typing import Any

import pytest

from engine.pipeline import (
    compile_exec,
    conform,
    fixtures,
    model,
    row_delta,
    run_build,
    run_build_exec,
    run_build_gates,
    spec_load,
    table,
    table_build_exec,
)
from engine.test_combined_sweep import _short, with_it_and_tea
from engine.test_emission import edit_head
from engine.tools import deep_replay, deep_sweep, sweep_binary, sweep_run_exec

LETTERS = ("qsAh", "qsIt", "qsOwe", "qsOy", "qsTea", "qsTea_qsOy")
# Letters whose table has rules that read a letter before and four after, the ones the targeted sweep takes, the three letters the sets change and a ligature of one among them.
DEEP_LETTERS = ("qsIt", "qsMay", "qsNo", "qsOwe", "qsOy", "qsTea", "qsTea_qsOy", "qsUtter")
CONFIGS = list(conform.SETTLEMENT_CONFIGS)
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


def _request(spec, directory: Path, stamp: str) -> dict[str, Any]:
    directory.mkdir(exist_ok=True)
    return run_build.run_request(spec, directory, stamp, commit=None)


def _answer(request: dict[str, Any]) -> run_build_exec.Answer:
    return run_build_exec.run(request, say=lambda _line: None)


def _built(spec, directory: Path, stamp: str) -> tuple[run_build_exec.Answer, bool]:
    """The answer of a build that passes, its record settled, and whether it reused the table."""
    request = _request(spec, directory, stamp)
    answer = _answer(request)
    assert answer.red is None, answer.red
    run_build._settle_table_reuse(directory, spec, request["tables"]["reuse"]["lines"], answer.pending)
    return answer, any("kernel_build_tables" in line and "reused=true" in line for line in answer.lines)


def test_a_build_makes_and_reuses_the_table_for_every_combination(spec, tmp_path):
    directory = tmp_path / "build"
    answer, reused = _built(spec, directory, "run-1")
    assert not reused
    assert answer.summary is not None and answer.summary["rules"] > 0
    assert "configs" not in answer.summary
    assert answer.peaks["walk"] is not None
    assert answer.peaks["replay"]["walks"] > 0

    def summary(name: str) -> dict:
        return json.loads((directory / name).read_text())

    replay = summary("replay_summary.json")
    assert "configs" not in replay
    assert sorted(replay["combinations"]) == sorted([*CONFIGS, *COMBINATIONS])
    # A text names a letter of each set, so the texts of four sets are few and not none.
    assert all(counts["texts"] > 0 for counts in replay["combinations"].values())
    for name in ("witness_summary.json", "emitted_order_summary.json"):
        assert list(summary(name)["configs"]) == [table.TABLE]
    assert [path.name for path in directory.glob("joins-*.tsv")] == [table.joins_path(directory).name]

    _again, reused = _built(spec, directory, "run-2")
    assert reused
    assert summary("replay_summary.json")["walked"] is False


def test_a_pass_over_the_gates_alone_reads_the_table_for_every_combination(spec, tmp_path):
    """The defect gates run again over the table the build ran them over, so a pass refuses a build that is without its join table or its head file, and answers the defects the build answered."""
    directory = tmp_path / "build"
    answer, _reused = _built(spec, directory, "run-1")
    base = run_build_gates.gates_only_base(directory, "run-1")
    assert isinstance(base, run_build_gates.GatesOnlyBase), base
    chain = run_build.glyph_chain_alone(spec, directory, "run-1").chain
    assert answer.summary is not None
    assert chain.summary == {key: answer.summary[key] for key in chain.summary}
    assert "rules" in chain.summary

    joins = table.joins_path(directory)
    text = joins.read_text()
    joins.unlink()
    refused = run_build_gates.gates_only_base(directory, "run-1")
    assert isinstance(refused, str) and joins.name in refused
    joins.write_text(text)
    assert run_build.serialized_tables(directory, "run-1") is not None
    table.windows_head_file(directory).unlink()
    assert run_build.serialized_tables(directory, "run-1") is None
    assert isinstance(run_build_gates.gates_only_base(directory, "run-1"), str)


def test_a_build_that_goes_red_after_its_font_is_made_leaves_no_summary(spec, tmp_path):
    """The font is made and read back while the walk of the shipped order is still to find something, and the answer is taken for the red it is. The font stays, as it does after any late red, without the summary that would let a reader take it for a passing build's."""
    directory = tmp_path / "build"
    request = _request(spec, directory, "run-1")
    real = request["gates"]["kernel"]
    kernel = tmp_path / "kernel"
    kernel.write_text(f"""#!/bin/sh
case "$1" in
replay-emitted) echo "ams-kernel: a row" >&2; exit 3 ;;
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


def _write_head(root: Path, decision: table.DecisionTable) -> None:
    """The table's head file under `root`'s engine/out/build, holding `decision`'s rules and certificates and no cell, and its windows head committed over it, as the targeted mode reads them."""
    out_dir = root / "engine" / "out" / "build"
    out_dir.mkdir(parents=True, exist_ok=True)
    head = {
        "inputs": "stamp",
        "config": table.TABLE,
        "rules": [table._rule_row(rule) for rule in decision.rules],
        "identity_guard_rules": 0,
        "cited_provenance": [],
        "deep_classes": [],
        "certificates": [list(tokens) for tokens in decision.certificates],
        "cells": [],
        "combinations": {
            "sets": list(decision.combinations.sets),
            "beside": {},
            "rules": list(decision.combinations.rules),
        },
    }
    head_file = table.windows_head_file(out_dir)
    with gzip.open(head_file, "wt") as handle:
        handle.write(f"# {table.WINDOWS_FORMAT}\t{json.dumps(head)}\n")
    output = table.WINDOWS_OUTPUT
    windows = {
        "format": "ams-row-delta-head/1",
        "output": output,
        "generation": 1,
        "content": 0,
        "stamps": {
            table.INPUTS_STAMP: "stamp",
            table.HEAD_FILE_STAMP: {
                "name": head_file.name,
                "size": head_file.stat().st_size,
                "sha256": row_delta.file_sha256(head_file),
            },
        },
        "base": {"name": f"{output}.1.base", "size": 0, "sha256": "unread", "rows": 0, "rows_bytes": 0},
        "segments": [],
        "merge": "key",
    }
    table.windows_head_path(out_dir).write_text(json.dumps(windows))


def _targeted_texts(spec, directory: Path) -> tuple[dict[str, list[str]], int]:
    """The texts the targeted mode is to shape under each combination, in the order a unit walks them, counted here from the rules of the table's head rather than read from the driver, and how many of those rules there are."""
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

    _stamp, decision = table.read_windows_head(directory)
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


def test_the_targeted_sweep_shapes_the_table_s_own_rules_under_every_combination(tmp_path, monkeypatch):
    """Each combination shapes the texts of the rules its sets pick, and no text one of its sets changes nothing in, and the font the table ships in passes. A font of the same table without the rules only ss04 beside one of ·Tea's sets reaches (`_short`), held to the same plan, fails under exactly the combinations that hold ss04 and one of ·Tea's sets."""
    table_build_exec.ensure_built()
    spec = spec_load.narrowed(spec_load.load_default_spec(), DEEP_LETTERS)
    directory = tmp_path / "build"
    _built(spec, directory, "run-1")
    texts, count = _targeted_texts(spec, directory)
    assert count and all(texts[config] for config in conform.SETTLEMENT_CONFIGS)
    monkeypatch.setattr(run_build, "OUT_DIR", directory)
    monkeypatch.setattr(deep_sweep, "TARGETED_UNIT_TEXTS", 10**9)
    planned: list[dict] = []
    plan = sweep_run_exec.plan
    monkeypatch.setattr(sweep_run_exec, "plan", lambda request: planned.append(plan(request)) or planned[-1])
    with sweep_run_exec.facts_written(
        spec, directory, "run-1", directory / "kern-classes.json", "ams-targeted-"
    ) as facts:
        inputs = deep_sweep.SweepInputs(spec, facts, directory / sweep_run_exec.FONT_NAME)
        targeted = deep_sweep.plan_targeted(inputs, 1_000_000, count)
        assert dict(targeted.texts) == {config: len(held) for config, held in texts.items()}
        answer = deep_sweep.run_targeted(inputs, targeted, 2)
    assert answer.passed
    assert {unit["config"]: unit["digest"] for unit in planned[0]["units"]} == {
        config: hashlib.sha256(
            "".join(" ".join(f"{ord(symbol):X}" for symbol in text) + "\n" for text in held).encode()
        ).hexdigest()
        for config, held in texts.items()
        if held
    }

    short = tmp_path / "short"
    shutil.copytree(directory, short)
    edit_head(short, _short)
    emission = fixtures.emission(spec, short, inputs="run-1")
    assert emission.refused is None, emission.refused
    font = tmp_path / "Short.otf"
    compile_exec.build_font(emission.glyphs, emission.code(), font, glyph_files=compile_exec.font_data()[0])
    with sweep_run_exec.facts_written(
        spec, directory, "run-1", directory / "kern-classes.json", "ams-targeted-"
    ) as facts:
        inputs = deep_sweep.SweepInputs(spec, facts, font)
        failed = deep_sweep.run_targeted(inputs, deep_sweep.plan_targeted(inputs, 1_000_000, count), 2)
    assert not failed.passed
    assert (
        {result["config"] for result in failed.results if result["divergences_by_kind"]}
        == {config for config in texts if with_it_and_tea(spec, config)}
        == {
            "ss03+ss04",
            "ss04+ss05",
            "ss03+ss04+ss05",
            "ss03+ss04+ss07",
            "ss04+ss05+ss07",
            "ss03+ss04+ss05+ss07",
        }
    )


def test_the_targeted_sweep_refuses_a_request_that_leaves_a_combination_out(spec, tmp_path, monkeypatch):
    """The rules of the table are for every combination, so a sweep without one of them would shape nothing for the rules only that one reaches and still pass. The driver plans every combination of the table's sets whatever the request lists, and the plan is held to the configurations asked for, so the sweep stops before any unit runs."""
    directory = tmp_path / "build"
    _built(spec, directory, "run-1")
    monkeypatch.setattr(run_build, "OUT_DIR", directory)
    monkeypatch.setattr(deep_sweep, "targeted_configs", lambda _spec: tuple(conform.SETTLEMENT_CONFIGS))
    with sweep_run_exec.facts_written(
        spec, directory, "run-1", directory / "kern-classes.json", "ams-targeted-"
    ) as facts:
        inputs = deep_sweep.SweepInputs(spec, facts, directory / sweep_run_exec.FONT_NAME)
        with pytest.raises(
            sweep_binary.SweepRunError,
            match=r"planned other than it was asked to: it planned the configurations",
        ):
            deep_sweep.plan_targeted(inputs, 1_000_000, 1)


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
def test_the_targeted_sweep_refuses_a_rule_no_text_holds(
    spec, tmp_path, monkeypatch, look3, certificate, message
):
    """Every configuration passes by a rule or a certificate that asks for one set both on and off, so the sweep would end green having shaped nothing for it. The plan refuses the table and says which letters ask for it. A rule some combination reaches stands, though one slot also lists the letter as another combination has it."""
    directory = tmp_path / "build"
    _built(spec, directory, "run-1")
    held = table.Rule(
        "qsTea@ss05", ("qsIt.sole",), ("qsOwe",), ("qsIt",), ("qsAh",), ("qsAh",), "qsTea.full", (), False
    )
    rule = table.Rule(
        "qsTea@ss05", ("qsIt.sole",), ("qsOwe",), ("qsIt",), look3, ("qsAh",), "qsTea.full", (), False
    )
    certificates = (("qsIt", "qsTea@ss05", "qsOwe", "qsIt", "qsAh", "qsAh"), certificate)
    _write_head(tmp_path, table.DecisionTable(table.TABLE, rules=(held, rule), certificates=certificates))
    with sweep_run_exec.facts_written(
        spec, directory, "run-1", directory / "kern-classes.json", "ams-targeted-"
    ) as facts:
        monkeypatch.setattr(run_build, "OUT_DIR", tmp_path / "engine" / "out" / "build")
        inputs = deep_sweep.SweepInputs(spec, facts, directory / sweep_run_exec.FONT_NAME)
        if message is None:
            plan = deep_sweep.plan_targeted(inputs, 1_000_000, 2)
            assert dict(plan.texts)["ss05"] > 0
            return
        with pytest.raises(sweep_binary.SweepRunError) as refused:
            deep_sweep.plan_targeted(inputs, 1_000_000, 2)
        assert message in str(refused.value)


def test_the_deep_replay_holds_the_table_to_every_combination(spec, tmp_path, monkeypatch):
    """At the deep replay's length, a walk takes from each combination exactly the texts it counts for it and finds the table right under all of them. A wrong rule only a combination none of the configurations is reaches is found under that combination alone."""
    directory = tmp_path / "build"
    _built(spec, directory, "run-1")
    monkeypatch.setattr(run_build, "OUT_DIR", directory)
    replayed = deep_replay.walks(spec, 5)
    assert sorted(walk.config for walk in replayed) == sorted([*CONFIGS, *COMBINATIONS])

    def walked(walks) -> tuple[dict[str, dict[str, int]], list[str]]:
        units = deep_replay.walk_units(spec, walks, 5)
        counts, disagreements = deep_replay.run_units(
            spec, units, max_length=5, width=2, memo_windows=1_000_000
        )
        return counts, [error for _walk, error in disagreements]

    counts, disagreements = walked(replayed)
    assert disagreements == []
    every = deep_replay.every_text(spec, 5)
    for walk in replayed:
        assert (counts[walk.config]["texts"], counts[walk.config]["skipped"]) == (
            walk.texts,
            every - walk.texts,
        )
    # A first rule for ·It with ss04 before ·Owe with ss07, which no configuration has on together, that answers with ·Ah.
    path = table.settlement_path(directory)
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
