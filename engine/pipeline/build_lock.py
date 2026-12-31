"""The lock on a build directory (`engine/out/build`), as the Python that reads a build holds it (`reading`): a `flock` on `<directory>.lock` beside it, shared among readers, while a build holds it alone. So a reader's files are one build's, and no build begins while anything reads. The program takes the lock itself for every command of its own; the opening comment of `engine/build-blood/build_lock.blood` specifies the lock, its file and what outlives a build that is killed.

The readers are the review corpus build (`engine.review.build`), a snapshot taken by hand (`engine.review.snapshot take`), the accept's section that takes one and, before it, a retake's checks of the build, a pass's take of the build's snapshot in the remake's place (`engine.review.accept`, `install_built`), the remake's hard links to the build's windows head, head file and parts (`link_windows`) and its check of those files (`live_windows_mismatch`), a scratch tree's copy of the build and its green (`engine.tools.scratch_tree.copy_build`), and a cycle pass, from the end of its build step until everything in it that reads the build has ended (`artifact_cycle._run_cycle`).

A reader may start others while it holds the lock, as a pass does, since they share it, and must start no build of the same directory, which would wait for it. The accept's section and a pass's children hold it inside the pass lock, a retake lets it go before it asks for the pass lock, and none that holds it waits for the pass lock, so no wait here can be for a run that waits in turn.
"""

from __future__ import annotations

import fcntl
import json
import os
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from engine.tools import console

PHASE = "build_lock"


def lock_path(build_out: Path) -> Path:
    """The lock file of the build directory `build_out`."""
    return build_out.with_name(build_out.name + ".lock")


def _runs(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _waiting_for(descriptor: int, build_out: Path) -> str:
    """What a reader that could not take the lock says it waits for."""
    try:
        record = json.loads(os.pread(descriptor, os.fstat(descriptor).st_size, 0))
        holder = record["holder"]
        what, pid, started = str(holder["what"]), int(holder["pid"]), float(holder["started"])
    except ValueError, TypeError, KeyError:
        return f"waiting for another run to finish with {build_out}"
    since = time.strftime("%a %H:%M", time.localtime(started))
    if _runs(pid):
        return f"waiting for {what} (process {pid}, started {since}) to finish with {build_out}"
    return f"waiting for the processes that {what} started {since} left running when it was killed, which may still be writing under {build_out}"


def _stands(descriptor: int, path: Path) -> bool:
    """Whether the open file is still the one at the lock's name."""
    try:
        there = os.stat(path)
    except FileNotFoundError:
        return False
    return os.path.samestat(os.fstat(descriptor), there)


@contextmanager
def reading(build_out: Path) -> Iterator[None]:
    """Hold the lock on `build_out`, beside any other reader, for a run that only reads there. One that finds a build there says once what it waits for and waits until it is free, however long that takes. The lock is on the file that stands at its name once it is held."""
    build_out = Path(build_out)
    path = lock_path(build_out)
    path.parent.mkdir(parents=True, exist_ok=True)
    while True:
        descriptor = os.open(path, os.O_RDWR | os.O_CREAT, 0o644)
        try:
            try:
                fcntl.flock(descriptor, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError:
                console.warn(_waiting_for(descriptor, build_out))
                console.phase(PHASE)
                start = time.perf_counter()
                fcntl.flock(descriptor, fcntl.LOCK_SH)
                console.timing(PHASE, time.perf_counter() - start)
            if _stands(descriptor, path):
                yield
                return
        finally:
            os.close(descriptor)
