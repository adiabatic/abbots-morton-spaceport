"""The lock on a build directory (`engine/pipeline/build_lock.py`) between processes: how long it lasts when a build outlives its caller, who inherits it, what a run that waits says, and what a cycle is told when it comes to settle its child's green. `engine/test_run_build_green.py` holds what `run_build`'s runs do under it, and `engine/test_artifact_cycle.py` the cycle's settle."""

from __future__ import annotations

import contextlib
import errno
import fcntl
import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from engine.pipeline import build_lock, kernel_exec, run_build, table_build_exec
from engine.test_glyph_chain_exec import kernable_spec
from engine.tools.cycle_timings import CYCLE_RUN_ENV

LIMIT = 60.0


def until(holds, what: str) -> None:
    deadline = time.monotonic() + LIMIT
    while not holds():
        assert time.monotonic() < deadline, f"no {what} within {LIMIT:.0f} seconds"
        time.sleep(0.02)


def free(build_out: Path) -> bool:
    with build_lock.lock_path(build_out).open("a") as other:
        try:
            fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
    return True


def pid_in(path: Path) -> int:
    until(lambda: path.exists() and path.read_text().endswith("\n"), f"process id in {path.name}")
    return int(path.read_text())


CALLER = """
import json, sys
from pathlib import Path
from engine.pipeline import build_lock, run_build_exec
request = json.loads(Path(sys.argv[1]).read_text())
with build_lock.writing(Path(sys.argv[2]), "a full build") as lock:
    run_build_exec.run(request, lock=lock.descriptor)
"""


def test_the_lock_lasts_as_long_as_what_a_killed_caller_left_running(tmp_path, capsys):
    """The real build binary runs a stand-in for the kernel. Its caller is killed outright, then the binary, then the stand-in, and only the last lets the next run in, which has said what it waits for."""
    table_build_exec.ensure_built()
    directory, kernel_pid = tmp_path / "build", tmp_path / "kernel.pid"
    directory.mkdir()
    kernel = tmp_path / "kernel"
    kernel.write_text(
        f"#!/bin/sh\necho $$ >{kernel_pid}.new\nmv {kernel_pid}.new {kernel_pid}\nexec sleep 600\n"
    )
    kernel.chmod(0o755)
    request = json.dumps(run_build.run_request(kernable_spec(), directory, "stamp", commit=None))
    request_path = tmp_path / "request.json"
    request_path.write_text(request.replace(json.dumps(str(kernel_exec.BINARY)), json.dumps(str(kernel))))
    started: list[int] = []
    entered = threading.Event()

    def next_run() -> None:
        with build_lock.writing(directory, "the next build"):
            entered.set()

    waiter = threading.Thread(target=next_run, daemon=True)
    caller = subprocess.Popen(
        [sys.executable, "-c", CALLER, str(request_path), str(directory)],
        cwd=run_build.REPO_ROOT,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        started.append(pid_in(kernel_pid))
        found = subprocess.run(
            ["ps", "-o", "ppid=", "-p", str(started[0])], capture_output=True, text=True, check=True
        )
        binary = int(found.stdout)
        started.append(binary)
        assert binary != caller.pid
        caller.send_signal(signal.SIGKILL)
        caller.wait()
        assert build_lock.process_runs(binary) and not free(directory)
        waiter.start()
        said: list[str] = []
        until(
            lambda: said.append(capsys.readouterr().out) or "[warn]" in "".join(said),
            "line of the waiting run",
        )
        os.kill(binary, signal.SIGKILL)
        until(lambda: not build_lock.process_runs(binary), "end of the binary")
        assert build_lock.process_runs(started[0]) and not free(directory) and not entered.is_set()
        os.kill(started[0], signal.SIGKILL)
        assert entered.wait(LIMIT)
        waiter.join(LIMIT)
    finally:
        caller.kill()
        for pid in started:
            with contextlib.suppress(ProcessLookupError):
                os.kill(pid, signal.SIGKILL)
    said.append(capsys.readouterr().out)
    (line,) = [line for line in "".join(said).splitlines() if line.startswith("[warn]")]
    assert line.startswith("[warn] waiting for the processes that a full build started at ")
    assert line.endswith(f"left running when it was killed, which may still be writing under {directory}")
    assert free(directory)


def test_no_other_child_of_a_holder_inherits_the_lock(tmp_path):
    with build_lock.writing(tmp_path / "build", "a full build") as lock:
        assert subprocess.run(["sh", "-c", f"[ -e /dev/fd/{lock.descriptor} ]"]).returncode == 1
        kept = subprocess.Popen(["sleep", "600"])
    try:
        assert free(tmp_path / "build")
    finally:
        kept.kill()
        kept.wait()


def test_a_run_that_waits_says_so_once_and_one_that_does_not_says_nothing(tmp_path, capsys):
    build_out = tmp_path / "out" / "build"
    entered = threading.Event()

    def second() -> None:
        with build_lock.reading(build_out):
            entered.set()

    with build_lock.writing(build_out, "a --kern-only pass"):
        assert capsys.readouterr().out == ""
        waiter = threading.Thread(target=second, daemon=True)
        waiter.start()
        assert not entered.wait(0.3)
    assert entered.wait(LIMIT)
    waiter.join(LIMIT)
    warned, phase, timing = capsys.readouterr().out.splitlines()
    assert warned.startswith(f"[warn] waiting for a --kern-only pass (process {os.getpid()}, started at ")
    assert warned.endswith(f") to finish with {build_out}")
    assert phase == "[phase] build_lock" and timing.startswith("[t] build_lock ")


@pytest.mark.parametrize("text", ["", "{", "[]", '{"holder": {"what": "a full build", "pid": "x"}}'])
def test_a_lock_file_that_does_not_read_is_waited_for_all_the_same(tmp_path, capsys, text):
    build_out = tmp_path / "build"
    path = build_lock.lock_path(build_out)
    path.write_text(text)
    with path.open("a") as other:
        fcntl.flock(other, fcntl.LOCK_EX)
        timer = threading.Timer(0.2, lambda: fcntl.flock(other, fcntl.LOCK_UN))
        timer.start()
        with build_lock.writing(build_out, "a full build"):
            pass
        timer.join()
    assert f"[warn] waiting for another run to finish with {build_out}\n" in capsys.readouterr().out


def test_readers_hold_it_together_and_a_writer_waits_for_them(tmp_path, capsys):
    build_out = tmp_path / "build"
    entered = threading.Event()

    def write() -> None:
        with build_lock.writing(build_out, "a full build"):
            entered.set()

    waiter = threading.Thread(target=write, daemon=True)
    with build_lock.reading(build_out):
        with build_lock.reading(build_out):
            assert capsys.readouterr().out == ""
            waiter.start()
            said: list[str] = []
            until(lambda: said.append(capsys.readouterr().out) or "[phase]" in "".join(said), "line")
        assert not entered.wait(0.3)
    assert entered.wait(LIMIT)
    waiter.join(LIMIT)
    assert "".join(said).startswith(f"[warn] waiting for the runs that read {build_out} to finish with it\n")


def test_a_run_that_waited_for_a_file_since_deleted_waits_for_the_one_in_its_place(tmp_path, monkeypatch):
    """The file is deleted while one build holds it and a second waits, and a third takes the one made in its place. The second goes in only after the third."""
    build_out = tmp_path / "build"
    waiting, entered = threading.Event(), threading.Event()
    waits: list[str] = []
    monkeypatch.setattr(build_lock.console, "warn", lambda line: (waits.append(line), waiting.set()))

    def second() -> None:
        with build_lock.writing(build_out, "the second"):
            entered.set()

    waiter = threading.Thread(target=second, daemon=True)
    with contextlib.ExitStack() as third:
        with build_lock.writing(build_out, "the first"):
            waiter.start()
            assert waiting.wait(LIMIT)
            build_lock.lock_path(build_out).unlink()
            third.enter_context(build_lock.writing(build_out, "the third"))
            waiting.clear()
        assert waiting.wait(LIMIT) and not entered.wait(0.3)
        assert "the first" in waits[0] and "the third" in waits[1]
    assert entered.wait(LIMIT)
    waiter.join(LIMIT)


def test_a_full_disk_takes_nothing_from_a_run_that_has_finished(tmp_path, monkeypatch):
    build_out = tmp_path / "build"
    with build_lock.writing(build_out, "a full build"):

        def full(*_args) -> int:
            raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))

        monkeypatch.setattr(build_lock.os, "pwrite", full)
    monkeypatch.undo()
    assert free(build_out)
    with build_lock.after(build_out, "ours") as own:
        assert not own


def test_a_writer_killed_as_it_records_itself_leaves_no_empty_file(tmp_path, monkeypatch):
    """The record is written before the file is cut to its length, so what stands in between holds the writer or does not read, and is no cycle's either way."""
    build_out = tmp_path / "build"
    monkeypatch.setenv(CYCLE_RUN_ENV, "ours, by a name longer than any other")
    with build_lock.writing(build_out, "a full build"):
        pass
    monkeypatch.delenv(CYCLE_RUN_ENV)

    def killed(*_args) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(build_lock.os, "ftruncate", killed)
    with pytest.raises(KeyboardInterrupt):
        with build_lock.writing(build_out, "by hand"):
            pytest.fail("the run began")
    monkeypatch.undo()
    assert build_lock.lock_path(build_out).stat().st_size
    with build_lock.after(build_out, "ours, by a name longer than any other") as own:
        assert not own


class TestAfter:
    """What the cycle's run `ours` is answered once its child has exited."""

    @pytest.fixture
    def build_out(self, tmp_path, monkeypatch) -> Path:
        monkeypatch.setenv(CYCLE_RUN_ENV, "ours")
        with build_lock.writing(tmp_path / "build", "a full build"):
            pass
        monkeypatch.delenv(CYCLE_RUN_ENV)
        return tmp_path / "build"

    def test_the_directory_is_the_child_s_and_stays_so_while_it_settles(self, build_out):
        with build_lock.reading(build_out):
            pass
        with build_lock.after(build_out, "ours") as own:
            assert own and not free(build_out)
        assert free(build_out)

    def test_another_run_that_wrote_since_is_seen_whether_or_not_it_has_ended(self, build_out):
        with build_lock.writing(build_out, "a full build"):
            began = time.monotonic()
            with build_lock.after(build_out, "ours") as own:
                assert not own
            assert time.monotonic() - began < build_lock.SETTLE_SECONDS / 2
        with build_lock.after(build_out, "ours") as own:
            assert not own

    def test_a_reader_is_not_waited_for(self, build_out):
        with build_lock.reading(build_out):
            began = time.monotonic()
            with build_lock.after(build_out, "ours") as own:
                assert own
            assert time.monotonic() - began < build_lock.SETTLE_SECONDS / 2

    def test_a_writer_that_has_not_recorded_itself_is_waited_for_within_a_limit(self, build_out, monkeypatch):
        monkeypatch.setattr(build_lock, "SETTLE_SECONDS", 0.2)
        with build_lock.lock_path(build_out).open("a") as other:
            fcntl.flock(other, fcntl.LOCK_EX)
            with build_lock.after(build_out, "ours") as own:
                assert not own

    @pytest.mark.parametrize("text", ["", '{"writer": {"run": "ours"'])
    def test_a_file_that_does_not_say_who_wrote_last_is_no_cycle_s(self, build_out, text):
        """As a writer killed between two halves of its record, or on a full disk, leaves it."""
        build_lock.lock_path(build_out).write_text(text)
        with build_lock.after(build_out, "ours") as own:
            assert not own

    def test_a_directory_no_run_has_taken_is_no_other_run_s(self, tmp_path):
        for _again in range(2):
            with build_lock.after(tmp_path / "never", "ours") as own:
                assert own
