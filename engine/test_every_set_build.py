"""A whole build that makes, checks and ships the table `every-set` (`ams-build run`, `engine/build-rs/src/run_build.rs`), over six letters of the rune files with the real kernel, asked for by the switch a build reads (`every_set.ASKED`): what it answers and writes, that it reuses the table, and that a build which does not ask for it afterward leaves what one over an empty directory does. The crate's own tests hold the refusals and what goes wrong, over a stand-in for the kernel, and engine/test_run_build_exec.py the request and the answers taken."""

import hashlib
import json
from pathlib import Path
from typing import Any

import pytest

from engine.pipeline import (
    conform,
    every_set,
    run_build,
    run_build_exec,
    run_build_gates,
    spec_load,
    table_build_exec,
)

LETTERS = ("qsAh", "qsIt", "qsOwe", "qsOy", "qsTea", "qsTea_qsOy")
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
