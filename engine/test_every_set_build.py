"""A build of the table `every-set` by `ams build` over the letters of `DEEP_LETTERS` with the real kernel: what it writes, the figures its read-back line gives the timings journal, and that the deep tools hold it to every combination. The build package's own tests hold the refusals, the reuse of the table and what goes wrong, over a stand-in for the kernel."""

import itertools
import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any, cast

import pytest

from engine.fixtures import chain_runs, compile_runs, spec_dumps, spec_facts
from engine.pipeline import labels, model, spec_load, table
from engine.test_combined_sweep import _short, with_it_and_tea
from engine.test_emission import edit_head
from engine.tools import ams_program, cycle_timings

# Letters whose table has rules that read a letter before and four after, the ones the targeted sweep takes, the three letters the sets change and a ligature of one among them.
DEEP_LETTERS = ("qsIt", "qsMay", "qsNo", "qsOwe", "qsOy", "qsTea", "qsTea_qsOy", "qsUtter")
CONFIGS = list(labels.SETTLEMENT_CONFIGS)
# The commit a build of the letters names in its read-back line, which a build into a directory of its caller's takes from `--commit` alone.
COMMIT = "95521363"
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
def deep_built(tmp_path_factory) -> tuple[Path, str]:
    """A build of `DEEP_LETTERS` by `ams build` at the commit `COMMIT`, whose stamps are the ones the checks of it look for, and the lines it wrote to stderr. The pin gate comes after every file is made and refuses a font with a cursive lookup that attaches nothing, which so few letters leave, and the checks need nothing of it."""
    ams_program.ensure_built()
    directory = tmp_path_factory.mktemp("deep") / "build"
    directory.mkdir()
    built = _ams(directory, "build", "--answer", f"--commit={COMMIT}")
    assert built.stdout, built.stderr
    red = json.loads(built.stdout)["red"]
    assert red is None or red["stage"] == "pins", red
    return directory, built.stderr


@pytest.fixture(scope="module")
def deep(deep_built) -> Path:
    """The directory of `deep_built`."""
    return deep_built[0]


def test_the_read_back_line_carries_the_commit_and_the_figures_the_timings_journal_reads(deep_built):
    """The build's `[t] readback` line carries the commit the build names and exactly the figures the timings journal reads (`cycle_timings.READBACK_TOKENS`)."""
    (readback,) = [
        phase for phase in cycle_timings.parse_inner_timings(deep_built[1]) if phase["label"] == "readback"
    ]
    assert readback["commit"] == COMMIT and readback["rss_gb"] > 0
    assert set(readback) == {*cycle_timings.READBACK_TOKENS, "label", "elapsed_s", "rss_gb"}


def test_the_table_s_build_writes_its_rules_and_replays_every_combination(deep):
    """The build writes a summary of the table's rules, a replay that walked texts under each combination of the four sets and no configuration's, the witnesses' and the shipped order's summaries of the table alone, and one join table."""

    def summary(name: str) -> dict:
        return json.loads((deep / name).read_text())

    pipeline = summary("pipeline_summary.json")
    assert pipeline["rules"] > 0 and "configs" not in pipeline
    replay = summary("replay_summary.json")
    assert "configs" not in replay
    assert sorted(replay["combinations"]) == sorted([*CONFIGS, *COMBINATIONS])
    # A text names a letter of each set, so the texts of four sets are few and not none.
    assert all(counts["texts"] > 0 for counts in replay["combinations"].values())
    for name in ("witness_summary.json", "emitted_order_summary.json"):
        assert list(summary(name)["configs"]) == [table.TABLE]
    assert [path.name for path in deep.glob("joins-*.tsv")] == [table.joins_path(deep).name]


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
