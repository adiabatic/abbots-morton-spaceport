"""Tests for `.claude/hooks/scratch_paths.py`, the Claude Code hook that refuses a Bash command pointing `TMPDIR`, `BLOOD_CACHE_DIR` or `--basetemp` into the checkout: which settings it finds, which paths it refuses, the denial it prints, that it parses under the oldest Python it may run under, and that `.claude/settings.json` runs it before every Bash command."""

import ast
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
HOOK = REPO_ROOT / ".claude" / "hooks" / "scratch_paths.py"
PROJECT = "/home/someone/abbots-morton-spaceport"


def _load_hook():
    spec = importlib.util.spec_from_file_location("scratch_paths_hook", HOOK)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


hook = _load_hook()


def _event(command: str, cwd: str = PROJECT) -> dict:
    return {
        "hook_event_name": "PreToolUse",
        "tool_name": "Bash",
        "tool_input": {"command": command},
        "cwd": cwd,
    }


def _refused(command: str, cwd: str = PROJECT) -> bool:
    return hook.decision(_event(command, cwd), {"CLAUDE_PROJECT_DIR": PROJECT}) is not None


@pytest.mark.parametrize(
    "command",
    [
        "TMPDIR=tmp/x uv run pytest engine/",
        "export TMPDIR=$PWD/tmp/scratch",
        "BLOOD_CACHE_DIR=${CLAUDE_PROJECT_DIR}/tmp/blood blood test",
        "uv run pytest --basetemp=tmp/pt engine/",
        "uv run pytest --basetemp tmp/pt engine/",
        "PYTEST_ADDOPTS='-p no:cacheprovider --basetemp=var/pt' uv run pytest",
        f"cd /tmp && TMPDIR={PROJECT}/var/t make test",
        "TMPDIR=/somewhere/else/.claude/worktrees/x/tmp make test",
        "env BLOOD_CACHE_DIR=engine/out/cache blood build",
        "TMPDIR=$(pwd)/tmp/x make test",
        'PYTEST_ADDOPTS="--basetemp $PWD/tmp/x" uv run pytest',
        "CI=1 TMPDIR=tmp/x make test",
        "(TMPDIR=tmp/x make test)",
        "mkdir -p tmp/x\nTMPDIR=tmp/x make test",
        "cd engine\nTMPDIR=tmp/x uv run pytest",
        "for f in a b; do TMPDIR=tmp/x uv run pytest $f; done",
        "time TMPDIR=tmp/x make test",
        "make test TMPDIR=tmp/x",
        "uv run python -m pytest engine --basetemp tmp/pt",
        ".venv/bin/pytest --basetemp tmp/pt engine/",
    ],
)
def test_a_setting_into_the_checkout_is_refused(command):
    assert _refused(command)


@pytest.mark.parametrize(
    "command",
    [
        "TMPDIR=/tmp/ams-scratch-1000/lane/temp uv run pytest engine/",
        'eval "$(uv run python -m engine.tools.scratch_tree env lane)"',
        "TMPDIR=$SCRATCH make test",
        "TMPDIR=../outside make test",
        "echo TMPDIR",
        "cat <<'EOF' > tmp/note.txt\nTMPDIR=tmp/x\nEOF",
        "grep -rn basetemp engine/",
        "echo 'unbalanced",
        "git commit -m 'Refuse --basetemp=tmp/pt in the hook'",
        "grep -rn 'TMPDIR=tmp' doc/",
        "echo TMPDIR=tmp/x",
        "TMPDIR=/somewhere/else/.claude/worktrees-old/tmp make test",
        "echo a\necho TMPDIR=tmp/x",
        "git commit -m 'Point the hook at the helper\n\nTMPDIR=tmp/x make test is refused'",
        "rg -n -- --basetemp engine Makefile",
        "grep -rn -e --basetemp .",
        "git log -S --basetemp -- engine",
        "TMPDIR=`mktemp -d` make test",
        'echo "" TMPDIR=tmp/x',
        "echo export TMPDIR=tmp/x",
    ],
)
def test_a_setting_outside_the_checkout_or_unknown_is_let_through(command):
    assert not _refused(command, cwd=f"{PROJECT}")


def test_a_relative_path_is_resolved_against_the_commands_folder():
    assert _refused("TMPDIR=tmp/x make test", cwd=PROJECT)
    assert not _refused("TMPDIR=tmp/x make test", cwd="/tmp")


def test_the_denial_names_the_setting_and_the_helper():
    output = hook.decision(_event("TMPDIR=tmp/x make test"), {"CLAUDE_PROJECT_DIR": PROJECT})
    assert output is not None
    specific = output["hookSpecificOutput"]
    assert specific["permissionDecision"] == "deny"
    assert f"`TMPDIR` at {PROJECT}/tmp/x" in specific["permissionDecisionReason"]
    assert "engine.tools.scratch_tree make NAME" in specific["permissionDecisionReason"]


@pytest.mark.parametrize(
    "event",
    [
        {"tool_name": "Edit", "tool_input": {"command": "TMPDIR=tmp/x make"}},
        {"tool_name": "Bash", "tool_input": {}},
        {"tool_name": "Bash"},
        ["not", "an", "event"],
    ],
)
def test_anything_but_a_bash_command_is_let_through(event):
    assert hook.decision(event, {"CLAUDE_PROJECT_DIR": PROJECT}) is None


def test_the_script_reads_an_event_on_stdin_and_prints_its_denial():
    environment = {"CLAUDE_PROJECT_DIR": PROJECT, "PATH": "/usr/bin:/bin"}
    denied = subprocess.run(
        [sys.executable, str(HOOK)],
        input=json.dumps(_event("uv run pytest --basetemp=tmp/pt")),
        capture_output=True,
        text=True,
        check=True,
        env=environment,
    )
    assert json.loads(denied.stdout)["hookSpecificOutput"]["permissionDecision"] == "deny"
    allowed = subprocess.run(
        [sys.executable, str(HOOK)],
        input=json.dumps(_event("uv run pytest engine/")),
        capture_output=True,
        text=True,
        check=True,
        env=environment,
    )
    assert allowed.stdout == ""


def test_the_script_parses_under_python_3_9():
    """The hook runs under the machine's `python3`, not the project's environment, so it keeps to syntax every supported macOS and Linux `python3` reads."""
    ast.parse(HOOK.read_text(encoding="utf-8"), feature_version=(3, 9))


def test_the_project_settings_run_the_hook_before_every_bash_command():
    settings = json.loads((REPO_ROOT / ".claude" / "settings.json").read_text(encoding="utf-8"))
    commands = [
        entry["command"]
        for group in settings["hooks"]["PreToolUse"]
        if group.get("matcher") == "Bash"
        for entry in group["hooks"]
    ]
    assert any(".claude/hooks/scratch_paths.py" in command for command in commands)
