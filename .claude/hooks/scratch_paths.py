"""Claude Code's PreToolUse hook on Bash (`.claude/settings.json`): refuse a command that points `TMPDIR`, `BLOOD_CACHE_DIR` or pytest's `--basetemp` into the checkout, which is on the SSD, with a reason that names `engine/tools/scratch_tree.py`.

A setting counts where the shell or `make` makes it one: `NAME=value` where a simple command starts (after a newline, `&&`, `;`, `|`, `(`, a keyword such as `do`, `then`, `{` or `time`, `export`, `env` or another such setting) and among the later words of a simple command whose program, its first word after those, is `make`, which exports its command line's variables to its recipes; `--basetemp=value` and `--basetemp value` among the words of a simple command any of whose words is `pytest` or ends in `/pytest`; and the same two forms inside a `PYTEST_ADDOPTS=` setting. A redirection such as `2>&1` ends a simple command as `&&` does, so an option after it is not seen, and a `make` run through another program, as in `uv run make` or a wrapper script, is not seen as `make`. The same text elsewhere, as in a commit message or a search pattern, is an argument and is let through, but for a search that has `pytest` as a word of its own and `--basetemp` with a value after it, which is refused. A value is resolved against the event's `cwd`, with `$CLAUDE_PROJECT_DIR`, `$PWD`, `$(pwd)` and `~` expanded; a value that holds any other `$` or a backquote is let through, since the hook cannot know it, and a `cd` earlier in the command does not change the folder a value is resolved against. A setting after an option, as in `env -u NAME TMPDIR=...`, is not seen. It is refused when it is in `$CLAUDE_PROJECT_DIR` or in the folder where Claude Code makes worktrees (`WORKTREES`). Heredoc bodies are data, as in `bare_python.py`, and a command that does not tokenize is let through. The hook sees only the command line, not paths a script reads from a file or sets itself, so the helper, not this hook, is what keeps scratch off the SSD.

The hook runs under the machine's `python3`, from 3.9 on, outside the project's environment, so it imports only the standard library and `bare_python.py` beside it.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from bare_python import PUNCTUATION, strip_heredocs  # noqa: E402

ASSIGNMENT = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)=(.*)", re.DOTALL)
SETTINGS = ("TMPDIR", "BLOOD_CACHE_DIR")
# The words after which the next word may be a setting, as at the start of a command.
PREFIXES = frozenset(
    {
        "export",
        "env",
        "declare",
        "local",
        "readonly",
        "do",
        "then",
        "else",
        "elif",
        "if",
        "while",
        "until",
        "{",
        "!",
        "time",
    }
)
WORKTREES = ".claude/worktrees"


def words(command: str) -> list[str]:
    lexer = shlex.shlex(
        strip_heredocs(command).replace("\\\n", " "), posix=True, punctuation_chars=PUNCTUATION
    )
    lexer.whitespace = " \t\r"
    lexer.whitespace_split = True
    lexer.commenters = ""
    try:
        return list(lexer)
    except ValueError:
        return []


def basetemps(tokens: list[str]) -> list[str]:
    """The values `--basetemp` takes in a list of words, as `--basetemp=value` or `--basetemp value`."""
    found = [token[len("--basetemp=") :] for token in tokens if token.startswith("--basetemp=")]
    found.extend(tokens[at + 1] for at, token in enumerate(tokens[:-1]) if token == "--basetemp")
    return found


def commands(tokens: list[str]) -> list[list[str]]:
    """The words of each simple command in a list of words, split where punctuation such as `&&`, `;`, `(` or a newline stands."""
    found: list[list[str]] = [[]]
    for token in tokens:
        if token and set(token) <= set(PUNCTUATION):
            found.append([])
        else:
            found[-1].append(token)
    return [command for command in found if command]


def settings(command: str) -> list[tuple[str, str]]:
    """Each setting of `TMPDIR`, `BLOOD_CACHE_DIR` or `--basetemp` in the command, as its name and value."""
    found = []
    for simple in commands(words(command.replace("$(pwd)", "$PWD"))):
        if any(word == "pytest" or word.endswith("/pytest") for word in simple):
            found.extend(("--basetemp", value) for value in basetemps(simple))
        starts, program = True, None
        for token in simple:
            assignment = ASSIGNMENT.fullmatch(token)
            if assignment and (starts or (program or "").rsplit("/", 1)[-1] == "make"):
                if assignment.group(1) in SETTINGS:
                    found.append((assignment.group(1), assignment.group(2)))
                elif assignment.group(1) == "PYTEST_ADDOPTS":
                    try:
                        options = shlex.split(assignment.group(2))
                    except ValueError:
                        options = []
                    found.extend(("--basetemp", value) for value in basetemps(options))
            elif starts and token not in PREFIXES:
                program = token
            starts = starts and (bool(assignment) or token in PREFIXES)
    return found


def resolved(value: str, cwd: str, project: str) -> Path | None:
    """The path `value` names, or None when it holds a variable the hook does not know."""
    for name, known in (("CLAUDE_PROJECT_DIR", project), ("PWD", cwd)):
        value = value.replace("${" + name + "}", known).replace("$" + name, known)
    if "$" in value or "`" in value or not value:
        return None
    path = Path(os.path.expanduser(value))
    return Path(os.path.normpath(Path(cwd) / path))


def into_checkout(path: Path, project: str) -> bool:
    if f"/{WORKTREES}/" in f"{path.as_posix()}/":
        return True
    if not project:
        return False
    root = Path(os.path.normpath(project))
    return path == root or root in path.parents


def decision(event: object, environ: dict[str, str] | None = None) -> dict | None:
    """Return the hook's output for one PreToolUse event: a denial naming each setting that points into the checkout, or None to let the command run."""
    if not isinstance(event, dict) or event.get("tool_name") != "Bash":
        return None
    tool_input = event.get("tool_input")
    command = tool_input.get("command") if isinstance(tool_input, dict) else None
    if not isinstance(command, str):
        return None
    project = (os.environ if environ is None else environ).get("CLAUDE_PROJECT_DIR", "")
    cwd = event.get("cwd") if isinstance(event.get("cwd"), str) else project or os.getcwd()
    refused = []
    for name, value in settings(command):
        path = resolved(value, cwd, project)
        if path is not None and into_checkout(path, project):
            refused.append(f"`{name}` at {path}")
    if not refused:
        return None
    reason = f"{', '.join(refused)} puts throwaway files in the checkout, which is on the SSD. Make a tree in memory with `uv run python -m engine.tools.scratch_tree make NAME` and run in it with the environment it prints, which sets `TMPDIR` for `blood test` and pytest; leave `BLOOD_CACHE_DIR` at the machine's cache."
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        }
    }


def main() -> int:
    try:
        event = json.load(sys.stdin)
    except ValueError:
        return 0
    output = decision(event)
    if output is not None:
        json.dump(output, sys.stdout)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
