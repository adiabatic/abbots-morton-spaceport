"""Tests that a build (`ams build --rune-files`) of a copy of the real rune files, edited so that a ligature stance moves, loses or refuses a join its trailing component's source stance makes, ends red at the ligature outgoing check (`engine/build-blood/outgoing.blood`) before it builds a table. The check's own cases, the in-memory edits of the real alphabet among them, are `engine/build-blood/fixtures/outgoing/cases.json`."""

import json
import shutil
import subprocess
import threading
from collections.abc import Callable
from pathlib import Path

import yaml

from engine.tools import ams_program

RUNES = ams_program.REPO_ROOT / "glyph_data" / "runes"
WHY = "A test's edit."
# How long a build of an edited copy may run before the test kills it: it ends at the outgoing check, in seconds.
SECONDS = 300


def _red(tmp_path: Path, edits: dict[str, Callable[[dict], None]]) -> tuple[str, Path]:
    """Build a copy of the real rune files with each named one's document edited, and return the message of the outgoing check's red and the copy's directory. A build that gets past the check is stopped as its tables begin, and fails the test."""
    runes = tmp_path / "runes"
    shutil.copytree(RUNES, runes)
    for name, edit in edits.items():
        path = runes / f"{name}.yaml"
        document = yaml.safe_load(path.read_text())
        edit(document)
        path.write_text(yaml.safe_dump(document, sort_keys=False, allow_unicode=True))
    ams_program.ensure_built()
    arguments = [f"--rune-files={runes}", f"--directory={tmp_path / 'build'}", "--answer"]
    process = ams_program.spawn("build", ["build", *arguments], stdin=subprocess.DEVNULL)
    assert process.stdout is not None and process.stderr is not None
    killer = threading.Timer(SECONDS, process.kill)
    killer.start()
    phases = []
    said = []
    try:
        for line in process.stderr:
            if not line.startswith(b"[phase] "):
                said.append(line.decode(errors="replace"))
                continue
            phases.append(line.decode().split()[1])
            if phases[-1] != "ligature_outgoing" and "ligature_outgoing" in phases:
                process.terminate()
        answer = process.stdout.read()
        process.wait()
    finally:
        killer.cancel()
        if process.poll() is None:
            process.kill()
            process.wait()
    assert phases and phases[-1] == "ligature_outgoing", (phases, "".join(said))
    red = json.loads(answer)["red"]
    assert process.returncode == 1 and (red["kind"], red["stage"]) == ("found", "outgoing"), red
    return red["message"], runes


def _stance(document: dict, name: str) -> dict:
    return document["stances"][name]


def _add(document: dict, kind: str, *records: dict) -> None:
    policy = document.setdefault("policy", {})
    policy[kind] = [*(policy.get(kind) or []), *records]


def _before(family: str, **extra) -> dict:
    return {"right": {"family": family}, **extra}


def _conflicting(family: str, **extra) -> list[dict]:
    """Two absolute prefers before `family` that demand different outcomes, no exit over the baseline exit and the baseline exit over none, which the engine refuses as E-AMBIGUOUS."""
    return [
        {
            **extra,
            "cell": {"exit": cell},
            "over": {"exit": over},
            "mode": "absolute",
            "why": WHY,
            "when": _before(family),
        }
        for cell, over in (("none", "baseline"), ("baseline", "none"))
    ]


def _ambiguous(stance: str, runes: Path, file: str) -> str:
    return f"qsDay_qsEat.stances.{stance}.outgoing: refused as authored under default; left=edge, right=[qsMay qsAh edge edge]: E-AMBIGUOUS: prefer records demand different outcomes at non-nested specificity: {runes}/{file}:policy.prefer[0] vs {runes}/{file}:policy.prefer[1]; example window: qsDay_qsEat qsMay qsAh; narrow one record's when: so that the conditions nest or no longer overlap, make the records favor a common cell, or remove one"


def test_moving_a_junction(tmp_path):
    """·Day·Eat's `full` stance given an x-height exit row beside its baseline one, and a prefer of it before ·Roe, which enters at both heights, moves the baseline junction its source makes to the x-height."""

    def edit(document):
        exits = _stance(document, "full")["surface"]["exits"]
        exits["x-height"] = dict(exits["baseline"])
        _add(
            document,
            "prefer",
            {
                "stance": "full",
                "cell": {"exit": "x-height"},
                "over": {"exit": "baseline"},
                "mode": "absolute",
                "why": WHY,
                "when": _before("qsRoe"),
            },
        )

    message, _ = _red(tmp_path, {"qsDay_qsEat": edit})
    assert (
        message
        == "qsDay_qsEat.stances.full.outgoing: moved baseline junction to x-height from qsEat.sole under default; left=edge, right=[qsRoe qsAwe edge edge]"
    )


def test_failing_first_under_a_later_configuration(tmp_path):
    """·Day·Utter's `full` stance refuses its x-height exit before ·No under `ss03` alone and its `half` stance always, so the first failure in the check's order is the `full` stance's under `ss03`, though the `half` stance's `default` unit fails too."""

    def edit(document):
        _add(
            document,
            "refuse",
            {"stance": "full", "exit": "x-height", "when": _before("qsNo", feature="ss03")},
            {"stance": "half", "exit": "x-height", "when": _before("qsNo")},
        )

    message, _ = _red(tmp_path, {"qsDay_qsUtter": edit})
    assert (
        message
        == "qsDay_qsUtter.stances.full.outgoing: lost x-height junction from qsUtter.mono under ss03; left=edge, right=[qsNo qsAh edge edge]"
    )


def test_refusing_a_window(tmp_path):
    """Two prefers of ·Day·Eat's `half` stance that demand different outcomes before ·May are E-AMBIGUOUS in the second mapping, as authored, and the engine's part of the message names them in ·Day·Eat's rune file."""
    message, runes = _red(
        tmp_path,
        {"qsDay_qsEat": lambda document: _add(document, "prefer", *_conflicting("qsMay", stance="half"))},
    )
    assert message == _ambiguous("half", runes, "qsDay_qsEat.yaml")


def test_refusing_a_window_with_the_sources_prefers(tmp_path):
    """Two prefers of ·Eat that demand different outcomes before ·May are E-AMBIGUOUS in the first mapping: ·Day·Eat inherits them with ·Eat's outgoing stroke, so it refuses the window as authored, and the engine's part of the message names them in ·Eat's rune file."""
    message, runes = _red(
        tmp_path, {"qsEat": lambda document: _add(document, "prefer", *_conflicting("qsMay"))}
    )
    assert message == _ambiguous("full", runes, "qsEat.yaml")


def test_a_window_only_the_ligature_cannot_settle(tmp_path):
    """·Day·Eat's `full` stance requiring an exit and refusing its baseline exit before ·May has no candidate there, which the check counts as no junction: a lost baseline junction."""

    def edit(document):
        _stance(document, "full")["surface"]["require"] = ["exit"]
        _add(document, "refuse", {"stance": "full", "exit": "baseline", "when": _before("qsMay")})

    message, _ = _red(tmp_path, {"qsDay_qsEat": edit})
    assert (
        message
        == "qsDay_qsEat.stances.full.outgoing: lost baseline junction from qsEat.sole under default; left=edge, right=[qsMay qsAh edge edge]"
    )
