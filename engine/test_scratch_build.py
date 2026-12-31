"""Tests for `engine/tools/scratch_build.py`: the out dir it refuses before anything is built, what it asks of the program (`run_build.build_candidates`), and what its last line reports. What such a build leaves is the program's (`engine/build-blood/build_command.blood`)."""

import json

import pytest

from engine.pipeline import run_build
from engine.tools import ams_program, scratch_build


@pytest.fixture
def built(monkeypatch):
    """Has the program answer a build with what `answer` holds, and gives it and the options of every build."""
    answer = {"red": None, "summary": {"defect_errors": []}}
    asked: list[list[str]] = []

    def build(options):
        asked.append(list(options))
        return run_build.Answer(answer["red"], True, False, (), answer["summary"], None)

    monkeypatch.setattr(ams_program, "ensure_built", lambda: None)
    monkeypatch.setattr(run_build, "build", build)
    return answer, asked


@pytest.mark.parametrize("below", ["", "candidate"])
def test_every_build_is_refused_under_the_live_table_directory(built, below):
    _answer, asked = built
    with pytest.raises(SystemExit, match="engine/out/build"):
        scratch_build.main(["glyph_data/runes", str(scratch_build.BUILD_OUT / below)])
    assert asked == []


@pytest.mark.parametrize("errors", [[], ["E-CONTACT qsAh~qsBay: ink"]])
def test_a_build_of_candidates_ends_with_the_defects_its_gate_found(built, tmp_path, capsys, errors):
    """The build takes the candidates' directory and one of its own, which it makes, and no commit, since its files are no checkout's. A gate that finds something is what the line is for, so it stops nothing."""
    answer, asked = built
    if errors:
        answer.update(red=run_build.Red("found", "defects", "1 defect-gate error(s)"))
    answer["summary"] = {"defect_errors": errors, "notes": []}
    out = tmp_path / "scratch" / "out"
    scratch_build.main([str(tmp_path / "runes"), str(out)])
    assert asked == [[f"--rune-files={(tmp_path / 'runes').resolve()}", f"--directory={out.resolve()}"]]
    assert out.is_dir()
    assert json.loads(capsys.readouterr().out.splitlines()[-1]) == {
        "defect_errors": errors,
        "red": "1 defect-gate error(s)" if errors else None,
    }


def test_a_build_that_stops_before_the_gate_ends_with_what_stopped_it(built, tmp_path):
    answer, _asked = built
    answer.update(red=run_build.Red("found", "load", "the rune files do not load: qsNo.yaml"), summary=None)
    with pytest.raises(SystemExit, match="do not load: qsNo.yaml"):
        scratch_build.main([str(tmp_path / "runes"), str(tmp_path / "out")])
