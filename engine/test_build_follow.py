"""How a command that starts kernels and replaces a build's files is run to its end (`build_exec.follow`), with a shell script in the program's place: the lines handed on as they come, the message of a run that fails, a run that is stopped, one that has to be killed, one something it started outlives, and a stop of this process. The program's side of a stop is its own tests' (`engine/build-blood/interrupted_tests.blood`)."""

from __future__ import annotations

import os
import signal
import sys
import threading
import time
from pathlib import Path

import pytest

from engine.pipeline import build_exec
from engine.tools import ams_program


@pytest.fixture
def stand_in(monkeypatch, tmp_path):
    """Puts a shell script in the binary's place, whose text each call replaces."""
    path = tmp_path / "ams"
    monkeypatch.setattr(build_exec, "COMMAND", (str(path),))
    # Another worker's build of the binary itself holds the real one, for as long as the compiler takes.
    monkeypatch.setattr(ams_program, "LOCK_PATH", tmp_path / "relink.lock")

    def put(script: str) -> None:
        path.write_text(f"#!/bin/sh\n{script}\n")
        path.chmod(0o755)

    return put


def follow(say=lambda _line: None, *, timeout=30.0, grace=5.0, env=None):
    return build_exec.follow(["run", "request.json"], say=say, timeout=timeout, grace=grace, env=env)


def starts_first(monkeypatch, flag: Path) -> None:
    """Has a run's limit counted from when the stand-in has written `flag`, which it does once its trap is set, however long a loaded machine takes to start it."""
    started = build_exec.spawn

    def spawn(*args, **named):
        process = started(*args, **named)
        while not (flag.exists() and flag.read_text().endswith("\n")):
            time.sleep(0.02)
        return process

    monkeypatch.setattr(build_exec, "spawn", spawn)


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def test_follow_hands_each_line_on_as_it_comes_and_keeps_the_error_message(stand_in, tmp_path):
    """A line reaches `say` while the run is still going: the stand-in waits for the file the first line's `say` writes. The lines from the one that starts with the binary's name on are the message, whatever the status."""
    seen = tmp_path / "seen"
    stand_in(
        f"echo '[phase] one' >&2\nwhile [ ! -e {seen} ]; do sleep 0.02; done\n"
        "echo '[t] two 1.0s' >&2\necho \"$@\"\necho 'ams: it broke' >&2\necho '[t] of the message' >&2\nexit 101"
    )
    lines: list[str] = []

    def say(line: str) -> None:
        lines.append(line)
        seen.touch()

    ran = follow(say)
    assert lines == ["[phase] one", "[t] two 1.0s"]
    assert (ran.status, ran.stdout, ran.message) == (
        101,
        b"run request.json\n",
        "it broke\n[t] of the message",
    )
    stand_in("echo $GIVEN")
    assert follow(env={"GIVEN": "this"}).stdout == b"this\n"
    stand_in("kill -KILL $$")
    assert follow().status == -signal.SIGKILL


def test_follow_reads_more_than_a_pipe_holds_from_both_streams(stand_in):
    """Neither stream waits for the other to be read."""
    stand_in(
        "i=0; while [ $i -lt 3000 ]; do echo '[t] a line of some fifty characters, to fill the pipe' >&2; echo \"an answer's line of some fifty characters as well....\"; i=$((i+1)); done"
    )
    lines: list[str] = []
    ran = follow(lines.append)
    assert (len(lines), ran.stdout.count(b"\n"), ran.status) == (3000, 3000, 0)


def test_follow_stops_a_run_past_its_limit_and_kills_one_that_does_not_stop(stand_in, monkeypatch, tmp_path):
    """The stop is a SIGTERM, which a run answers in its own time within the grace; one that ignores it is killed. Either way nothing is left running."""
    pid, stopped = tmp_path / "pid", tmp_path / "stopped"
    stand_in(f"trap 'touch {stopped}; exit 143' TERM\necho $$ >{pid}\nwhile :; do sleep 0.05; done")
    starts_first(monkeypatch, pid)
    with pytest.raises(ams_program.RunError, match="gave no answer within 1 seconds on run"):
        follow(timeout=1.0, grace=60.0)
    assert stopped.exists() and not alive(int(pid.read_text()))
    pid.unlink()
    stand_in(f"trap '' TERM\necho $$ >{pid}\nwhile :; do sleep 0.05; done")
    began = time.monotonic()
    with pytest.raises(ams_program.RunError):
        follow(timeout=1.0, grace=0.5)
    assert time.monotonic() - began < 60 and not alive(int(pid.read_text()))


@pytest.mark.parametrize("why", ["past its limit", "a line that cannot be said"])
def test_a_stop_while_a_run_is_being_stopped_kills_one_that_does_not_stop(
    stand_in, stop_dispositions, monkeypatch, tmp_path, why
):
    """The stop lands in the wait a run is given to end in after its SIGTERM, which this one ignores."""
    pid = tmp_path / "pid"
    stand_in(f"trap '' TERM\necho '[phase] one' >&2\necho $$ >{pid}\nwhile :; do sleep 0.05; done")
    starts_first(monkeypatch, pid)
    waited = build_exec.exited_by

    def stopped_in_the_grace(process, deadline):
        if deadline - time.monotonic() > 100:
            os.kill(os.getpid(), signal.SIGTERM)
        return waited(process, deadline)

    monkeypatch.setattr(build_exec, "exited_by", stopped_in_the_grace)

    def say(_line: str) -> None:
        if why != "past its limit":
            raise ValueError("the terminal is gone")

    with pytest.raises(KeyboardInterrupt):
        follow(say, timeout=1.0, grace=600.0)
    assert not alive(int(pid.read_text()))


def test_a_line_that_is_long_in_the_saying_is_not_taken_for_a_pipe_held_open(stand_in, monkeypatch):
    """A paused terminal holds a line for as long as its user likes, after the run has ended too."""
    monkeypatch.setattr(build_exec, "DRAIN_SECONDS", 0.2)
    stand_in("echo '[phase] one' >&2\necho '[phase] two' >&2")
    lines: list[str] = []

    def say(line: str) -> None:
        time.sleep(1.0)
        lines.append(line)

    assert follow(say).status == 0
    assert lines == ["[phase] one", "[phase] two"]


def test_follow_stops_a_run_whose_lines_cannot_be_said(stand_in, tmp_path):
    """The exception `say` raises is the call's, and the run is stopped, not waited out."""
    pid = tmp_path / "pid"
    stand_in(f"echo $$ >{pid}\necho '[phase] one' >&2\nwhile :; do sleep 0.05; done")

    def say(_line: str) -> None:
        raise ValueError("the terminal is gone")

    with pytest.raises(ValueError, match="the terminal is gone"):
        follow(say)
    assert not alive(int(pid.read_text()))


@pytest.mark.parametrize("name", ["SIGINT", "SIGTERM", "SIGHUP"])
def test_follow_passes_a_stop_of_this_process_on(stand_in, stop_dispositions, tmp_path, name):
    """A stop that reaches this process alone stops the run too, and is a `KeyboardInterrupt` here."""
    pid, stopped = tmp_path / "pid", tmp_path / "stopped"
    stand_in(f"trap 'touch {stopped}; exit 143' TERM\necho $$ >{pid}\nwhile :; do sleep 0.05; done")

    def stop() -> None:
        while not pid.exists() or not pid.read_text().strip():
            time.sleep(0.02)
        os.kill(os.getpid(), getattr(signal, name))

    thread = threading.Thread(target=stop, daemon=True)
    thread.start()
    with pytest.raises(KeyboardInterrupt):
        follow()
    thread.join(5)
    assert stopped.exists() and not alive(int(pid.read_text()))


@pytest.mark.parametrize(
    "script",
    ["echo an answer\nsleep 60", "exec >&- 2>&-\nsleep 60"],
    ids=["answers-and-lingers", "closes-its-pipes"],
)
def test_the_limit_bounds_the_exit_too(stand_in, tmp_path, script):
    """A run that answers and lingers, and one that closes its pipes and keeps running, are each stopped at the limit."""
    pid = tmp_path / "pid"
    stand_in(f"echo $$ >{pid}\n{script}")
    began = time.monotonic()
    with pytest.raises(ams_program.RunError, match="gave no answer within 1 seconds on run"):
        follow(timeout=1.0)
    assert time.monotonic() - began < 30 and not alive(int(pid.read_text()))


@pytest.mark.parametrize(
    ("ending", "said"),
    [
        ("exit 0", "ended on run, and something it started still holds its output open"),
        ("sleep 60", "gave no answer within 10 seconds on run"),
    ],
)
def test_a_pipe_a_descendant_holds_open_does_not_hold_the_caller(
    stand_in, monkeypatch, tmp_path, ending, said
):
    """A descendant that keeps the pipes open keeps their readers waiting after the process itself is dead, and the caller gives up on them: `DRAIN_SECONDS` after a process that ended by itself, and as long after one it stopped at its limit."""
    monkeypatch.setattr(build_exec, "DRAIN_SECONDS", 2)
    descendant = tmp_path / "descendant"
    stand_in(f"sleep 40 &\necho $! >{descendant}\n{ending}")
    began = time.monotonic()
    try:
        with pytest.raises(ams_program.RunError) as failed:
            follow(timeout=10.0)
        assert str(failed.value) == f"the build binary {said}"
        assert time.monotonic() - began < (9 if ending == "exit 0" else 30)
    finally:
        os.kill(int(descendant.read_text()), signal.SIGKILL)


class _Interrupting:
    """A trace function that raises KeyboardInterrupt before the `nth` line of `build_exec.follow` that this thread runs once a process has been spawned, as a stop signal's handler does between two of its lines."""

    def __init__(self, nth: int) -> None:
        self._left = nth
        self.process = None
        self.raised_before_the_reap = False

    def __call__(self, frame, event, _argument):
        if frame.f_code is not build_exec.follow.__code__:
            return None
        self.process = frame.f_locals.get("process")
        if event == "line" and self.process is not None:
            if self._left == 0:
                self.raised_before_the_reap = self.process.returncode is None
                raise KeyboardInterrupt
            self._left -= 1
        return self


def test_an_interrupt_between_any_two_lines_leaves_no_process_and_no_descriptor(stand_in):
    """An interrupt at each line the caller runs between the spawn and the reap ends the run with the process reaped and the pipes closed."""
    stand_in("echo '[phase] one' >&2\necho an answer")
    # A descriptor an earlier test left to be closed late can go during this one, so the count may fall; a leak raises it.
    before = len(os.listdir("/dev/fd"))
    interrupted = 0
    while True:
        interrupting = _Interrupting(interrupted)
        outer = sys.gettrace()
        sys.settrace(interrupting)
        try:
            with pytest.raises(KeyboardInterrupt):
                follow()
        finally:
            sys.settrace(outer)
        assert interrupting.process is not None and interrupting.process.returncode is not None
        assert not alive(interrupting.process.pid)
        # The lines a run takes vary with its waits, so this interrupt can land past the reap, before the pipes are closed.
        if not interrupting.raised_before_the_reap:
            break
        assert len(os.listdir("/dev/fd")) <= before
        interrupted += 1
    assert interrupted > 5
