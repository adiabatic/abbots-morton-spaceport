"""The lock on a build directory as the Python that reads a build takes it (`engine/pipeline/build_lock.py`): readers share it, a build keeps them out, a reader that has to wait says once for what, by the lock file's `holder`, and the program waits for a reader under the same lock. `engine/build-blood/build_lock_tests.blood` holds the program's side: who writes the file, and how long the lock lasts when a build outlives its caller. `engine/test_artifact_cycle.py` holds what a pass does under it."""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
import subprocess
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from engine.pipeline import build_lock
from engine.tools import ams_program

LIMIT = 60.0
# A process id past any a system gives.
NO_PROCESS = 2_147_483_000


@contextlib.contextmanager
def building(build_out: Path, holder: object, pid: int | None = None) -> Iterator[None]:
    """Hold the lock on `build_out` as a build does: alone, with a file that names `holder`, by default as this process."""
    path = build_lock.lock_path(build_out)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        if isinstance(holder, str):
            named = {"what": holder, "pid": os.getpid() if pid is None else pid, "started": 0}
            json.dump({"holder": named}, held)
        elif isinstance(holder, bytes):
            held.write(holder.decode())
        held.flush()
        yield


@contextlib.contextmanager
def waiting_reader(build_out: Path) -> Iterator[threading.Event]:
    """Start a reader in a thread of its own, and give the event that says it has the lock, which it has by the end of the block."""
    entered = threading.Event()

    def read() -> None:
        with build_lock.reading(build_out):
            entered.set()

    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    yield entered
    assert entered.wait(LIMIT)
    reader.join(LIMIT)


def test_readers_share_the_lock_and_say_nothing(tmp_path, capsys):
    with build_lock.reading(tmp_path / "out" / "build"):
        with build_lock.reading(tmp_path / "out" / "build"):
            assert capsys.readouterr().out == ""


RUNNING = "waiting for a build (process {pid}, started {since}) to finish with {out}"
KILLED = "waiting for the processes that a build started {since} left running when it was killed, which may still be writing under {out}"
UNKNOWN = "waiting for another run to finish with {out}"


@pytest.mark.parametrize(
    ("holder", "ended", "said"),
    [
        ("a build", False, RUNNING),
        ("a build", True, KILLED),
        (b"", False, UNKNOWN),
        (b"{", False, UNKNOWN),
        (b"[]", False, UNKNOWN),
        (b'{"holder": null}', False, UNKNOWN),
        (b'{"holder": {"what": "a build", "pid": "x", "started": 0}}', False, UNKNOWN),
    ],
    ids=["a build", "a killed build", "empty", "half a record", "a list", "no holder", "no process id"],
)
def test_a_reader_waits_for_a_build_and_says_once_for_what(tmp_path, capsys, holder, ended, said):
    build_out = tmp_path / "build"
    with contextlib.ExitStack() as reader:
        with building(build_out, holder, NO_PROCESS if ended else None):
            entered = reader.enter_context(waiting_reader(build_out))
            assert not entered.wait(0.3)
    warned, phase, timing = capsys.readouterr().out.splitlines()
    since = time.strftime("%a %H:%M", time.localtime(0))
    assert warned == "[warn] " + said.format(pid=os.getpid(), since=since, out=build_out)
    assert phase == "[phase] build_lock" and timing.startswith("[t] build_lock ")


def test_a_reader_leaves_the_file_as_it_is_and_no_child_of_its_inherits_the_lock(tmp_path):
    build_out = tmp_path / "build"
    path = build_lock.lock_path(build_out)
    path.write_text('{"holder": null}\n')
    with build_lock.reading(build_out):
        kept = subprocess.Popen(["sleep", "600"], close_fds=False)
    try:
        with path.open("a") as other:
            fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert path.read_text() == '{"holder": null}\n'
    finally:
        kept.kill()
        kept.wait()


def test_a_reader_that_waited_for_a_file_since_deleted_waits_for_the_one_in_its_place(tmp_path, monkeypatch):
    """The file is deleted while one build holds it and a reader waits, and another build takes the one made in its place. The reader goes in only after that one."""
    build_out = tmp_path / "build"
    waiting = threading.Event()
    waits: list[str] = []
    monkeypatch.setattr(build_lock.console, "warn", lambda line: (waits.append(line), waiting.set()))
    with contextlib.ExitStack() as reader:
        with contextlib.ExitStack() as other:
            with building(build_out, "the first"):
                entered = reader.enter_context(waiting_reader(build_out))
                assert waiting.wait(LIMIT)
                build_lock.lock_path(build_out).unlink()
                other.enter_context(building(build_out, "the other"))
                waiting.clear()
            assert waiting.wait(LIMIT) and not entered.wait(0.3)
            assert "the first" in waits[0] and "the other" in waits[1]


def test_a_build_waits_for_a_reader(tmp_path):
    """The program and this module name one file for a directory. The checkout holds no rune, so the build ends once it is let in, having changed nothing."""
    (tmp_path / "glyph_data" / "runes").mkdir(parents=True)
    build_out = tmp_path / "engine" / "out" / "build"
    ams_program.ensure_built()
    with build_lock.reading(build_out):
        build = ams_program.spawn(
            [str(ams_program.BINARY), "build", f"--root={tmp_path}"], stdin=subprocess.DEVNULL
        )
        assert build.stderr is not None
        said = build.stderr.readline().decode()
        assert said == f"[warn] waiting for the runs that read {build_out} to finish with it\n"
        with pytest.raises(subprocess.TimeoutExpired):
            build.wait(0.3)
    _out, errors = build.communicate(timeout=LIMIT)
    assert build.returncode == 1 and "[warn]" not in errors.decode()
    assert not build_out.exists()
