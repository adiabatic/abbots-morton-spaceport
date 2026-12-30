"""The Claude Code hook that type-checks a tree at the end of each agent turn: `.claude/settings.json` runs it on Stop and on SubagentStop, from the session's checkout.

The tree is the git worktree that holds the hook input's `cwd`, which follows the agent into a worktree it has entered, so a worktree session checks that worktree and not the checkout the session started in. An input with no `cwd` is taken to be about the checkout the hook runs from, and a `cwd` in no worktree of this repository is left alone. A tree other than the checkout the hook runs from is checked by that tree's own copy of this module, started in that tree (`_hand_over`), so the check, the closure and the green record are the ones that tree's gate uses. The hook hands a tree over only when the tree's closure differs from the one the running checkout last checked green: equal fingerprints mean equal sources, this module's and the gate's among them, so a worktree whose Python matches that green starts no pyright and no `uv` environment. A tree whose branch has no copy of this module is left to its gates.

The check is `pyright_gate`'s: the tree once per platform view (`pyright_gate.check_platforms`), keyed on the tree's pyright closure (`pyright_gate.closure_fingerprint`), recorded in the gate's green record (`cycle_paths.PYRIGHT_GREEN`) by the gate's own `conclude`. A green from the hook or from the gate skips both. One hook check runs at a time on the machine (`CHECK_LOCK`), and it also holds the tree's type-check lock (`cycle_paths.PYRIGHT_LOCK`), which a `make test` or `make test-engine` check holds from before it reads the green record until it skips or its process exits (`pyright_gate.begin`). A stop that waited for either lock reads the records again before it starts its own check, so stops that overlap over one closure run pyright once, and a stop that overlaps a gate's green check over its closure runs none. A stop that has waited `CHECK_WAIT` seconds for the two locks skips the check and tells the user.

The hook speaks only through the JSON it prints on stdout, and it exits 0 whatever it decides; the settings command turns any other exit, such as `uv`'s 2 when it cannot read pyproject.toml or uv.lock, into 1, which Claude Code takes as a failed hook and not as a block. So only this module's own decision keeps a turn going. A failing check is stored with its output (`REPORTED`), and each agent that stops over that closure is told once: the hook prints `decision: "block"` with pyright's output as the `reason`, which Claude Code gives the agent as the reason its turn goes on, and adds the agent (`agent_key`: the session, and the subagent within it) to the agents told. A stop over a closure whose failure is stored starts no pyright, and the hook says nothing to an agent already told. Errors left in place then cost each later stop one closure fingerprint, and in a handed-over worktree also the start of that worktree's `uv run python`. The check covers the whole tree, so the message says the errors may come from another agent or an earlier turn. The hook blocks a stop at most once in a row: when the input's `stop_hook_active` says the turn is already going on because of a Stop hook, errors the agent has not been told go to the user in a `systemMessage`, the turn ends, and the agent is not counted as told, so its next stop that is not a continuation gives it the stored errors. Claude Code's hook reference advises that check for a condition that may never resolve. A run that is not a type check of every platform view (an exit other than 0 and 1, or an exit 1 whose output lacks a pyright count line, `SUMMARY`, in some platform view) records nothing and reaches only the user, and the next stop over that closure tries again; so does a handed-over hook that fails to start, exits nonzero with no JSON on stdout, or prints something on stdout that is not JSON.
"""

from __future__ import annotations

import contextlib
import fcntl
import io
import json
import os
import re
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.tools import cycle_paths, pyright_gate
from engine.tools.green_record import read_green_record

# The failing closure the hook last checked, with pyright's output and the agents told, relative to the tree it covers.
REPORTED = Path("engine", "out", "pyright-hook-reported.json")
# The lock that `REPORTED` is read and written under, relative to the tree it covers.
REPORTED_LOCK = Path("engine", "out", "pyright-hook-reported.lock")
# The machine's lock on the hook's check, per user and outside every checkout, so hooks in every clone and worktree run one check at a time. It is not the gate lock (`cycle_paths.GATE_LOCK`), which a gate holds for minutes.
CHECK_LOCK = Path("/tmp") / f"abbots-morton-spaceport-pyright-hook-{os.getuid()}.lock"
# The seconds a stop waits for `CHECK_LOCK` and `cycle_paths.PYRIGHT_LOCK` together before it skips the check, under the 300-second timeout that `.claude/settings.json` gives the hook.
CHECK_WAIT = 240.0
# Set on the hook that another checkout's hook starts in a tree (`_hand_over`), which checks that tree or nothing.
HANDED_OVER_ENV = "AMS_PYRIGHT_HOOK_HANDED_OVER"
HOOK_MODULE = Path("engine", "tools", "pyright_hook.py")
ARGV = ["uv", "run", "python", "-m", "engine.tools.pyright_hook"]
# The line that opens each platform view's output in `pyright_gate.check_platforms`.
VIEW = re.compile(r"^pyright, the \S+ view:$", re.MULTILINE)
# The count line that ends a pyright run that checked the tree; `uv` exits 1 too when it cannot set up the environment, and prints no such line.
SUMMARY = re.compile(r"\b\d+ errors?, \d+ warnings?, \d+ informations?\b")


def worktree_of(directory: Path, root: Path = ROOT) -> Path | None:
    """The top of the git worktree that holds `directory` when that worktree is `root` or another worktree of `root`'s repository; None for a directory in no repository or in another one."""

    def located(where: Path, *flags: str) -> list[Path] | None:
        try:
            found = subprocess.run(
                ["git", "rev-parse", "--path-format=absolute", *flags], cwd=where, capture_output=True
            )
        except OSError:
            return None
        if found.returncode != 0:
            return None
        return [Path(line).resolve() for line in found.stdout.decode().splitlines()]

    own = located(directory, "--show-toplevel", "--git-common-dir")
    checkout = located(root, "--git-common-dir")
    if own is None or checkout is None or len(own) != 2 or own[1:] != checkout:
        return None
    return own[0]


def agent_key(event: dict) -> str:
    """The agent a stop belongs to: the input's `session_id`, followed by its `agent_id` for a subagent's stop. The main agent's stop carries no `agent_id`, so its key ends at the slash."""
    session = event.get("session_id")
    agent = event.get("agent_id")
    return f"{session if isinstance(session, str) else ''}/{agent if isinstance(agent, str) else ''}"


@contextlib.contextmanager
def _locked(path: Path, wait: float | None = None) -> Iterator[bool]:
    """Hold an exclusive `flock` on `path`, and yield whether it is held. With `wait`, give up after that many seconds and yield False; without it, wait as long as it takes. A lock file that cannot be opened yields True and leaves the caller to go on without the lock."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o644)
    except OSError:
        yield True
        return
    try:
        if wait is None:
            fcntl.flock(fd, fcntl.LOCK_EX)
        else:
            deadline = time.monotonic() + wait
            while True:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        yield False
                        return
                    time.sleep(0.25)
        yield True
    finally:
        os.close(fd)


def _fingerprint(tree: Path) -> str | None:
    """The tree's pyright closure key, or None when there is none: no git, or a pyproject.toml that is missing or does not parse."""
    try:
        return pyright_gate.closure_fingerprint(tree)
    except OSError, ValueError:
        return None


def _green(fingerprint: str) -> bool:
    record = read_green_record(cycle_paths.PYRIGHT_GREEN)
    return record is not None and record["fingerprint"] == fingerprint


def counted_in_every_view(output: str) -> bool:
    """Whether `check_platforms`' output shows pyright checking the tree in every platform view: each view's block holds a pyright count line."""
    blocks = VIEW.split(output)[1:]
    return len(blocks) == len(pyright_gate.PLATFORMS) and all(SUMMARY.search(block) for block in blocks)


def _reported(tree: Path, fingerprint: str) -> dict | None:
    """The stored failure of `fingerprint`'s closure, or None when the stored one is of another closure or there is none."""
    try:
        recorded = json.loads((tree / REPORTED).read_text())
    except OSError, ValueError:
        return None
    if not isinstance(recorded, dict) or recorded.get("fingerprint") != fingerprint:
        return None
    if not isinstance(recorded.get("output"), str) or not isinstance(recorded.get("told"), list):
        return None
    return recorded


def _write_reported(tree: Path, recorded: dict | None) -> None:
    """Store `recorded` as the tree's failure, or delete the stored one for None; the caller holds `REPORTED_LOCK`, so one temporary name serves every writer, and the next write replaces one that a killed writer left."""
    path = tree / REPORTED
    if recorded is None:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(recorded) + "\n")
    os.replace(temporary, path)


def _tell(tree: Path, recorded: dict, key: str, continuing: bool) -> dict | None:
    """Give a stored failure to the agent `key` and return the hook's output; the caller holds `REPORTED_LOCK`. An agent not yet told gets a block with the errors as its reason and is added to the agents told. An agent already told gets nothing, and a continuation's errors go to the user."""
    if key in recorded["told"]:
        return None
    if continuing:
        return {
            "systemMessage": f"pyright found type errors in {tree}. The turn ended with them in place, because a Stop hook had already kept it going; the agent gets them at its next stop unless the tree is green by then.\n{recorded['output']}"
        }
    _write_reported(tree, {**recorded, "told": [*recorded["told"], key]})
    return {
        "decision": "block",
        "reason": f"pyright found type errors in {tree}. The check covers the whole tree, so some may come from another agent or an earlier turn: fix the ones in files this turn changed, and report the rest.\n{recorded['output']}",
    }


def _answer_without_a_check(
    tree: Path, fingerprint: str, key: str, continuing: bool
) -> tuple[dict | None] | None:
    """The hook's output for a stop that needs no check, because its closure is green or its failure is stored, in a one-element tuple; None when the stop needs a check."""
    if _green(fingerprint):
        return (None,)
    with _locked(tree / REPORTED_LOCK):
        recorded = _reported(tree, fingerprint)
        if recorded is not None:
            return (_tell(tree, recorded, key, continuing),)
    return None


def check_tree(tree: Path, event: dict) -> dict | None:
    """Check `tree`, the checkout this module runs from, for one stop and return the hook's output, None for none. The module docstring says when the check is skipped and what reaches the agent or the user."""
    before = _fingerprint(tree)
    if before is None:
        return None
    key = agent_key(event)
    continuing = event.get("stop_hook_active") is True
    answer = _answer_without_a_check(tree, before, key, continuing)
    if answer is not None:
        return answer[0]
    deadline = time.monotonic() + CHECK_WAIT
    with contextlib.ExitStack() as locks:
        for lock in (CHECK_LOCK, cycle_paths.PYRIGHT_LOCK):
            if not locks.enter_context(_locked(lock, wait=max(0.0, deadline - time.monotonic()))):
                return {
                    "systemMessage": f"pyright did not check {tree}: another type check held its lock for {CHECK_WAIT:.0f} s. The next stop tries again."
                }
        answer = _answer_without_a_check(tree, before, key, continuing)
        if answer is not None:
            return answer[0]
        output = io.StringIO()
        try:
            with contextlib.redirect_stdout(output):
                returncode = pyright_gate.check_platforms(tree)
        except OSError as error:
            return {"systemMessage": f"pyright could not start in {tree}: {error}"}
        if returncode not in (0, 1) or (returncode == 1 and not counted_in_every_view(output.getvalue())):
            return {
                "systemMessage": f"pyright could not check {tree} (exit {returncode}); nothing was recorded, and the next stop tries again.\n{output.getvalue()}"
            }
        pyright_gate.conclude(tree, before, returncode)
        with _locked(tree / REPORTED_LOCK):
            if returncode == 0:
                _write_reported(tree, None)
                return None
            recorded = {"fingerprint": before, "output": output.getvalue(), "told": []}
            _write_reported(tree, recorded)
            return _tell(tree, recorded, key, continuing)


def _hand_over(tree: Path, payload: str, root: Path) -> dict | None:
    """Run `tree`'s own copy of this module on the stop, in `tree`, and return the output it printed. A copy that fails to start, exits nonzero with no JSON on stdout, or prints something on stdout that is not JSON gives the user its exit code and what it printed, and never blocks the stop. Its `uv` uses `root`'s cache unless `UV_CACHE_DIR` names one, as the `SessionStart` hook has Bash commands in a session do, and it gets no `VIRTUAL_ENV`, which names `root`'s environment and not the tree's."""
    env = {name: value for name, value in os.environ.items() if name != "VIRTUAL_ENV"}
    env.setdefault("UV_CACHE_DIR", str(root / ".uv-cache"))
    env[HANDED_OVER_ENV] = "1"
    try:
        child = subprocess.run(ARGV, cwd=tree, input=payload, text=True, env=env, capture_output=True)
    except OSError as error:
        return {"systemMessage": f"pyright's hook could not start in {tree}: {error}"}
    try:
        output = json.loads(child.stdout) if child.stdout.strip() else None
    except ValueError:
        output = None
    if isinstance(output, dict):
        return output
    if child.returncode != 0 or child.stdout.strip():
        return {
            "systemMessage": f"pyright's hook could not check {tree} (exit {child.returncode}); the next stop tries again.\n{child.stderr}{child.stdout}"
        }
    return None


def run_hook(payload: str, root: Path = ROOT) -> dict | None:
    """Check the tree of one Stop or SubagentStop event and return the hook's output, None for none: a `decision: "block"` with pyright's output as its `reason` keeps the agent's turn going, and a `systemMessage` reaches only the user. The module docstring says which tree that is and who checks it."""
    try:
        event = json.loads(payload)
    except ValueError:
        return None
    if not isinstance(event, dict):
        return None
    cwd = event.get("cwd")
    tree = worktree_of(Path(cwd) if isinstance(cwd, str) and cwd else root, root)
    if tree is None:
        return None
    if tree == root:
        return check_tree(tree, event)
    if os.environ.get(HANDED_OVER_ENV) or not (tree / HOOK_MODULE).is_file():
        return None
    fingerprint = _fingerprint(tree)
    if fingerprint is None or _green(fingerprint):
        return None
    return _hand_over(tree, payload, root)


def main() -> int:
    """Print the hook's output for the event on stdin, and exit 0 whatever it is."""
    output = run_hook(sys.stdin.read(), ROOT)
    if output is not None:
        json.dump(output, sys.stdout)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
