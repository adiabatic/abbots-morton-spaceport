"""The lock on a build directory (`engine/out/build`): a `flock` on `<directory>.lock` beside it, exclusive for a run that writes there (`writing`) and shared for one that reads there and is to read one build's files (`reading`). So no two runs write at once, none writes while another reads, and any number read together.

Who holds it, and for how long:

- A full build and a `--gates-only` pass (`run_build_gates.main`), from before the run takes its key, its stamps and its spec until its green is settled or its red recorded. A run that waited reads the sources as they are once it holds the lock, so it never writes an older tree's build over a newer one's.
- A `--kern-only` pass (`run_build.kern_only_run`), from its last look at the sources until its green is settled. Its chain runs before that, beside the build directory, and it publishes nothing when a full build has taken back the Stage A record meanwhile.
- The readers: `build_fonts`' copy of the Senior into `site/`, a `--conform-only` sweep (`run_build_gates.main`), from before it takes its key until its green is settled, the review corpus build (`engine.review.build`), a snapshot taken by hand (`engine.review.snapshot take`), the accept's section that takes one and, before it, a retake's checks of the build, and a pass's take of the build's snapshot in the remake's place (`engine.review.accept`, `install_built`), the remake's hard links to the build's windows head, head file and parts (`engine.review.accept`, `link_windows`) and its check of those files when the windows rows of the build over them do not give the table digest its record holds (`live_windows_mismatch`), a cycle that skips its build, while it reads the summaries on disk (`artifact_cycle._do_run_build`), and a scratch tree's copy of the build and its green (`engine.tools.scratch_tree.copy_build`). A cycle's sweep and its corpus build run beside each other, which is why readers share the lock.

None of them starts another while it holds the lock (`build_fonts` runs the build it needs before it takes it). The accept's section, a pass's take of the build's snapshot, the remake's links to the build's windows parts and its check of them, and a cycle's children hold it inside the pass lock, a retake lets it go before it asks for the pass lock, and none that holds it waits for the pass lock, so no wait here can be for a run that waits in turn. A cycle starts no writer while a reader of its own runs. The tests that `gate:make-test` runs beside its readers write nothing here: a font-suite session copies the Senior out as one more reader and never builds it (the root `conftest.py`).

**A build that outlives its caller.** `flock` belongs to the open file, not to the process, and lasts until every descriptor on it is closed. A full build hands its descriptor to the `ams-build` process (`run_build_exec.run`), whose kernels inherit it, and to nothing else: any other child of this process is started without it. So when the caller is killed outright, the lock lasts as long as what it left running, which may still be writing the build's files, and no longer. That is why the lock is let go by closing the descriptor and never by `LOCK_UN`, which would take it from them too.

**Do not delete the lock's file while a run is going**, nor empty engine/out. The lock is on the file, not on its name: a run that waited for a file that has been deleted sees that and takes the one at the name instead, but one that holds a deleted file is no longer seen by the next, which goes in beside it. The run that finishes last then withdraws the other's green when its own inputs have moved or it goes red (`run_build_gates._settle_green`, `run_build_gates._withdraw_overwritten_green`).

**Who wrote last.** The file holds one JSON object. `writer` is the last run that took the lock to write, recorded before it writes anything: `what`, `pid`, `started`, and `run`, the artifact cycle's run it is a child of, or null. `holder` is the writer that holds it, which a run that has to wait names; it is cleared as the lock is let go, so one that names a process that has ended was killed. A reader leaves the file as it is, since several may hold the lock at once. A run that refuses before it writes anything counts as the last writer all the same: its red may have taken back a green over the very key the cycle is about to record. A file that is there and holds no record that reads, as one whose writer was killed while it wrote its record or met a full disk, does not say who wrote last, so what stands there is taken for no cycle's.

**The green a cycle settles.** A cycle's build is a child, which lets the lock go as it exits, and the cycle settles the green after that. Another build may have begun by then, and have marked the record and replaced files, tables no digest in the record covers among them, so a green written over its mark would vouch for them. So the cycle reads what its child left and settles inside `after`, which takes the lock again, as a reader, and answers whether the last writer is still a child of the cycle's own run. When it is not, the record is the later build's to settle and the cycle leaves it. A lock held across the child instead would have to pass through `uv` and the child's interpreter, and either would hold it for as long as it lived.
"""

from __future__ import annotations

import errno
import fcntl
import json
import os
import time
from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from engine.tools import console
from engine.tools.cycle_timings import CYCLE_RUN_ENV

# How long `after` waits for a holder that has not recorded itself, as a writer has not for a moment, before it answers that the build directory is not the cycle's.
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
    # Written before the file is cut to its length, so it is never empty in between; one cut short halfway does not read.
    if os.pwrite(descriptor, text, 0) != len(text):
        raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))
    os.ftruncate(descriptor, len(text))


def process_runs(pid: int) -> bool:
    """Whether a process has the id `pid`."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _try(descriptor: int, kind: int) -> bool:
    """Take the lock of `kind` (`fcntl.LOCK_EX` or `LOCK_SH`) if it is free."""
    try:
        fcntl.flock(descriptor, kind | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    return True


def _stands(descriptor: int, build_out: Path) -> bool:
    """Whether the open file is still the one at the lock's name."""
    try:
        there = os.stat(lock_path(build_out))
    except FileNotFoundError:
        return False
    return os.path.samestat(os.fstat(descriptor), there)


def _waiting_for(descriptor: int, kind: int, build_out: Path) -> str:
    """What a run that could not take the lock of `kind` says it waits for."""
    if kind == fcntl.LOCK_EX and _try(descriptor, fcntl.LOCK_SH):
        # Only readers share it. No other process has this descriptor, so unlocking takes the lock from none.
        fcntl.flock(descriptor, fcntl.LOCK_UN)
        return f"waiting for the runs that read {build_out} to finish with it"
    holder = _read(descriptor).get("holder")
    match holder:
        case {"what": str(what), "pid": int(pid), "started": float(start)}:
            started = time.strftime("%H:%M", time.localtime(start))
        case _:
            return f"waiting for another run to finish with {build_out}"
    if process_runs(pid):
        return f"waiting for {what} (process {pid}, started at {started}) to finish with {build_out}"
    return f"waiting for the processes that {what} started at {started} left running when it was killed, which may still be writing under {build_out}"


@contextmanager
def _open(build_out: Path) -> Iterator[tuple[int, bool]]:
    """The lock's file, open, and whether this call made it."""
    path = lock_path(build_out)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        descriptor, made = os.open(path, os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o644), True
    except FileExistsError:
        descriptor, made = os.open(path, os.O_RDWR | os.O_CREAT, 0o644), False
    try:
        yield descriptor, made
    finally:
        os.close(descriptor)


def _begin(descriptor: int, made: bool) -> None:
    """Record in the lock's file, for a run that made it and holds the lock, that no writer has taken it."""
    if made and not os.fstat(descriptor).st_size:
        _write(descriptor, None, None)


@contextmanager
def _locked(build_out: Path, kind: int) -> Iterator[int]:
    """Hold the lock of `kind` on the file that stands at the lock's name once it is held."""
    while True:
        with _open(build_out) as (descriptor, made):
            if not _try(descriptor, kind):
                console.warn(_waiting_for(descriptor, kind, build_out))
                console.phase(PHASE)
                start = time.perf_counter()
                fcntl.flock(descriptor, kind)
                console.timing(PHASE, time.perf_counter() - start)
            if _stands(descriptor, build_out):
                _begin(descriptor, made)
                yield descriptor
                return


@contextmanager
def _hold(build_out: Path, what: str) -> Iterator[Held]:
    with _locked(build_out, fcntl.LOCK_EX) as descriptor:
        own = {
            "what": what,
            "pid": os.getpid(),
            "started": time.time(),
            "run": os.environ.get(CYCLE_RUN_ENV),
        }
        _write(descriptor, own, own)
        try:
            yield Held(descriptor)
        finally:
            # A full disk here takes nothing from a run that has finished: the lock goes with the descriptor, and what the file then says vouches for no more than it did.
            with suppress(OSError):
                _write(descriptor, own, None)


def writing(build_out: Path, what: str) -> AbstractContextManager[Held]:
    """Hold the lock on `build_out` for a run that may write there, `what` being its name in another's line (`a full build`). A run that finds it held says once what it waits for and waits until it is free, however long that takes."""
    return _hold(Path(build_out), what)


@contextmanager
def reading(build_out: Path) -> Iterator[None]:
    """Hold the lock on `build_out`, beside any other reader, for a run that only reads there and is to read one build's files. It waits for a writer as `writing` does."""
    with _locked(Path(build_out), fcntl.LOCK_SH):
        yield


@contextmanager
def after(build_out: Path, run: str | None) -> Iterator[bool]:
    """Answer whether what stands under `build_out` is what a child of the cycle's run `run` left, and hold the lock meanwhile as a reader, so it stays so. False, with no lock held, once another run has taken it to write, whether or not that run has ended, when the lock's file does not say who wrote last, and when a writer that has not recorded itself holds it for `SETTLE_SECONDS`. A lock no writer has ever taken is no other run's."""
    build_out = Path(build_out)
    deadline = time.monotonic() + SETTLE_SECONDS
    while True:
        with _open(build_out) as (descriptor, made):
            free = _try(descriptor, fcntl.LOCK_SH)
            if free:
                _begin(descriptor, made)
            # Read after the attempt: a writer records itself before it writes, so one this misses has written nothing.
            record = _read(descriptor)
            writer = record.get("writer")
            named = isinstance(writer, dict)
            own = writer.get("run") == run if isinstance(writer, dict) else "writer" in record
            if (
                (free and _stands(descriptor, build_out))
                or time.monotonic() >= deadline
                or (named and not own)
            ):
                yield free and own
                return
        time.sleep(_POLL_SECONDS)
