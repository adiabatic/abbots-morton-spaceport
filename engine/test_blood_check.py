"""Tests for the gate of the Blood packages (`engine/tools/blood_check.py`): what it makes of a lint's answer, that a failed step stops it, and that the workflow that runs it installs the compiler the lock pins. The commands are stand-ins, so none of it needs `blood`."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
import yaml

from engine.tools import blood_build, blood_check, goldens

REPO_ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = REPO_ROOT / ".github" / "workflows" / "blood.yml"


def answer(*findings: tuple[str, str]) -> str:
    return json.dumps(
        {
            "findings": [
                {"severity": severity, "rule": rule, "def_name": "kernel.walk", "message": "a finding"}
                for severity, rule in findings
            ]
        }
    )


def test_a_lint_counts_the_warnings_by_rule_and_fails_on_what_is_worse():
    summary, failing = blood_check.lint_summary(
        answer(("warning", "a_rule"), ("warning", "b_rule"), ("warning", "b_rule"), ("advice", "c_rule"))
    )
    assert summary == "lint: 0 errors, 3 warnings (2 b_rule, 1 a_rule), 1 advices"
    assert failing == []
    summary, failing = blood_check.lint_summary(answer(("error", "d_rule"), ("warning", "a_rule")))
    assert summary == "lint: 1 errors, 1 warnings (1 a_rule), 0 advices"
    assert failing == ["error: d_rule in kernel.walk: a finding"]
    assert blood_check.lint_summary(answer()) == ("lint: 0 errors, 0 warnings, 0 advices", [])


@pytest.mark.parametrize("said", ["", "error: no package", "[]", '{"findings": [{"rule": "a_rule"}]}'])
def test_an_answer_that_is_no_lints_fails(said):
    with pytest.raises(blood_check.CheckError, match="did not answer with its findings"):
        blood_check.lint_summary(said)


def test_a_lint_error_or_a_failed_step_stops_the_gate(monkeypatch, capsys):
    said = [answer(("warning", "a_rule")), answer(("error", "d_rule"))]
    monkeypatch.setattr(
        blood_check,
        "_run",
        lambda command, *arguments, capture=False: subprocess.CompletedProcess(
            arguments, int(command == "fails"), said.pop(0) if capture else None
        ),
    )
    blood_check._lint("blood")
    with pytest.raises(blood_check.CheckError, match="found errors"):
        blood_check._lint("blood")
    assert "error: d_rule in kernel.walk: a finding" in capsys.readouterr().out
    blood_check._step("blood", "check")
    with pytest.raises(blood_check.CheckError, match="blood check ended with status 1"):
        blood_check._step("fails", "check")


def test_no_step_runs_with_the_goldens_variable(monkeypatch):
    environments = []
    monkeypatch.setenv(goldens.VARIABLE, "/a/folder")
    monkeypatch.setattr(
        blood_check.subprocess,
        "run",
        lambda command, *, env, **_: environments.append(env) or subprocess.CompletedProcess(command, 0),
    )
    blood_check._step("blood", "test")
    assert [goldens.VARIABLE in environment for environment in environments] == [False]


def test_the_workflow_installs_the_compiler_the_lock_pins():
    """A move to another Blood release changes the lock, the workflow's version and the two archive hashes beside it together; the hashes are checked only where the workflow downloads the archives."""
    gate = yaml.safe_load(WORKFLOW.read_text())["jobs"]["gate"]
    assert gate["env"]["BLOOD_VERSION"] == blood_build.pinned_version(REPO_ROOT)
