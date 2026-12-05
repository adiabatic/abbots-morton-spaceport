"""Tests for `.claude/hooks/bare_python.py`, the Claude Code hook that refuses a Bash command running bare `python`, `python3`, `pytest` or `pip`: which words count as commands, the denial it prints, that it parses under the oldest Python it may run under, and that `.claude/settings.json` runs it before every Bash command."""

import ast
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
HOOK = REPO_ROOT / ".claude" / "hooks" / "bare_python.py"


def _load_hook():
    spec = importlib.util.spec_from_file_location("bare_python_hook", HOOK)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


hook = _load_hook()


def _event(command: str) -> dict:
    return {"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": command}}


@pytest.mark.parametrize(
    ("command", "words"),
    [
        ("python3 tools/serve.py", ["python3"]),
        ("python -m engine.tools.build_fonts", ["python"]),
        ("pytest engine/ -n auto", ["pytest"]),
        ("pip install pyyaml", ["pip"]),
        ("python3.15 -c 'print(1)'", ["python3.15"]),
        ("cd engine && python3 -c 'import sys'", ["python3"]),
        ("make test; pytest test/", ["pytest"]),
        ("git diff | python3 -c 'import sys'", ["python3"]),
        ("false || python x.py", ["python"]),
        ("AMS_ALLOW_SERIAL=1 FOO='a b' pytest engine/", ["pytest"]),
        ("env FOO=1 python x.py", ["python"]),
        ("for f in a b; do python $f; done", ["python"]),
        ("(cd tmp && pip3 list)", ["pip3"]),
        ("echo start\npython x.py", ["python"]),
        ("cat <<'EOF' > tmp/x.txt\npython in a heredoc\nEOF\npython after.py", ["python"]),
    ],
)
def test_a_bare_command_word_is_found(command, words):
    assert hook.bare_words(command) == words


@pytest.mark.parametrize(
    "command",
    [
        "uv run python -m engine.tools.build_fonts",
        "uv run pytest engine/ -n auto --dist worksteal",
        "uv pip list",
        ".venv/bin/python -m engine.tools.memory_series",
        'echo "python is not run here"',
        "git commit -m 'Run pytest; then python'",
        'git commit -m "first line\npython on a later line"',
        "cat <<EOF\npython x.py\npytest\nEOF",
        "cat <<-'EOF'\n\tpip install x\n\tEOF",
        "grep -rn python engine/",
        "ls python",
        "echo 'unbalanced",
    ],
)
def test_data_and_uv_run_are_let_through(command):
    assert hook.bare_words(command) == []


def test_the_denial_says_what_to_run_instead():
    output = hook.decision(_event("python3 x.py && pip install y"))
    assert output is not None
    specific = output["hookSpecificOutput"]
    assert specific["hookEventName"] == "PreToolUse"
    assert specific["permissionDecision"] == "deny"
    assert "`uv run python3 …`" in specific["permissionDecisionReason"]
    assert "`uv add <package>`" in specific["permissionDecisionReason"]


@pytest.mark.parametrize(
    "event",
    [
        {"tool_name": "Edit", "tool_input": {"command": "python x.py"}},
        {"tool_name": "Bash", "tool_input": {}},
        {"tool_name": "Bash"},
        ["not", "an", "event"],
    ],
)
def test_anything_but_a_bash_command_is_let_through(event):
    assert hook.decision(event) is None


def test_the_script_reads_an_event_on_stdin_and_prints_its_denial():
    denied = subprocess.run(
        [sys.executable, str(HOOK)],
        input=json.dumps(_event("pytest test/")),
        capture_output=True,
        text=True,
        check=True,
    )
    assert json.loads(denied.stdout)["hookSpecificOutput"]["permissionDecision"] == "deny"
    allowed = subprocess.run(
        [sys.executable, str(HOOK)],
        input=json.dumps(_event("uv run pytest test/")),
        capture_output=True,
        text=True,
        check=True,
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
    assert any(".claude/hooks/bare_python.py" in command for command in commands)
