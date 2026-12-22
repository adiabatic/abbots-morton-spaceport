"""What a harness that holds a crate's command to the Python beside it needs around the runs it compares: a watchdog over the binaries (`Watchdog`), a count of the writes made (`counting`), a module's name replaced for a while (`replaced`), a printed line with its seconds and peaks masked (`masked`), the refusal of an output directory that overlaps the input (`refuse_overlap`), and a directory of the harness's own, emptied without reaching into the input (`emptied`). `engine/tools/table_build_parity.py`, `table_gates_parity.py` and `run_parity.py` use it."""

from __future__ import annotations

import contextlib
import os
import re
import shutil
import subprocess
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from engine.pipeline import build_exec, output_sink
from engine.tools import console, peak_rss

# How long one watched binary may run, and the most it may hold resident, before it is killed. A comparison runs a binary over a small alphabet, or over the shipped font's tables without building them, which takes seconds and far less than the limit.
WATCH_SECONDS = 180.0
WATCH_RESIDENT_LIMIT = 2_000_000_000
WATCH_INTERVAL = 0.02
# The part of a `[t]` line's tail that differs between two runs of one build: a peak.
_PEAK_TOKEN = re.compile(r"\b(rss_gb|rss_now_gb|footprint_gb)=\d+(?:\.\d+)?")


class Watched(build_exec.RunError):
    """A watchdog killed a binary: it ran too long or held too much."""


def _has_exited(process: subprocess.Popen) -> bool:
    """Whether `process` has exited, reaped or not, asked without reaping it."""
    if process.returncode is not None:
        return True
    try:
        return os.waitid(os.P_PID, process.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT) is not None
    except ChildProcessError:
        return True


class Watchdog:
    """Watches the processes it is handed, each on a thread of its own, and kills one that runs past `seconds` or holds more than `most_bytes` resident. `highest` is the largest resident set it sampled of any, and `killed` why it killed each one it did. It never reaps a process, which its caller does as it reads its peaks (`peak_rss.reap_peaks_bytes`): it stops watching one that has exited (`_has_exited`). A resident set that does not read leaves the time limit standing."""

    def __init__(self, seconds: float, most_bytes: int) -> None:
        self.seconds = seconds
        self.most_bytes = most_bytes
        self.killed: list[str] = []
        self.highest = 0
        self._done = threading.Event()
        self._threads: list[threading.Thread] = []

    def watch(self, process: subprocess.Popen, what: str) -> None:
        def run() -> None:
            deadline = time.monotonic() + self.seconds
            while not self._done.wait(WATCH_INTERVAL):
                if _has_exited(process):
                    return
                held = peak_rss.resident_bytes(process.pid)
                self.highest = max(self.highest, held or 0)
                if held is not None and held > self.most_bytes:
                    self.killed.append(f"{what} held {held} bytes resident, past {self.most_bytes}")
                elif time.monotonic() > deadline:
                    self.killed.append(f"{what} ran past {self.seconds} seconds")
                else:
                    continue
                process.kill()
                return

        thread = threading.Thread(target=run, daemon=True)
        self._threads.append(thread)
        thread.start()

    def close(self) -> None:
        self._done.set()
        for thread in self._threads:
            thread.join()

    def check(self) -> None:
        if self.killed:
            raise Watched(f"the watchdog killed a binary: {self.killed[0]}")


@contextlib.contextmanager
def counting(counts: Path) -> Iterator[None]:
    """Name `counts`, made empty, as the counts file of every write made inside (`output_sink.OUTPUT_COUNTS_ENV`), by this process and by the binaries it spawns."""
    counts.write_bytes(b"")
    before = os.environ.get(output_sink.OUTPUT_COUNTS_ENV)
    os.environ[output_sink.OUTPUT_COUNTS_ENV] = str(counts)
    try:
        yield
    finally:
        if before is None:
            del os.environ[output_sink.OUTPUT_COUNTS_ENV]
        else:
            os.environ[output_sink.OUTPUT_COUNTS_ENV] = before


@contextlib.contextmanager
def replaced(module: Any, name: str, value: Any) -> Iterator[None]:
    held = getattr(module, name)
    setattr(module, name, value)
    try:
        yield
    finally:
        setattr(module, name, held)


def masked(line: str) -> str:
    """A printed line with what differs between two runs of one build masked: a `[t]` line's seconds and its peak tokens."""
    timed = console.INNER_LINE.match(line)
    if timed is None:
        return line
    label, _seconds, tail = timed.groups()
    return f"[t] {label} *s" + ("" if tail is None else " " + _PEAK_TOKEN.sub(r"\1=*", tail))


def refuse_overlap(read: Path, written: Path) -> None:
    """Raise `ValueError` when `read`, which a comparison only reads, and the directory `written`, which it empties, are one or either lies in the other, told by the files themselves, so a symbolic link or another case of a name hides neither. A path that does not exist holds nothing."""
    read, written = Path(read).resolve(), Path(written).resolve()
    for inner, outer in ((read, written), (written, read)):
        if outer.exists() and any(
            above.exists() and above.samefile(outer) for above in (inner, *inner.parents)
        ):
            raise ValueError(
                f"{written} is written into and emptied and {read} is only read, and {inner} lies in {outer}"
            )


def emptied(directory: Path, *read: Path) -> Path:
    """Make `directory` anew with nothing in it, so everything a comparison then finds there it put there, and return it. Raise `ValueError`, with nothing removed, when it overlaps one of `read`, the directories the comparison only reads (`refuse_overlap`), or is a symbolic link: the name of a directory under `--out` may be a link into one of them, which a check of `--out` alone does not see."""
    for held in read:
        refuse_overlap(held, directory)
    if directory.is_symlink():
        raise ValueError(
            f"{directory} is a symbolic link, where the comparison empties a directory of its own"
        )
    if directory.exists():
        shutil.rmtree(directory)
    directory.mkdir(parents=True)
    return directory
