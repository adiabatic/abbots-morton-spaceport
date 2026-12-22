"""A whole build that makes, checks and ships the table `every-set` (`ams-build run`, `engine/build-rs/src/run_build.rs`), over six letters of the rune files with the real kernel: what it answers and writes, that it reuses the table, and that a build which does not ask for it afterward leaves what one over an empty directory does. The crate's own tests hold the refusals and what goes wrong, over a stand-in for the kernel."""

import json
import subprocess
from pathlib import Path

import pytest

from engine.pipeline import build_exec, kernel_exec
from engine.tools import run_parity, table_build_parity, table_gates_parity

LETTERS = "qsAh,qsIt,qsOwe,qsOy,qsTea,qsTea_qsOy"
EVERY_SET = "every-set"
CONFIGS = ["default", "ss03", "ss04", "ss05", "ss03+ss05", "ss07"]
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
    build_exec.ensure_built()
    kernel_exec.ensure_built()
    return table_build_parity.alphabet_spec(LETTERS)


def _asked(request: dict) -> None:
    """Have `request` ask for the table in each of its sections."""
    request["tables"]["every_set"] = request["gates"]["every_set"] = True
    chain = request["after_tables"]["chain"]
    named = {
        key: value.replace("default", EVERY_SET) if key != "config" else EVERY_SET
        for key, value in chain["tables"][0].items()
    }
    chain["tables"].append(named)
    chain["emit"]["ships"] = EVERY_SET


def _request(spec, directory: Path, work: Path, stamp: str, *, every_set: bool) -> dict:
    case = run_parity.Case("every-set", spec, stamp, table_gates_parity.digests(spec))
    request = run_parity.write_request(case, directory, work)
    if every_set:
        _asked(request)
    return request


def _answer(request: dict, work: Path) -> dict:
    (work / "request.json").write_text(json.dumps(request))
    ran = subprocess.run(
        [str(build_exec.BINARY), "run", str(work / "request.json")],
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert ran.returncode == 0, ran.stderr
    return json.loads(ran.stdout)


def _built(spec, directory: Path, work: Path, stamp: str, *, every_set: bool) -> dict:
    """The answer of a build that passes, its record settled."""
    request = _request(spec, directory, work, stamp, every_set=every_set)
    answer = _answer(request, work)
    assert answer["red"] is None, answer["red"]
    settle = {
        "format": table_build_parity.SETTLE_FORMAT,
        "directory": str(directory),
        "lines": request["tables"]["reuse"]["lines"],
        "pending": answer["pending"],
    }
    (work / "settle.json").write_text(json.dumps(settle))
    settled = subprocess.run(
        [str(build_exec.BINARY), "build-tables", "--settle", str(work / "settle.json")],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert json.loads(settled.stdout)["recorded"] is True, settled.stderr
    return answer


def test_a_build_ships_the_table_for_every_combination(spec, tmp_path):
    directory, work = tmp_path / "build", tmp_path / "work"
    answer = _built(spec, directory, work, "run-1", every_set=True)
    assert answer["ships"] == EVERY_SET
    assert set(answer["stages"].values()) == {"passed"}
    assert [table["config"] for table in answer["tables"]["configs"]] == [*CONFIGS, EVERY_SET]
    assert list(answer["peaks"]["walks"]) == [*CONFIGS, EVERY_SET]

    def summary(name: str) -> dict:
        return json.loads((directory / name).read_text())

    replay = summary("replay_summary.json")
    assert list(replay["configs"]) == CONFIGS
    assert list(replay["combinations"]) == COMBINATIONS
    # A text names a letter of each set, so the texts of four sets are few and not none.
    assert all(counts["texts"] > 0 for counts in replay["combinations"].values())
    for name in ("witness_summary.json", "emitted_order_summary.json"):
        assert sorted(summary(name)["configs"]) == sorted([*CONFIGS, EVERY_SET])

    again = _built(spec, directory, work, "run-2", every_set=True)
    assert again["tables"]["reused"] is True
    assert again["ships"] == EVERY_SET
    assert summary("replay_summary.json")["walked"] is False

    without = _built(spec, directory, work, "run-3", every_set=False)
    assert "ships" not in without
    assert without["tables"]["reused"] is False
    fresh = tmp_path / "fresh"
    _built(spec, fresh, work, "run-3", every_set=False)
    assert not [path.name for path in directory.iterdir() if EVERY_SET in path.name]
    font = "Senior-Regular.otf"
    assert (directory / font).read_bytes() == (fresh / font).read_bytes()
    assert (directory / "Senior.fea").read_bytes() == (fresh / "Senior.fea").read_bytes()


def test_a_build_that_goes_red_after_its_font_ships_nothing(spec, tmp_path):
    """The font is made and read back while the last walk of the shipped order is still to find something, and the answer names no table as the one that ships."""
    directory, work = tmp_path / "build", tmp_path / "work"
    request = _request(spec, directory, work, "run-1", every_set=True)
    kernel = tmp_path / "kernel"
    kernel.write_text(
        f"""#!/bin/sh
case "$*" in
*--config={EVERY_SET}*) echo "ams-kernel: a row" >&2; exit 3 ;;
esac
exec "{request["gates"]["kernel"]}" "$@"
"""
    )
    kernel.chmod(0o755)
    request = json.loads(
        json.dumps(request).replace(json.dumps(request["gates"]["kernel"]), json.dumps(str(kernel)))
    )
    answer = _answer(request, work)
    assert answer["red"]["stage"] == "shipped_order"
    assert answer["red"]["message"].endswith("ams-kernel: a row")
    assert answer["stages"]["glyph_chain"] == "passed"
    assert "ships" not in answer
    assert answer["summary"] is None
    assert not (directory / "Senior-Regular.otf").exists()
