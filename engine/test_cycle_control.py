import json
import os
import signal
import subprocess
import sys
import textwrap
import threading
import time
from pathlib import Path

import pytest

from engine.review import store_lock
from engine.tools import artifact_cycle as ac
from engine.tools import console, cycle_paths, cycle_stop
from engine.tools import cycle_control as cc

REPO_ROOT = Path(__file__).resolve().parents[1]

# A stand-in for a pass's driver, saved as `artifact_cycle.py` so its command line reads as a cycle's (`cc.is_cycle_process`). It takes the pass lock at argv[1] and writes its pid there as `artifact_cycle.pass_lock` does, starts a sleeping child in its own process group and, with a third argument, a land in a session of its own that inherits the lock and writes the marker at argv[2] when it finishes, then prints `ready` and waits to be signaled.
FAKE_PASS = textwrap.dedent("""
    import os, subprocess, sys, time
    sys.path.insert(0, {root!r})
    from engine.review import store_lock

    with store_lock.hold_flock(sys.argv[1]) as fd:
        os.ftruncate(fd, 0)
        os.pwrite(fd, f"{{os.getpid()}}\\n".encode(), 0)
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"])
        if len(sys.argv) > 2:
            land = subprocess.Popen(
                [sys.executable, "-c", "import sys, time; time.sleep(1.5); open(sys.argv[1], 'w').close()", sys.argv[2]],
                start_new_session=True,
                pass_fds=(fd,),
            )
        print(child.pid, flush=True)
        time.sleep(600)
    """)


def _fake_pass(tmp_path: Path, *extra: str, new_session: bool) -> tuple[subprocess.Popen, int]:
    script = tmp_path / "artifact_cycle.py"
    script.write_text(FAKE_PASS.format(root=str(REPO_ROOT)))
    proc = subprocess.Popen(
        [sys.executable, str(script), str(cc.pass_lock_path()), *extra],
        stdout=subprocess.PIPE,
        text=True,
        start_new_session=new_session,
    )
    assert proc.stdout is not None
    child = int(proc.stdout.readline())
    threading.Thread(target=proc.wait, daemon=True).start()
    return proc, child


def _gone(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    return cc.process_table().get(pid, cc.Proc(pid, 0, 0, True)).zombie


def test_the_harness_is_named_by_its_own_markers_only():
    """Claude Code and Codex each set a variable on every command they run; CODEX_HOME is the user's own setting, which a terminal can carry."""
    assert cc.agent_harness({"CLAUDECODE": "1"}) == "Claude Code"
    assert cc.agent_harness({"CODEX_THREAD_ID": "t-1"}) == "Codex"
    assert cc.agent_harness({"CODEX_SANDBOX": "seatbelt"}) == "Codex"
    assert cc.agent_harness({"CODEX_HOME": "/somewhere", "CLAUDECODE": ""}) is None


def test_a_process_is_bound_to_its_shell_unless_it_leads_a_session_or_ignores_sighup():
    assert cc.shell_bound(pid=10, sid=5, sighup=signal.SIG_DFL) is True
    assert cc.shell_bound(pid=5, sid=5, sighup=signal.SIG_DFL) is False
    assert cc.shell_bound(pid=10, sid=5, sighup=signal.SIG_IGN) is False

    probe = "from engine.tools import cycle_control as c; print(c.shell_bound())"
    # The suite itself may run with SIGHUP ignored, as it does under a detached pass, so a child standing for a shell's restores the default first.
    plain = f"import signal; signal.signal(signal.SIGHUP, signal.SIG_DFL); {probe}"

    def bound(argv, **kw) -> str:
        return subprocess.run(
            argv, cwd=REPO_ROOT, capture_output=True, text=True, check=True, **kw
        ).stdout.strip()

    assert bound([sys.executable, "-c", plain]) == "True"
    assert bound([sys.executable, "-c", plain], start_new_session=True) == "False"
    assert bound(["nohup", sys.executable, "-c", probe], stdin=subprocess.DEVNULL) == "False"


def test_the_foreground_refusal_names_the_harness_the_stages_and_the_detached_commands():
    text = cc.foreground_refusal_text(
        "Claude Code",
        ["run_build", "gate:conform"],
        ["--fresh", "--recipe-serves", "--pool-policy", "a b"],
        recipe_serves=True,
    )
    assert "Claude Code" in text and "run_build and gate:conform" in text
    assert "make artifact-cycle ARGS='--detach --fresh --pool-policy '\"'\"'a b'\"'\"''" in text
    assert "    make cycle-wait" in text
    assert "make review-cycle SERVE=bg" in text
    assert "make review-cycle" not in cc.foreground_refusal_text(
        "Codex", ["run_build"], [], recipe_serves=False
    )
    assert cc.detach_command(["--foreground"]) == "make artifact-cycle ARGS=--detach"


def test_review_cycle_without_serve_refuses_a_caller_that_waits_for_it():
    """A person at a terminal is never refused, and any SERVE value passes."""
    assert cc.serve_refusal("", env={}, stdin_tty=True) is None
    assert cc.serve_refusal("bg", env={"CLAUDECODE": "1"}, stdin_tty=False) is None
    assert cc.serve_refusal("fg", env={}, stdin_tty=False) is None
    for env, tty, caller in (({"CLAUDECODE": "1"}, True, "Claude Code"), ({}, False, "no terminal")):
        refusal = cc.serve_refusal("", env=env, stdin_tty=tty)
        assert refusal is not None
        assert caller in refusal and "SERVE=bg" in refusal and "SERVE=0" in refusal


def test_the_serve_guard_exits_two_with_its_message(monkeypatch, capsys):
    monkeypatch.setenv("CLAUDECODE", "1")
    assert cc.main(["serve-guard", ""]) == 2
    assert "SERVE=0" in capsys.readouterr().out
    assert cc.main(["serve-guard", "0"]) == 0


def test_a_detached_pass_keeps_the_mac_awake_and_runs_under_nohup_elsewhere():
    assert cc.detach_argv(["x", "y"], platform="darwin") == [cc.CAFFEINATE, "-i", "nohup", "x", "y"]
    assert cc.detach_argv(["x", "y"], platform="linux") == ["nohup", "x", "y"]


def test_detach_starts_the_pass_in_its_own_session_and_records_it(tmp_path, monkeypatch):
    """The detached process leads a session of its own, ignores SIGHUP, reads /dev/null and writes to the log, and its pid is the one recorded, since every wrapper execs the command."""
    facts = tmp_path / "facts.json"
    script = (
        "import json, os, signal, sys\n"
        "print('started', flush=True)\n"
        "json.dump({'pid': os.getpid(), 'sid': os.getsid(0), 'hup': signal.getsignal(signal.SIGHUP) == signal.SIG_IGN, 'stdin': sys.stdin.read()}, open(sys.argv[1], 'w'))\n"
    )
    lines: list[str] = []
    monkeypatch.setattr(cc, "pass_state", lambda: cc.PassState(None, ()))
    assert cc.detach(["--fresh"], command=[sys.executable, "-c", script, str(facts)], out=lines.append) == 0
    deadline = time.monotonic() + 30
    while not (facts.exists() and facts.read_text()):
        assert time.monotonic() < deadline
        time.sleep(0.05)
    seen = json.loads(facts.read_text())
    record = json.loads(cc.detached_record().read_text())
    assert record["pid"] == seen["pid"] == seen["sid"]
    assert record["argv"] == ["--fresh"]
    assert seen["hup"] is True and seen["stdin"] == ""
    while not _gone(seen["pid"]):
        assert time.monotonic() < deadline
        time.sleep(0.05)
    assert "started" in cc.detached_log().read_text()
    assert any("make cycle-wait" in line for line in lines)
    assert any("make cycle-stop" in line for line in lines)
    assert any(str(cc.detached_log()) in line for line in lines)


def test_detach_refuses_beside_a_running_pass_and_under_review_cycle(monkeypatch):
    lines: list[str] = []
    monkeypatch.setattr(cc.subprocess, "Popen", lambda *a, **k: pytest.fail("started a pass"))
    assert cc.detach([], recipe_serves=True, out=lines.append) == 1
    assert "make review-cycle SERVE=bg" in lines[-1]
    monkeypatch.setattr(cc, "pass_state", lambda: cc.PassState("4242", (4242,)))
    assert cc.detach([], out=lines.append) == 1
    assert "Pass 4242 is running" in lines[-1] and "make cycle-stop" in lines[-1]


def test_run_records_the_pass_status_for_wait(monkeypatch):
    """The detached process records how the pass ended, a refusal's SystemExit included, so `wait` can exit with it."""
    monkeypatch.setattr(sys, "argv", list(sys.argv))
    previous = signal.getsignal(signal.SIGTERM)
    try:
        monkeypatch.setattr(ac, "main", lambda argv: 3 if argv == ["--fresh"] else pytest.fail(str(argv)))
        assert cc.main(["run", "--", "--fresh"]) == 3
        assert json.loads(cc.detached_status().read_text())["status"] == 3
        assert sys.argv[1:] == ["--fresh"]

        def refuse(argv):
            raise SystemExit("refused")

        monkeypatch.setattr(ac, "main", refuse)
        with pytest.raises(SystemExit):
            cc.run([])
        status = json.loads(cc.detached_status().read_text())
        assert status["status"] == 1 and status["pid"] == os.getpid()
        for stop, code in ((KeyboardInterrupt(), 130), (cycle_stop.CycleStopped(signal.SIGTERM), 143)):

            def stopped(_argv, stop=stop):
                raise stop

            monkeypatch.setattr(ac, "main", stopped)
            with pytest.raises(KeyboardInterrupt):
                cc.run([])
            assert json.loads(cc.detached_status().read_text())["status"] == code
    finally:
        signal.signal(signal.SIGTERM, previous)


def test_the_closing_block_starts_at_the_summary_banner(tmp_path):
    log = tmp_path / "terminal.log"
    log.write_text(
        "plan\nstep\n---- ARTIFACT CYCLE SUMMARY ----\n  1  build  ok\n  review diff : 3\n\nCycle complete.\n\n\n"
    )
    assert cc.closing_block(log) == [
        "---- ARTIFACT CYCLE SUMMARY ----",
        "  1  build  ok",
        "  review diff : 3",
        "",
        "Cycle complete.",
    ]
    log.write_text("".join(f"line {n}\n" for n in range(30)))
    assert cc.closing_block(log) == [f"line {n}" for n in range(10, 30)]


def test_a_summary_gives_the_status_the_driver_exited_with():
    assert cc.summary_status({"exit": "ok"}) == 0
    assert cc.summary_status({"exit": "failed", "failures": ["x"]}) == 1
    assert (
        cc.summary_status({"exit": "interrupted", "failures": ["SIGTERM: terminated 2 child process(es)"]})
        == 143
    )
    assert cc.summary_status({"exit": "interrupted", "failures": []}) == 130


def _summary(finished_at: str, exit_kind: str, log_dir: Path) -> None:
    cycle_paths.CYCLE_SUMMARY.parent.mkdir(parents=True, exist_ok=True)
    cycle_paths.CYCLE_SUMMARY.write_text(
        json.dumps({"finished_at": finished_at, "exit": exit_kind, "failures": [], "log_dir": str(log_dir)})
    )


def test_the_last_outcome_is_the_newer_of_the_detached_pass_and_the_cycle_summary(tmp_path):
    assert cc.last_outcome() is None
    _summary("2026-12-04T10:00:00Z", "failed", tmp_path / "run")
    outcome = cc.last_outcome()
    assert (
        outcome is not None and outcome.status == 1 and outcome.log == tmp_path / "run" / console.TERMINAL_LOG
    )
    cc._write_json(
        cc.detached_record(), {"pid": 7, "argv": [], "log": str(tmp_path / "d.log"), "started": ""}
    )
    cc._write_json(cc.detached_status(), {"pid": 7, "status": 2, "ended": "2026-12-04T10:00:05Z"})
    outcome = cc.last_outcome()
    assert outcome is not None and (outcome.pid, outcome.status) == (7, 2)
    _summary("2026-12-04T10:01:00Z", "ok", tmp_path / "run")
    outcome = cc.last_outcome()
    assert outcome is not None and (outcome.pid, outcome.status) == (None, 0)


def test_wait_polls_until_the_pass_is_over_and_exits_with_its_status(tmp_path, monkeypatch):
    states = iter([cc.PassState("7", (7,)), cc.PassState("7", (7,)), cc.PassState(None, ())])
    monkeypatch.setattr(cc, "pass_state", lambda: next(states))
    monkeypatch.setattr(cc, "liveness", lambda: "newest step log 04-gate-conform.log, written 2.0s ago")
    log = tmp_path / "d.log"
    log.write_text(
        "---- ARTIFACT CYCLE SUMMARY ----\n  review diff : 3 unaccepted changes\n\nCYCLE FAILED:\n  - gate:conform\n"
    )
    monkeypatch.setattr(cc, "last_outcome", lambda: cc.Outcome(7, 1, log, "9999-12-31T00:00:00Z"))
    lines: list[str] = []
    assert cc.wait(out=lines.append, sleep=lambda s: None) == 1
    assert lines[0].startswith("Waiting for pass 7 to finish; newest step log 04-gate-conform.log")
    assert "  review diff : 3 unaccepted changes" in lines
    assert lines[-1].startswith("(pass 7 ended at") and "exit status 1" in lines[-1]


def test_wait_gives_up_at_its_timeout_while_the_pass_runs(monkeypatch):
    monkeypatch.setattr(cc, "pass_state", lambda: cc.PassState("7", (7,)))
    monkeypatch.setattr(cc, "liveness", lambda: "newest step log 02-build.log, written 1.0s ago")
    ticks = iter(range(0, 10_000, 30))
    lines: list[str] = []
    assert (
        cc.wait(timeout=540, out=lines.append, clock=lambda: float(next(ticks)), sleep=lambda s: None) == 124
    )
    assert "still running after 9m00s" in lines[-1] and "make cycle-wait" in lines[-1]


def test_wait_with_no_pass_running_reports_the_last_one(tmp_path, monkeypatch):
    monkeypatch.setattr(cc, "pass_state", lambda: cc.PassState(None, ()))
    lines: list[str] = []
    assert cc.wait(out=lines.append) == 0
    assert lines == ["No pass is running.", "No pass has finished here."]
    _summary("2026-12-04T10:00:00Z", "failed", tmp_path)
    assert cc.wait(out=lines.append) == 1


def test_wait_after_a_detached_pass_was_killed_reports_it_and_not_the_pass_before(tmp_path):
    """The pass before went green. The detached one was killed before anyone waited for it, so it recorded nothing, and `make cycle-wait` fails and names its log. Once a later pass finishes, that one is reported."""
    _summary("2026-12-04T10:00:00Z", "ok", tmp_path)
    lines: list[str] = []
    # The marker comment makes `pass_state` take the process for a pass while it lives.
    command = [sys.executable, "-c", "import time; time.sleep(600)  # artifact_cycle.py"]
    assert cc.detach([], command=command, out=lines.append) == 0
    pid = json.loads(cc.detached_record().read_text())["pid"]
    os.kill(pid, signal.SIGKILL)
    os.waitpid(pid, 0)
    lines.clear()
    assert cc.wait(out=lines.append) == 1
    assert lines == [
        "No pass is running.",
        f"The pass ended without recording how; its output is in {cc.detached_log()}.",
    ]
    _summary("9999-12-31T00:00:00Z", "ok", tmp_path)
    assert cc.wait(out=lines.append) == 0


def test_a_harness_wait_returns_before_the_harness_cap(monkeypatch):
    seen: list[float | None] = []
    monkeypatch.setattr(cc, "wait", lambda timeout=None: seen.append(timeout) or 0)
    monkeypatch.setenv("CLAUDECODE", "1")
    assert cc.main(["wait"]) == 0
    monkeypatch.delenv("CLAUDECODE")
    for name, _ in cc.HARNESS_MARKERS:
        monkeypatch.delenv(name, raising=False)
    assert cc.main(["wait"]) == 0
    assert cc.main(["wait", "--timeout", "60"]) == 0
    assert seen == [cc.HARNESS_WAIT_S, None, 60.0]


def test_wait_blocks_until_a_real_pass_lets_go_of_the_lock(tmp_path):
    """A pass that holds the lock is waited for by its pid, and `wait` returns once it exits."""
    proc, _child = _fake_pass(tmp_path, new_session=True)
    try:
        assert cc.pass_state().pids == (proc.pid,)
        threading.Timer(0.5, lambda: os.killpg(proc.pid, signal.SIGTERM)).start()
        lines: list[str] = []
        assert cc.wait(out=lines.append, poll_s=0.05) == 1
        assert lines[0].startswith(f"Waiting for pass {proc.pid}")
        assert cc.pass_state().busy is False
    finally:
        with_group_gone(proc)


def with_group_gone(proc: subprocess.Popen) -> None:
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError, PermissionError:
        pass


def test_stop_ends_a_detached_pass_by_its_group_and_waits_for_its_land(tmp_path):
    """A pass that leads its process group is stopped with one signal to the group, which reaches its children; the land, in a session of its own, is never signaled, and `stop` returns only once it has finished and let go of the lock."""
    marker = tmp_path / "landed"
    proc, child = _fake_pass(tmp_path, str(marker), new_session=True)
    try:
        lines: list[str] = []
        assert cc.stop(out=lines.append, poll_s=0.05) == 0
        assert lines[0] == f"Sent SIGTERM to pass {proc.pid}'s process group."
        assert marker.exists()
        assert _gone(proc.pid) and _gone(child)
        assert store_lock.holder(cc.pass_lock_path()) is None
        assert "The pass has stopped." in lines
    finally:
        with_group_gone(proc)


def test_stop_never_signals_the_shells_process_group(tmp_path):
    """A pass in the caller's own process group, as one started from a shell without job control is, gets the signal on its pid and its descendants, and the group, this test's process among it, does not."""
    proc, child = _fake_pass(tmp_path, new_session=False)
    try:
        assert os.getpgid(proc.pid) == os.getpgrp()
        lines: list[str] = []
        assert cc.stop(out=lines.append, poll_s=0.05) == 0
        assert (
            lines[0]
            == f"Sent SIGTERM to pass {proc.pid} and its 1 descendant(s) in its shell's process group."
        )
        assert _gone(proc.pid) and _gone(child)
    finally:
        for pid in (proc.pid, child):
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass


def test_stop_leaves_a_lock_holder_that_is_no_pass_alone(monkeypatch):
    monkeypatch.setattr(cc, "pass_state", lambda: cc.PassState(str(os.getpid()), ()))
    monkeypatch.setattr(os, "killpg", lambda *a: pytest.fail("signaled"))
    lines: list[str] = []
    assert cc.stop(out=lines.append) == 1
    assert "which is no cycle pass, so nothing was stopped" in lines[-1]


def test_stop_names_what_outlives_its_timeout(monkeypatch):
    monkeypatch.setattr(cc, "pass_state", lambda: cc.PassState("7", (7,)))
    monkeypatch.setattr(cc, "process_table", lambda: {7: cc.Proc(7, 1, 7, False), 8: cc.Proc(8, 7, 7, False)})
    monkeypatch.setattr(cc.os, "killpg", lambda pgid, signum: None)
    monkeypatch.setattr(cc.store_lock, "holder", lambda path: "7")
    ticks = iter(range(10_000))
    lines: list[str] = []
    assert cc.stop(timeout=3, out=lines.append, clock=lambda: float(next(ticks)), sleep=lambda s: None) == 1
    assert "`kill -KILL 7 8`" in lines[-1]
