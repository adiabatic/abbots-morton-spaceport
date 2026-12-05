"""Claude Code's PreToolUse hook on Bash (`.claude/settings.json`): refuse a command that runs bare `python`, `python3`, `pytest` or `pip`, each of which runs outside this checkout's uv environment, with a reason that says what to run instead.

A word is a command word when it begins the command or follows `&&`, `||`, `;`, `|`, `&`, `(` or a newline, possibly after `NAME=value` assignments and the words in `TRANSPARENT` (shell keywords such as `do`, and wrappers such as `env`). Quoted strings and heredoc bodies are data, so a word inside one never counts, and a command that does not tokenize is let through. Codex sessions run no Claude Code hook, so this refusal does not reach them.

The hook runs under the machine's `python3`, from 3.9 on, outside the project's environment, so it imports only the standard library.
"""

from __future__ import annotations

import json
import re
import shlex
import sys

BARE = re.compile(r"python(3(\.\d+)?)?|pytest|pip3?")
ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=.*", re.DOTALL)
TRANSPARENT = frozenset(
    (
        "if",
        "then",
        "else",
        "elif",
        "do",
        "while",
        "until",
        "!",
        "{",
        "env",
        "nohup",
        "time",
        "exec",
        "command",
    )
)
PUNCTUATION = ";&|()<>\n"
HEREDOC = re.compile(r"(?<!<)<<(-?)(?!<)\s*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\2")


def strip_heredocs(command: str) -> str:
    """Drop every heredoc's body, keeping the line that opens it, so a body line is never read as a command."""
    kept = []
    pending = []
    for line in command.split("\n"):
        if pending:
            delimiter, strip_tabs = pending[0]
            if (line.lstrip("\t") if strip_tabs else line) == delimiter:
                pending.pop(0)
            continue
        kept.append(line)
        pending.extend((match.group(3), match.group(1) == "-") for match in HEREDOC.finditer(line))
    return "\n".join(kept)


def bare_words(command: str) -> list[str]:
    """Return the bare `python`, `python3`, `pytest` and `pip` command words of a shell command, in order."""
    lexer = shlex.shlex(
        strip_heredocs(command).replace("\\\n", " "), posix=True, punctuation_chars=PUNCTUATION
    )
    lexer.whitespace = " \t\r"
    lexer.whitespace_split = True
    lexer.commenters = ""
    found = []
    at_command = True
    try:
        for token in lexer:
            if token and not token.strip(PUNCTUATION):
                if "<" not in token and ">" not in token:
                    at_command = True
                continue
            if not at_command:
                continue
            if ASSIGNMENT.fullmatch(token) or token in TRANSPARENT:
                continue
            if BARE.fullmatch(token):
                found.append(token)
            at_command = False
    except ValueError:
        return []
    return found


def reason(words: list[str]) -> str:
    sentences = []
    for word in dict.fromkeys(words):
        if word.startswith("pip"):
            sentences.append(
                f"`{word}` installs outside this checkout's uv environment: use `uv add <package>` for a dependency, or `uv pip …` for the environment."
            )
        else:
            sentences.append(
                f"`{word}` runs outside this checkout's uv environment: prefix it with `uv run` (`uv run {word} …`)."
            )
    return " ".join(sentences)


def decision(event: object) -> dict | None:
    """Return the hook's output for one PreToolUse event: a denial naming the bare words, or None to let the command run."""
    if not isinstance(event, dict) or event.get("tool_name") != "Bash":
        return None
    tool_input = event.get("tool_input")
    command = tool_input.get("command") if isinstance(tool_input, dict) else None
    if not isinstance(command, str):
        return None
    words = bare_words(command)
    if not words:
        return None
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason(words),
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
