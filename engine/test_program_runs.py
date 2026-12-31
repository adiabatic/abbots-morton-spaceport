"""Tests for how Python runs a command of `ams` to its end and reads what it says (`ams_program.run`, `failure`, `answer`) and for what it keeps of `ams status` (`ams_program.status`). A script stands in for the program. What the commands do is their own tests' (`engine/build-blood`)."""

from __future__ import annotations

import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path

import pytest

from engine.tools import ams_program, cycle_stop

Program = Callable[[str], None]


@pytest.fixture
def program(monkeypatch, tmp_path) -> Program:
    """Puts a Python script in the program's place, whose text each call gives."""
    path = tmp_path / "bin" / "ams"
    path.parent.mkdir()
    monkeypatch.setattr(ams_program, "BINARY", path)
    monkeypatch.setattr(ams_program, "ensure_built", lambda: None)
    ams_program._status_document.cache_clear()

    def put(script: str) -> None:
        path.write_text(f"#!{sys.executable}\nimport json, os, signal, sys, time\n{script}\n")
        path.chmod(0o755)

    return put


@pytest.mark.parametrize(
    ("script", "failure"),
    [
        ("sys.exit('[t] load 0.1s\\nams: no such directory\\nand more')", "no such directory\nand more"),
        ("sys.exit('something else')", "something else"),
        ("sys.exit(3)", "ams exited 3"),
        ("os.kill(os.getpid(), signal.SIGKILL)", "ams exited -9"),
    ],
    ids=["a message", "other words", "a status alone", "killed"],
)
def test_a_run_that_fails_is_told_by_its_own_message(program, script, failure):
    program(script)
    ran = ams_program.run(["fonts"])
    assert ran.returncode != 0 and ams_program.failure(ran) == failure
    with pytest.raises(ams_program.RunError, match=r"^ams build gave no answer \(exit "):
        ams_program.answer(["build"])


def test_a_run_whose_program_is_gone_says_so(program):
    with pytest.raises(ams_program.MissingError):
        ams_program.run(["fonts"])


def test_an_answer_is_read_whatever_the_exit_status_and_the_lines_beside_it_go_on(program, capfd):
    """A red build answers too, and what a run says as it goes is for whoever follows it."""
    program(
        "print('[phase] load', file=sys.stderr); print(json.dumps(sys.argv[1:] and {'red': sys.argv[1]})); sys.exit(1)"
    )
    assert ams_program.answer(["build"]) == {"red": "build"}
    assert capfd.readouterr().err == "[phase] load\n"
    ran = ams_program.run(["build"])
    assert (ran.returncode, ran.stdout, ran.stderr) == (1, '{"red": "build"}\n', "[phase] load\n")
    assert capfd.readouterr().err == ""


@pytest.mark.parametrize("obeys", [True, False])
def test_a_stop_is_passed_on_and_waits_for_the_run_to_end(
    program, monkeypatch, tmp_path, stop_dispositions, obeys
):
    """The run takes back what it was writing, so it is given time to, and killed only once that is up. Either way the caller sees its own stop."""
    monkeypatch.setattr(ams_program, "STOP_SECONDS", 60.0 if obeys else 0.3)
    ended = tmp_path / "ended"
    handler = f"open({str(ended)!r}, 'w').close(); os._exit(143)" if obeys else "pass"
    program(
        f"signal.signal(signal.SIGTERM, lambda *_: exec({handler!r}))\nprint('x' * 200_000, flush=True)\nos.kill(os.getppid(), signal.SIGTERM)\nwhile True: time.sleep(1)"
    )
    began = time.monotonic()
    with pytest.raises(cycle_stop.CycleStopped):
        ams_program.run(["build"])
    assert ended.exists() is obeys and time.monotonic() - began < 30


def _counting(asked: Path) -> str:
    return f"open({str(asked)!r}, 'a').write('x'); print(json.dumps({{'format': 'ams-status/1', 'tables': os.environ.get('AMS_RUNES', 'all')}}))"


def test_the_status_is_asked_for_again_once_a_file_it_is_about_has_changed(program, monkeypatch, tmp_path):
    """The keys, the gates and the review server ask for it many times over. A changed file is another state, and so are another program and another alphabet, but not a file it says nothing about."""
    monkeypatch.setattr(ams_program, "SETTLED_AGE", 0)
    monkeypatch.delenv("AMS_RUNES", raising=False)
    root, asked = tmp_path / "checkout", tmp_path / "asked"
    rune = root / "glyph_data" / "runes" / "qsPea.yaml"
    rune.parent.mkdir(parents=True)
    rune.write_text("rune: qsPea\n")
    (root / "engine" / "out" / "build").mkdir(parents=True)
    program(_counting(asked))

    def times() -> int:
        ams_program.status(root)
        assert ams_program.status(root) == ams_program.status(root)
        return len(asked.read_text())

    assert times() == 1
    (root / "README.md").write_text("words\n")
    assert times() == 1
    rune.write_text("rune: qsTea\n")
    assert times() == 2
    (root / "engine" / "out" / "build-green.json").write_text("{}\n")
    assert times() == 3
    (root / "engine" / "out" / "build" / "Senior-Regular.otf").write_text("font\n")
    assert times() == 4
    program(_counting(asked) + " # another")
    assert times() == 5
    monkeypatch.setenv("AMS_RUNES", "qsPea")
    assert ams_program.status(root)["tables"] == "qsPea" and times() == 6


def test_a_status_over_files_changed_a_moment_ago_is_not_kept(program, monkeypatch, tmp_path):
    """Two contents of one size written within one step of the clock that stamps files can have the same times."""
    monkeypatch.setattr(ams_program, "SETTLED_AGE", 3600 * 10**9)
    asked = tmp_path / "asked"
    program(_counting(asked))
    ams_program.status(tmp_path)
    ams_program.status(tmp_path)
    assert asked.read_text() == "xx"


@pytest.mark.parametrize(
    "script", ["print('[]')", "print(json.dumps({'format': 'ams-status/0'}))", "sys.exit('ams: no')"]
)
def test_a_status_that_is_no_answer_is_an_error(program, tmp_path, script):
    program(script)
    with pytest.raises(ams_program.RunError):
        ams_program.status(tmp_path)


def test_the_program_says_what_is_current_of_a_checkout_that_holds_nothing(tmp_path):
    """The program itself, over the least there is to read: it builds nothing, and answers in the form `status` reads. A flag it does not know is a usage mistake."""
    ams_program._status_document.cache_clear()
    ams_program.ensure_built()
    (tmp_path / "glyph_data" / "runes").mkdir(parents=True)
    told = ams_program.status(tmp_path)
    assert told["build"] == {"needs": "build", "told": "there is no green build on record"}
    assert told["font"]["current"] is False and "Senior-Regular.otf" in told["font"]["told"]
    assert [path.name for path in tmp_path.iterdir()] == ["glyph_data"]
    unknown = [str(ams_program.BINARY), "status", f"--root={tmp_path}", "--none"]
    assert subprocess.run(unknown, capture_output=True).returncode == 2
