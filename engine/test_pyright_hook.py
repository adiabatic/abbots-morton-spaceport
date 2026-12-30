"""Tests for `engine/tools/pyright_hook.py`, the Claude Code hook that type-checks a tree when an agent's turn ends: which tree it checks and who checks it, when it skips before any pyright starts, which agent is told what and when, how its check and a `make test` check wait for each other's lock, what reaches only the user, and that `.claude/settings.json` runs it on Stop and SubagentStop and runs no pyright after an edit. Each tree is a git repository under `tmp_path`, and the pyright run is stubbed, because the suite's own pyright run is the real check. Another tree's copy of the hook is stubbed too, or is a `sh` child that fails the way `uv` does; the settings command itself runs for real only against projects `uv` cannot read, where it stops before any Python starts."""

import fcntl
import io
import json
import os
import subprocess
import threading
from collections.abc import Callable
from pathlib import Path

import pytest

from engine.tools import cycle_paths
from engine.tools import pyright_hook as ph

ROOT = Path(__file__).resolve().parent.parent
PYPROJECT = '[tool.pyright]\ninclude = ["src"]\n'
ERROR = "src/a.py:1:1 - error: something is wrong\n1 error, 0 warnings, 0 informations\n"
GREEN = "0 errors, 0 warnings, 0 informations\n"
PLATFORMS = ph.pyright_gate.PLATFORMS
COMMAND = 'cd "$CLAUDE_PROJECT_DIR" && uv run python -m engine.tools.pyright_hook || exit 1'


def _git(root: Path, *args: str) -> None:
    subprocess.run(
        [
            "git",
            "-c",
            "user.name=hook",
            "-c",
            "user.email=hook@example.invalid",
            "-c",
            "commit.gpgsign=false",
            "-c",
            "core.hooksPath=/dev/null",
            *args,
        ],
        cwd=root,
        check=True,
        capture_output=True,
    )


def _project(root: Path) -> Path:
    """A repository whose pyright closure is `src/` plus its pyproject.toml and uv.lock, committed once so a worktree can branch from it."""
    (root / "src").mkdir(parents=True)
    _git(root, "init", "-q")
    _git(root, "config", "core.excludesFile", "/dev/null")
    (root / ".gitignore").write_text("engine/out/\n")
    (root / "pyproject.toml").write_text(PYPROJECT)
    (root / "uv.lock").write_text("")
    (root / "src" / "a.py").write_text("x = 1\n")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "start")
    return root.resolve()


@pytest.fixture
def repo(tmp_path, monkeypatch) -> Path:
    monkeypatch.setattr(ph, "CHECK_LOCK", tmp_path / "pyright-hook.lock")
    monkeypatch.delenv(ph.HANDED_OVER_ENV, raising=False)
    return _project(tmp_path / "repo")


@pytest.fixture
def pyright(monkeypatch):
    """Stub `check_platforms`: each call records the tree it checked, prints `output` under each platform view's line, or one entry of a list per view, and returns `returncode`, which a test sets on the returned object."""

    class Stub:
        returncode = 1
        output: str | list[str] = ERROR
        trees: list[Path] = []
        during: Callable[[Path], object] | None = None

        def __call__(self, tree: Path) -> int:
            self.trees.append(tree)
            views = self.output if isinstance(self.output, list) else [self.output] * len(PLATFORMS)
            for platform, output in zip(PLATFORMS, views, strict=True):
                print(f"pyright, the {platform} view:\n{output}", end="")
            if self.during is not None:
                self.during(tree)
            return self.returncode

    stub = Stub()
    stub.trees = []
    monkeypatch.setattr(ph.pyright_gate, "check_platforms", stub)
    return stub


@pytest.fixture
def handed_over(monkeypatch):
    """Stub `_hand_over`: each call records the tree it would start the tree's own hook in, and returns no output."""
    trees: list[Path] = []

    def hand_over(tree: Path, payload: str, root: Path) -> dict | None:
        trees.append(tree)
        return None

    monkeypatch.setattr(ph, "_hand_over", hand_over)
    return trees


def _event(cwd: Path | str, session: str = "s1", agent: str | None = None, **fields) -> str:
    event = {"hook_event_name": "Stop", "session_id": session, "cwd": str(cwd), "stop_hook_active": False}
    if agent is not None:
        event |= {"hook_event_name": "SubagentStop", "agent_id": agent, "agent_type": "Explore"}
    return json.dumps(event | fields)


def _blocked(output: dict | None) -> bool:
    return output is not None and output.get("decision") == "block"


def _reason(output: dict | None) -> str:
    assert output is not None and output.get("decision") == "block", output
    return output["reason"]


def _message(output: dict | None) -> str:
    assert output is not None and "decision" not in output, output
    return output["systemMessage"]


def test_a_failing_check_blocks_the_stop_with_pyright_s_output_as_the_reason(repo, pyright):
    reason = _reason(ph.run_hook(_event(repo), root=repo))
    assert f"pyright found type errors in {repo}." in reason
    assert "some may come from another agent or an earlier turn" in reason
    assert ERROR in reason
    assert pyright.trees == [repo]


def test_the_hook_prints_its_output_as_json_and_exits_0(repo, pyright, monkeypatch, capsys):
    """A block is the JSON on stdout, never the exit code, and a stop with nothing to say prints nothing."""
    monkeypatch.setattr(ph, "ROOT", repo)
    monkeypatch.setattr(ph.sys, "stdin", io.StringIO(_event(repo)))
    assert ph.main() == 0
    captured = capsys.readouterr()
    assert _blocked(json.loads(captured.out)) and captured.err == ""
    assert ph.main() == 0
    assert capsys.readouterr().out == ""


def test_an_agent_is_told_once_for_the_closure_it_stops_over(repo, pyright):
    """A second stop by the same agent over the closure already reported starts no pyright and says nothing; a change to the closure checks again."""
    assert _blocked(ph.run_hook(_event(repo), root=repo))
    assert ph.run_hook(_event(repo), root=repo) is None
    assert pyright.trees == [repo]
    (repo / "src" / "a.py").write_text("x = 2\n")
    assert _blocked(ph.run_hook(_event(repo), root=repo))
    assert pyright.trees == [repo, repo]


def test_every_agent_that_stops_over_a_failing_closure_is_told_from_the_stored_output(repo, pyright):
    """A subagent's stop does not use up the report: the main agent of its session, and an agent of another session, each get the stored errors once, and no pyright starts for them."""
    assert _blocked(ph.run_hook(_event(repo, agent="a1"), root=repo))
    assert ERROR in _reason(ph.run_hook(_event(repo), root=repo))
    assert _blocked(ph.run_hook(_event(repo, session="s2"), root=repo))
    assert ph.run_hook(_event(repo), root=repo) is None
    assert ph.run_hook(_event(repo, agent="a1"), root=repo) is None
    assert pyright.trees == [repo]


def test_agents_that_stop_at_once_over_a_stored_failure_are_each_told_and_each_recorded(
    repo, pyright, monkeypatch
):
    """The told list is read and written under the tree's lock: with a pause between each stop's read and its write, no stop's write loses another's."""
    assert _blocked(ph.run_hook(_event(repo), root=repo))
    reported = ph._reported

    def slow(tree: Path, fingerprint: str) -> dict | None:
        recorded = reported(tree, fingerprint)
        threading.Event().wait(0.05)
        return recorded

    monkeypatch.setattr(ph, "_reported", slow)
    agents = [f"a{n}" for n in range(4)]
    results: dict[str, dict | None] = {}
    threads = [
        threading.Thread(
            target=lambda a=agent: results.__setitem__(a, ph.run_hook(_event(repo, agent=a), root=repo))
        )
        for agent in agents
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert all(_blocked(results[agent]) for agent in agents)
    told = json.loads((repo / ph.REPORTED).read_text())["told"]
    assert sorted(told) == sorted(["s1/", *(f"s1/{agent}" for agent in agents)])
    assert not list((repo / ph.REPORTED).parent.glob("*.tmp"))
    assert pyright.trees == [repo]


def test_a_stop_hook_continuation_ends_the_turn_shows_the_user_and_leaves_the_agent_untold(repo, pyright):
    """With `stop_hook_active`, a failing check puts pyright's output in a `systemMessage` and does not block, so the hook never blocks two stops in a row, and the agent's next ordinary stop gets the stored errors without a second run."""
    message = _message(ph.run_hook(_event(repo, stop_hook_active=True), root=repo))
    assert f"pyright found type errors in {repo}." in message and ERROR in message
    assert pyright.trees == [repo]
    assert not _blocked(ph.run_hook(_event(repo, stop_hook_active=True), root=repo))
    assert ERROR in _reason(ph.run_hook(_event(repo), root=repo))
    assert ph.run_hook(_event(repo, stop_hook_active=True), root=repo) is None
    assert pyright.trees == [repo]


def test_a_continuation_that_still_fails_after_an_edit_is_given_to_the_agent_at_its_next_stop(repo, pyright):
    assert _blocked(ph.run_hook(_event(repo), root=repo))
    (repo / "src" / "a.py").write_text("x = 2\n")
    pyright.output = "src/a.py:1:1 - error: something else is wrong\n1 error, 0 warnings, 0 informations\n"
    assert "something else is wrong" in _message(ph.run_hook(_event(repo, stop_hook_active=True), root=repo))
    assert "something else is wrong" in _reason(ph.run_hook(_event(repo), root=repo))
    assert pyright.trees == [repo, repo]


def test_a_green_check_is_recorded_where_the_gate_reads_it_and_skips_the_next_stop(repo, pyright):
    pyright.returncode = 0
    pyright.output = GREEN
    assert ph.run_hook(_event(repo), root=repo) is None
    record = json.loads(cycle_paths.PYRIGHT_GREEN.read_text())
    assert record["fingerprint"] == ph.pyright_gate.closure_fingerprint(repo)
    assert ph.run_hook(_event(repo), root=repo) is None
    assert pyright.trees == [repo]


def test_a_gate_green_skips_the_check(repo, pyright):
    """The gate's record over the same closure answers the hook before anything starts."""
    fingerprint = ph.pyright_gate.closure_fingerprint(repo)
    assert fingerprint is not None
    ph.pyright_gate.record_green(cycle_paths.PYRIGHT_GREEN, fingerprint)
    assert ph.run_hook(_event(repo), root=repo) is None
    assert pyright.trees == []


def test_a_change_outside_the_closure_starts_no_pyright(repo, pyright):
    pyright.returncode = 0
    pyright.output = GREEN
    assert ph.run_hook(_event(repo), root=repo) is None
    (repo / "notes.md").write_text("words\n")
    (repo / "src" / "data.yaml").write_text("a: 1\n")
    assert ph.run_hook(_event(repo), root=repo) is None
    assert pyright.trees == [repo]


def test_a_green_is_not_recorded_when_the_closure_changed_while_pyright_ran(repo, pyright):
    pyright.returncode = 0
    pyright.output = GREEN
    pyright.during = lambda tree: (tree / "src" / "b.py").write_text("y = 1\n")
    assert ph.run_hook(_event(repo), root=repo) is None
    assert not cycle_paths.PYRIGHT_GREEN.exists()


def test_a_failure_is_stored_under_the_closure_pyright_checked(repo, pyright):
    """A file added while pyright ran leaves the failure keyed on the closure from before the run, so the next stop, whose closure holds the new file, checks again."""
    before = ph.pyright_gate.closure_fingerprint(repo)
    pyright.during = lambda tree: (tree / "src" / "b.py").write_text("y = 1\n")
    assert _blocked(ph.run_hook(_event(repo), root=repo))
    assert json.loads((repo / ph.REPORTED).read_text())["fingerprint"] == before
    pyright.during = None
    assert _blocked(ph.run_hook(_event(repo), root=repo))
    assert pyright.trees == [repo, repo]


def test_a_green_check_clears_the_stored_failure(repo, pyright):
    assert _blocked(ph.run_hook(_event(repo), root=repo))
    assert (repo / ph.REPORTED).exists()
    (repo / "src" / "a.py").write_text("x = 2\n")
    pyright.returncode = 0
    pyright.output = GREEN
    assert ph.run_hook(_event(repo), root=repo) is None
    assert not (repo / ph.REPORTED).exists()


@pytest.mark.parametrize(
    ("returncode", "output"),
    [
        (1, "error: Failed to download\n"),
        (2, "error: Failed to download\n"),
        (3, "error: Failed to download\n"),
        (4, "error: Failed to download\n"),
        (1, ["error: Failed to download\n", GREEN]),
        (1, [GREEN, "error: Failed to download\n"]),
    ],
)
def test_a_check_that_could_not_run_reaches_only_the_user_and_records_nothing(
    repo, pyright, returncode, output
):
    """A view that printed no count line was not type-checked, even when the other view's count line is there."""
    pyright.returncode = returncode
    pyright.output = output
    message = _message(ph.run_hook(_event(repo), root=repo))
    assert (
        f"pyright could not check {repo} (exit {returncode})" in message and "Failed to download" in message
    )
    assert not (repo / ph.REPORTED).exists()
    assert not _blocked(ph.run_hook(_event(repo), root=repo))
    assert pyright.trees == [repo, repo]


def test_a_pyproject_that_does_not_parse_is_left_alone(repo, pyright):
    (repo / "pyproject.toml").write_text("[tool.pyright\n")
    assert ph.run_hook(_event(repo), root=repo) is None
    assert pyright.trees == []


def test_a_stop_that_waited_for_another_check_reads_the_records_again(repo, pyright, monkeypatch):
    """While another hook holds the machine's check lock over the same closure, a stop waits, and when that hook has stored its failure, the stop gives it to its agent and starts no pyright. The record is written only after the stop's first look found nothing, so the stop can only find it on its second."""
    fingerprint = ph.pyright_gate.closure_fingerprint(repo)
    first_look = threading.Event()
    answer = ph._answer_without_a_check

    def looked(*args):
        found = answer(*args)
        first_look.set()
        return found

    monkeypatch.setattr(ph, "_answer_without_a_check", looked)
    results: list[dict | None] = []
    fd = os.open(ph.CHECK_LOCK, os.O_RDWR | os.O_CREAT, 0o644)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        waiter = threading.Thread(target=lambda: results.append(ph.run_hook(_event(repo), root=repo)))
        waiter.start()
        assert first_look.wait(timeout=30)
        ph._write_reported(repo, {"fingerprint": fingerprint, "output": ERROR, "told": ["s0/"]})
    finally:
        os.close(fd)
    waiter.join(timeout=30)
    assert len(results) == 1 and ERROR in _reason(results[0])
    assert pyright.trees == []


def test_a_stop_that_waits_too_long_for_another_check_skips_its_own_and_tells_the_user(
    repo, pyright, monkeypatch
):
    monkeypatch.setattr(ph, "CHECK_WAIT", 0.3)
    fd = os.open(ph.CHECK_LOCK, os.O_RDWR | os.O_CREAT, 0o644)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        message = _message(ph.run_hook(_event(repo), root=repo))
    finally:
        os.close(fd)
    assert f"pyright did not check {repo}" in message
    assert pyright.trees == [] and not (repo / ph.REPORTED).exists()


def test_a_stop_that_waited_for_a_gate_s_check_skips_on_its_green(repo, pyright, monkeypatch):
    """A `make test` or `make test-engine` check holds the type check's lock until its process exits and records its green. A stop that overlaps it waits for that lock and, finding the green, starts no pyright."""
    fingerprint = ph.pyright_gate.closure_fingerprint(repo)
    assert fingerprint is not None
    first_look = threading.Event()
    answer = ph._answer_without_a_check

    def looked(*args):
        found = answer(*args)
        first_look.set()
        return found

    monkeypatch.setattr(ph, "_answer_without_a_check", looked)
    results: list[dict | None] = []
    cycle_paths.PYRIGHT_LOCK.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(cycle_paths.PYRIGHT_LOCK, os.O_RDWR | os.O_CREAT, 0o644)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        waiter = threading.Thread(target=lambda: results.append(ph.run_hook(_event(repo), root=repo)))
        waiter.start()
        assert first_look.wait(timeout=30)
        ph.pyright_gate.record_green(cycle_paths.PYRIGHT_GREEN, fingerprint)
    finally:
        os.close(fd)
    waiter.join(timeout=30)
    assert results == [None]
    assert pyright.trees == []


def test_a_gate_check_that_begins_during_a_stop_s_check_skips_on_its_green(repo, pyright, capsys):
    """The stop's check holds the type check's lock, so a gate that begins its check meanwhile waits for it and skips on the green the stop records."""
    pyright.returncode = 0
    pyright.output = GREEN
    gates: list[ph.pyright_gate.Check | None] = []
    pyright.during = lambda tree: gates.append(
        ph.pyright_gate.begin({ph.pyright_gate.PYRIGHT_ENV: "1"}, repo)
    )
    assert ph.run_hook(_event(repo), root=repo) is None
    assert pyright.trees == [repo]
    [gate] = gates
    assert gate is not None and gate._waiter is not None
    assert gate.wait() == 0 and gate.process is None
    assert "pyright: SKIPPED" in capsys.readouterr().out


def test_a_stop_that_waits_too_long_for_a_gate_s_check_skips_its_own_and_tells_the_user(
    repo, pyright, monkeypatch
):
    monkeypatch.setattr(ph, "CHECK_WAIT", 0.3)
    cycle_paths.PYRIGHT_LOCK.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(cycle_paths.PYRIGHT_LOCK, os.O_RDWR | os.O_CREAT, 0o644)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        message = _message(ph.run_hook(_event(repo), root=repo))
    finally:
        os.close(fd)
    assert f"pyright did not check {repo}" in message
    assert pyright.trees == [] and not (repo / ph.REPORTED).exists()


def test_an_input_without_a_cwd_checks_the_checkout_the_hook_runs_from(repo, pyright):
    assert _blocked(ph.run_hook(json.dumps({"session_id": "s1"}), root=repo))
    assert pyright.trees == [repo]


def test_a_worktree_is_handed_to_its_own_copy_of_the_hook(repo, pyright, handed_over, tmp_path):
    """The input's `cwd` follows the agent into a worktree it entered, and that worktree's own hook checks it, from a `cwd` anywhere inside it."""
    other = tmp_path / "lane"
    _git(repo, "worktree", "add", "-q", "--detach", str(other))
    other = other.resolve()
    (other / ph.HOOK_MODULE).parent.mkdir(parents=True)
    (other / ph.HOOK_MODULE).write_text("")
    (other / "src" / "deep").mkdir()
    assert ph.run_hook(_event(other / "src" / "deep"), root=repo) is None
    assert handed_over == [other]
    assert pyright.trees == []


def test_a_worktree_whose_closure_matches_the_checkout_s_green_is_not_handed_over(
    repo, pyright, handed_over, tmp_path
):
    """Equal fingerprints mean the same sources, the hook's and the gate's among them, so a fresh worktree of a green checkout starts nothing."""
    pyright.returncode = 0
    pyright.output = GREEN
    assert ph.run_hook(_event(repo), root=repo) is None
    other = tmp_path / "lane"
    _git(repo, "worktree", "add", "-q", "--detach", str(other))
    other = other.resolve()
    (other / ph.HOOK_MODULE).parent.mkdir(parents=True)
    (other / ph.HOOK_MODULE).write_text("")
    assert ph.run_hook(_event(other), root=repo) is None
    assert handed_over == []
    (other / "src" / "a.py").write_text("x = 2\n")
    assert ph.run_hook(_event(other), root=repo) is None
    assert handed_over == [other]
    assert pyright.trees == [repo]


def test_a_worktree_without_the_hook_or_reached_by_a_handed_over_hook_is_left_alone(
    repo, pyright, handed_over, tmp_path, monkeypatch
):
    other = tmp_path / "lane"
    _git(repo, "worktree", "add", "-q", "--detach", str(other))
    other = other.resolve()
    assert ph.run_hook(_event(other), root=repo) is None
    (other / ph.HOOK_MODULE).parent.mkdir(parents=True)
    (other / ph.HOOK_MODULE).write_text("")
    monkeypatch.setenv(ph.HANDED_OVER_ENV, "1")
    assert ph.run_hook(_event(other), root=repo) is None
    assert handed_over == []
    assert pyright.trees == []


def test_a_handed_over_hook_checks_its_own_tree_and_records_inside_it(repo, pyright, tmp_path, monkeypatch):
    """The copy started in a worktree is that worktree's checkout, so it checks there and keeps its records there."""
    other = tmp_path / "lane"
    _git(repo, "worktree", "add", "-q", "--detach", str(other))
    other = other.resolve()
    monkeypatch.setenv(ph.HANDED_OVER_ENV, "1")
    assert f"in {other}." in _reason(ph.run_hook(_event(other), root=other))
    assert pyright.trees == [other]
    assert (other / ph.REPORTED).exists() and not (repo / ph.REPORTED).exists()


@pytest.mark.parametrize("cache", [None, "/somewhere/uv-cache"])
def test_the_handover_runs_the_tree_s_hook_in_the_tree_with_the_checkout_s_uv_cache(repo, monkeypatch, cache):
    calls: list[dict] = []
    block = {"decision": "block", "reason": "errors"}

    def run(argv, **kwargs):
        calls.append({"argv": argv, **kwargs})
        return subprocess.CompletedProcess(
            argv, 0, stdout=json.dumps(block), stderr="Creating virtual environment\n"
        )

    monkeypatch.setattr(ph.subprocess, "run", run)
    monkeypatch.setenv("VIRTUAL_ENV", str(repo / ".venv"))
    if cache is None:
        monkeypatch.delenv("UV_CACHE_DIR", raising=False)
    else:
        monkeypatch.setenv("UV_CACHE_DIR", cache)
    tree = Path("/elsewhere/lane")
    assert ph._hand_over(tree, "{}", repo) == block
    [call] = calls
    assert call["argv"] == ph.ARGV and call["cwd"] == tree and call["input"] == "{}"
    env = call["env"]
    assert "VIRTUAL_ENV" not in env
    assert env["UV_CACHE_DIR"] == (cache or str(repo / ".uv-cache"))
    assert env[ph.HANDED_OVER_ENV] == "1"


@pytest.mark.parametrize("continuing", [False, True])
def test_a_handed_over_hook_that_uv_cannot_start_never_blocks(repo, monkeypatch, tmp_path, continuing):
    """A child that exits 2 with nothing on stdout, as `uv` does for a worktree whose uv.lock has conflict markers, reaches only the user, at every stop, continuation or not."""
    monkeypatch.setattr(
        ph, "ARGV", ["sh", "-c", "cat >/dev/null; echo 'error: Failed to parse `uv.lock`' >&2; exit 2"]
    )
    for _ in range(3):
        message = _message(ph._hand_over(tmp_path, _event(tmp_path, stop_hook_active=continuing), repo))
        assert "(exit 2)" in message and "Failed to parse `uv.lock`" in message


def test_a_handed_over_hook_that_prints_no_json_never_blocks(repo, monkeypatch, tmp_path):
    monkeypatch.setattr(ph, "ARGV", ["sh", "-c", "cat >/dev/null; echo not json"])
    assert "not json" in _message(ph._hand_over(tmp_path, "{}", repo))
    monkeypatch.setattr(ph, "ARGV", ["sh", "-c", "cat >/dev/null"])
    assert ph._hand_over(tmp_path, "{}", repo) is None


def test_a_cwd_outside_the_repository_is_left_alone(repo, pyright, handed_over, tmp_path):
    """The stranger is a project the hook could check, so only the common-dir comparison leaves it alone."""
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    stranger = _project(tmp_path / "stranger")
    (stranger / ph.HOOK_MODULE).parent.mkdir(parents=True)
    (stranger / ph.HOOK_MODULE).write_text("")
    assert ph.run_hook(_event(elsewhere), root=repo) is None
    assert ph.run_hook(_event(stranger), root=repo) is None
    assert pyright.trees == [] and handed_over == []


@pytest.mark.parametrize("payload", ["", "not json", "[]", '"Stop"'])
def test_an_unreadable_input_is_left_alone(repo, pyright, payload):
    assert ph.run_hook(payload, root=repo) is None
    assert pyright.trees == []


def test_the_agent_key_names_the_session_and_the_subagent():
    assert ph.agent_key({"session_id": "s1"}) == "s1/"
    assert ph.agent_key({"session_id": "s1", "agent_id": "a1"}) == "s1/a1"
    assert ph.agent_key({}) == "/"


def test_the_project_settings_check_types_when_a_turn_ends_and_not_after_an_edit():
    settings = json.loads((ROOT / ".claude" / "settings.json").read_text(encoding="utf-8"))
    hooks = settings["hooks"]
    for event in ("Stop", "SubagentStop"):
        commands = [handler["command"] for group in hooks[event] for handler in group["hooks"]]
        assert commands == [COMMAND], event
    after_edit = [handler["command"] for group in hooks["PostToolUse"] for handler in group["hooks"]]
    assert not any("pyright" in command for command in after_edit)


@pytest.mark.parametrize(
    ("pyproject", "lock"),
    [
        ("[tool.pyright\n", ""),
        ('[project]\nname = "x"\nversion = "0"\n', "<<<<<<< HEAD\nversion = 1\n=======\n>>>>>>> theirs\n"),
    ],
    ids=["pyproject", "uv.lock"],
)
def test_the_settings_command_turns_uv_s_exit_2_into_a_hook_failure_and_not_a_block(
    tmp_path, pyproject, lock
):
    """`uv` exits 2 before the module starts when it cannot read pyproject.toml or uv.lock, and Claude Code takes a hook's exit 2 on Stop as a block; the command's own mapping makes that a non-blocking 1 with nothing on stdout."""
    project = tmp_path / "project with space"
    project.mkdir()
    (project / "pyproject.toml").write_text(pyproject)
    (project / "uv.lock").write_text(lock)
    env = {name: value for name, value in os.environ.items() if name != "VIRTUAL_ENV"} | {
        "CLAUDE_PROJECT_DIR": str(project)
    }
    ran = subprocess.run(
        ["sh", "-c", COMMAND],
        input=_event(project, stop_hook_active=True),
        text=True,
        capture_output=True,
        env=env,
        timeout=120,
    )
    assert ran.returncode == 1 and ran.stdout == "", ran
    assert "Failed to parse" in ran.stderr
