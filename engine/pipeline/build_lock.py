"""The lock on a build directory (`engine/out/build`): an exclusive `flock` on `<directory>.lock` beside it, which keeps the runs that write there, and the copy that publishes from there, from overlapping.

Who holds it, and for how long:

- A full build and a `--gates-only` pass (`run_build_gates.main`), from before the run takes its key, its stamps and its spec until its green is settled or its red recorded. A run that waited reads the sources as they are once it holds the lock, so it never writes an older tree's build over a newer one's.
- A `--kern-only` pass (`run_build.kern_only_run`), from its last look at the sources until its green is settled. Its chain runs before that, beside the build directory, and it publishes nothing when a full build has taken back the Stage A record meanwhile.
- `build_fonts`' copy of the Senior into `site/`, which only reads (`reading`).

None of them starts another while it holds the lock (`build_fonts` runs the build it needs before it takes it), and none waits for the artifact cycle's pass lock, so no wait here can be for a run that waits in turn.

**A build that outlives its caller.** `flock` belongs to the open file, not to the process, and lasts until every descriptor on it is closed. A full build hands its descriptor to the build crate's process (`run_build_exec.run`), whose kernels inherit it, and to nothing else: any other child of this process is started without it. So when the caller is killed outright, the lock lasts as long as what it left running, which may still be writing the build's files, and no longer. That is why the lock is let go by closing the descriptor and never by `LOCK_UN`, which would take it from them too.

The lock is on the file that stood at that name when it was taken, so deleting the file while a run holds it, as emptying engine/out does, lets the next run in beside it. The run that finishes last then withdraws the other's green when its own inputs have moved or it goes red (`run_build_gates._settle_green`, `run_build_gates._withdraw_overwritten_green`).

**Who wrote last.** The file holds one JSON object. `writer` is the last run that took the lock to write, recorded before it writes anything: `what`, `pid`, `started`, and `run`, the artifact cycle's run it is a child of, or null. `holder` is the run that holds it, the same for a copy, which a run that has to wait names; a run clears it as it lets go, so one that names a process that has ended was killed.

**The green a cycle settles.** A cycle's build is a child, which lets the lock go as it exits, and the cycle settles the green after that. Another build may have begun by then, and have marked the record and replaced files, tables no digest in the record covers among them, so a green written over its mark would vouch for them. So the cycle settles inside `after`, which takes the lock again and answers whether the last writer is still a child of the cycle's own run. When it is not, the record is the later build's to settle and the cycle leaves it. A lock held across the child instead would have to pass through `uv` and the child's interpreter, and either would hold it for as long as it lived.
"""

from __future__ import annotations

import fcntl
import json
import os
import time
from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from engine.tools import console
from engine.tools.cycle_timings import CYCLE_RUN_ENV

# How long `after` waits for a holder that wrote nothing, a copy of the Senior, before it answers that the build directory is not the cycle's.
SETTLE_SECONDS = 10.0
_POLL_SECONDS = 0.05
PHASE = "build_lock"


@dataclass(frozen=True)
class Held:
    """The lock while a run holds it: the descriptor it is held through, for a process that is to hold it too."""

    descriptor: int


def lock_path(build_out: Path) -> Path:
    """The lock file of the build directory `build_out`."""
    return build_out.with_name(build_out.name + ".lock")


def _read(descriptor: int) -> dict[str, Any]:
    """What the lock file records, or nothing for one that is empty or does not read, as one read while it is written may not."""
    try:
        record = json.loads(os.pread(descriptor, os.fstat(descriptor).st_size, 0))
    except ValueError:
        return {}
    return record if isinstance(record, dict) else {}


def _write(descriptor: int, writer: object, holder: object) -> None:
    text = json.dumps({"writer": writer, "holder": holder}).encode() + b"\n"
    os.ftruncate(descriptor, 0)
    os.pwrite(descriptor, text, 0)


def process_runs(pid: int) -> bool:
    """Whether a process has the id `pid`."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _waiting_for(holder: object, build_out: Path) -> str:
    """What a run that finds the lock held by `holder` says it waits for."""
    match holder:
        case {"what": str(what), "pid": int(pid), "started": float(start)}:
            started = time.strftime("%H:%M", time.localtime(start))
        case _:
            return f"waiting for another run to finish with {build_out}"
    if process_runs(pid):
        return f"waiting for {what} (process {pid}, started at {started}) to finish with {build_out}"
    return f"waiting for the processes that {what} started at {started} left running when it was killed, which may still be writing under {build_out}"


@contextmanager
def _open(build_out: Path) -> Iterator[int]:
    path = lock_path(build_out)
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(path, os.O_RDWR | os.O_CREAT, 0o644)
    try:
        yield descriptor
    finally:
        os.close(descriptor)


@contextmanager
def _hold(build_out: Path, what: str, *, writes: bool) -> Iterator[Held]:
    with _open(build_out) as descriptor:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            console.warn(_waiting_for(_read(descriptor).get("holder"), build_out))
            console.phase(PHASE)
            start = time.perf_counter()
            fcntl.flock(descriptor, fcntl.LOCK_EX)
            console.timing(PHASE, time.perf_counter() - start)
        own = {
            "what": what,
            "pid": os.getpid(),
            "started": time.time(),
            "run": os.environ.get(CYCLE_RUN_ENV),
        }
        writer = own if writes else _read(descriptor).get("writer")
        _write(descriptor, writer, own)
        try:
            yield Held(descriptor)
        finally:
            _write(descriptor, writer, None)


def writing(build_out: Path, what: str) -> AbstractContextManager[Held]:
    """Hold the lock on `build_out` for a run that may write there, `what` being its name in another's line (`a full build`). A run that finds it held says once what it waits for and waits until it is free, however long that takes."""
    return _hold(Path(build_out), what, writes=True)


def reading(build_out: Path, what: str) -> AbstractContextManager[Held]:
    """Hold the lock on `build_out` as `writing` does, for a run that only reads there and is to read one build's files."""
    return _hold(Path(build_out), what, writes=False)


@contextmanager
def after(build_out: Path, run: str | None) -> Iterator[bool]:
    """Answer whether what stands under `build_out` is what a child of the cycle's run `run` left, and hold the lock meanwhile, so it stays so. False, with no lock held, once another run has taken it to write, whether or not that run has ended, and when the lock is not free within `SETTLE_SECONDS` though no other run has. A lock no run has ever taken is no other run's."""
    with _open(Path(build_out)) as descriptor:
        deadline = time.monotonic() + SETTLE_SECONDS
        while True:
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                free = True
            except BlockingIOError:
                free = False
            # Read after the attempt: a writer records itself before it writes, so one this misses has written nothing.
            writer = _read(descriptor).get("writer")
            own = not os.fstat(descriptor).st_size or (isinstance(writer, dict) and writer.get("run") == run)
            if free or time.monotonic() >= deadline or (isinstance(writer, dict) and not own):
                yield free and own
                return
            time.sleep(_POLL_SECONDS)
