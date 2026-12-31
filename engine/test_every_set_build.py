"""A whole build of the table `every-set` (`ams run`, `engine/build-blood/run_build.blood`), over six letters of the rune files with the real kernel: what it answers and writes, that it reuses the table, and that the deep tools hold it to every combination. The build package's own tests hold the refusals and what goes wrong, over a stand-in for the kernel."""

import hashlib
import itertools
import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any, cast

import pytest

from engine.fixtures import chain_runs, compile_runs, spec_dumps, spec_facts, whole_runs
from engine.pipeline import labels, model, spec_load, table
from engine.test_combined_sweep import _short, with_it_and_tea
from engine.test_emission import edit_head
from engine.tools import ams_program

LETTERS = ("qsAh", "qsIt", "qsOwe", "qsOy", "qsTea", "qsTea_qsOy")
# Letters whose table has rules that read a letter before and four after, the ones the targeted sweep takes, the three letters the sets change and a ligature of one among them.
DEEP_LETTERS = ("qsIt", "qsMay", "qsNo", "qsOwe", "qsOy", "qsTea", "qsTea_qsOy", "qsUtter")
CONFIGS = list(labels.SETTLEMENT_CONFIGS)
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
    ams_program.ensure_built()
    return spec_load.narrowed(spec_load.load_default_spec(), LETTERS)


def _built(spec, directory: Path, stamp: str) -> tuple[dict[str, Any], bool]:
    """The answer of a build that passes, its record settled, and whether it reused the table."""
    directory.mkdir(exist_ok=True)
    request = whole_runs.request_document(spec, directory, stamp)
    answer, _lines = whole_runs.run(request)
    assert answer["red"] is None, answer["red"]
    assert whole_runs.settle(request, answer)
    lines = [line for line in answer["lines"] if "kernel_build_tables" in line]
    return answer, any("reused=true" in line for line in lines)


def test_a_build_makes_and_reuses_the_table_for_every_combination(spec, tmp_path):
    directory = tmp_path / "build"
    answer, reused = _built(spec, directory, "run-1")
    assert not reused
    assert answer["summary"]["rules"] > 0 and "configs" not in answer["summary"]
    assert answer["peaks"]["walk"] is not None
    assert answer["peaks"]["replay"]["walks"] > 0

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


def test_a_build_that_goes_red_after_its_font_is_made_leaves_no_summary(spec, tmp_path):
    """The font is made and read back while the walk of the shipped order is still to find something. The font stays, as it does after any late red, without the summary that would let a reader take it for a passing build's."""
    directory = tmp_path / "build"
    directory.mkdir()
    request = whole_runs.request_document(spec, directory, "run-1")
    real = request["gates"]["kernel"]
    kernel = tmp_path / "kernel"
    kernel.write_text(f"""#!/bin/sh
case "$2" in
replay-emitted) echo "ams kernel: a row" >&2; exit 3 ;;
esac
exec "{real}" "$@"
""")
    kernel.chmod(0o755)
    request = json.loads(json.dumps(request).replace(json.dumps(real), json.dumps(str(kernel))))
    request["tables"]["reuse"]["binary"] = hashlib.sha256(kernel.read_bytes()).hexdigest()
    answer, _lines = whole_runs.run(request)
    red = answer["red"]
    assert red is not None and red["stage"] == "shipped_order", red
    assert red["class"] is not None and red["message"].endswith("ams kernel: a row")
    assert answer["stages"]["glyph_chain"] == "passed"
    assert answer["summary"] is None and answer["pending"] is None
    assert (directory / "Senior-Regular.otf").exists()
    assert not (directory / "pipeline_summary.json").exists()


def _targeted_texts(spec, directory: Path) -> tuple[dict[str, list[str]], int]:
    """The texts the targeted mode is to shape under each combination, in the order a unit walks them, counted here from the rules of the table's head rather than read from the driver, and how many of those rules there are."""
    alphabet = list(spec_dumps.spec_alphabet(spec))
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
        if rule.backtrack is not None and rule.look4 is not None
    ]
    texts = {}
    for config in (*labels.SETTLEMENT_CONFIGS, *spec_facts.combined_configs(spec)):
        on = frozenset(labels.features_for_config(config))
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


def _ams(directory: Path, command: str, *flags: str) -> subprocess.CompletedProcess:
    """A command of the program over this checkout's rune files, narrowed to `DEEP_LETTERS`, and the build in `directory`, whose records it keeps beside it. It runs as a cycle's child does, so that it writes no line of the checkout's timings journal."""
    process = subprocess.Popen(
        [
            *ams_program.command("build"),
            command,
            f"--root={spec_load.REPO_ROOT}",
            f"--directory={directory}",
            f"--runes={','.join(DEEP_LETTERS)}",
            *flags,
        ],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env={**os.environ, "AMS_CYCLE_RUN": "test"},
    )
    stdout, stderr = process.communicate(timeout=600)
    return subprocess.CompletedProcess(process.args, process.returncode, stdout, stderr)


@pytest.fixture(scope="module")
def deep(tmp_path_factory) -> Path:
    """A build of `DEEP_LETTERS` by `ams build`, whose stamps are the ones the checks of it look for. The pin gate comes after every file is made and refuses a font with a cursive lookup that attaches nothing, which so few letters leave, and the checks need nothing of it."""
    ams_program.ensure_built()
    directory = tmp_path_factory.mktemp("deep") / "build"
    directory.mkdir()
    built = _ams(directory, "build", "--answer")
    assert built.stdout, built.stderr
    red = json.loads(built.stdout)["red"]
    assert red is None or red["stage"] == "pins", red
    return directory


def _printed(run: subprocess.CompletedProcess) -> dict[str, Any]:
    """The summary a sweep prints."""
    start = run.stdout.index("{\n")
    return json.loads(run.stdout[start : run.stdout.index("\n}\n", start) + 2])


def test_the_targeted_sweep_shapes_the_table_s_own_rules_under_every_combination(deep, tmp_path):
    """Each combination shapes as many texts as the rules its sets pick give it, and none that one of its sets changes nothing in, and the font the table ships in passes. A font of the same table without the rules only ss04 beside one of ·Tea's sets reaches (`_short`) fails under exactly the combinations that hold ss04 and one of ·Tea's sets, and takes back the green."""
    spec = spec_load.narrowed(spec_load.load_default_spec(), DEEP_LETTERS)
    texts, count = _targeted_texts(spec, deep)
    assert count and all(texts[config] for config in labels.SETTLEMENT_CONFIGS)
    passed = _ams(deep, "conform", "--targeted")
    assert passed.returncode == 0, passed.stderr
    assert _printed(passed)["sequences_by_config"] == {config: len(held) for config, held in texts.items()}
    assert f" {count:,} settle:bk1-la4 rules " in passed.stdout
    green = deep.parent / "targeted-sweep-green.json"
    assert green.exists()

    short = tmp_path / "short"
    shutil.copytree(deep, short)
    stamp, _decision = table.read_windows_head(deep)
    edit_head(short, _short)
    emission = chain_runs.emission(spec, short, inputs=stamp)
    assert emission.refused is None, emission.refused
    font = deep / "Senior-Regular.otf"
    whole = font.read_bytes()
    compile_runs.build_font(emission.glyphs, emission.code(), font, glyph_files=compile_runs.font_data()[0])
    try:
        failed = _ams(deep, "conform", "--targeted")
    finally:
        font.write_bytes(whole)
    assert failed.returncode == 1 and not green.exists()
    found = {
        line.removeprefix("deep sweep[").partition("]")[0]
        for line in failed.stdout.splitlines()
        if line.startswith("deep sweep[") and " divergences (" in line
    }
    assert (
        found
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


def test_the_deep_replay_holds_the_table_to_every_combination(deep):
    """At the deep replay's length, a walk takes from each combination exactly the texts that hold a letter each of its sets changes, counted here from the spec, leaves out the rest, and finds the table right under all of them."""
    spec = spec_load.narrowed(spec_load.load_default_spec(), DEEP_LETTERS)
    alphabet = spec_dumps.spec_alphabet(spec)
    walked = _ams(deep, "replay")
    assert walked.returncode == 0, walked.stderr
    counts = {
        config: (int(texts), int(skipped))
        for config, texts, skipped in re.findall(
            r"^deep replay\[(\S+)\]: (\d+) texts, \d+ window settles, (\d+) skipped$", walked.stdout, re.M
        )
    }
    assert sorted(counts) == sorted([*CONFIGS, *COMBINATIONS])
    every = sum(len(alphabet) ** length for length in range(1, 6))
    for config, (texts, skipped) in counts.items():
        groups = {
            spec_facts.renamed_runes(spec, frozenset({name})) for name in labels.features_for_config(config)
        }
        needed = [{chr(cast(int, spec.runes[name].codepoint)) for name in group} for group in groups]
        held = sum(
            (-1) ** len(missed) * len(set(alphabet).difference(*missed)) ** length
            for size in range(len(needed) + 1)
            for missed in itertools.combinations(needed, size)
            for length in range(1, 6)
        )
        assert (texts, skipped) == (held, every - held), config
