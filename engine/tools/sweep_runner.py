"""The unit runner the HarfBuzz sweeps share: gate:conform's per-edit sweep (`run_build_gates.run_font_conformance`) and `make conform-deep` in both its modes (`engine/tools/deep_sweep.py`). Every unit is one `ams-sweep sweep-font` process (`engine/sweep-rs/`, `sweep_exec.sweep_font_reaped`), which a thread of the parent starts, reads the progress lines of, and reaps for its peak, so neither sweep starts a Python worker process.

`run_units` keeps `jobs` units running at once, whatever their kind, and starts them in slot order, each as a slot frees. A unit is the task its slot's `OnThread` names: `exhaustive_unit` for a unit of the exhaustive sweep, the per-edit sweep's and the deep sweep's alike, and the deep sweep's own task for a targeted unit. When a unit raises, or a KeyboardInterrupt arrives, which a stop signal raises (`artifact_cycle.stop_signals`), the units still queued never start and every process the threads started is killed (`_Children`) before the error reaches the caller. A `[progress] <k>/<n> units` counter line (`console.progress`) follows each unit's finish, and the run returns each slot's result and each configuration's highest unit peak (`unit_peak`).

A unit's thread stores its process's pid and start as it spawns it, and each count of texts shaped as the process reports it (`UnitChild`), each in the unit's slot, which has one writer, so no lock is taken. A `Monitor`, when the caller gives one, reads those slots every `SAMPLE_SECONDS` and as units finish; the deep sweep's progress report is one (`deep_sweep._Reports`).

This module is gate-side, as `sweep_exec` is: `run_build_gates` imports it, and nothing the table build or the font compile runs reaches it.
"""

from __future__ import annotations

import subprocess
import threading
import time
from collections import deque
from collections.abc import Callable, Mapping
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

from engine.pipeline import conform
from engine.pipeline.model import ResolvedSpec
from engine.tools import console, peak_rss, sweep_exec

if TYPE_CHECKING:
    from engine.pipeline.run_build_gates import SweepUnit

# How often a monitor reads the units' slots between their finishes. A count is dated to the first reading that shows it, so it is late by at most this much, against walks that run for minutes or hours and chunks that take seconds. A unit's start is the clock time recorded for its process as it started, so a unit that finishes between two readings still has its duration.
SAMPLE_SECONDS = 5.0


@dataclass(frozen=True)
class UnitChild:
    """What a unit reports through: `spawned` takes the unit's process as soon as it is spawned, storing the process's start and pid in the unit's slot and registering it to be killed when the run fails or is stopped, and `counted` stores each count of texts shaped in the slot."""

    spawned: Callable[[subprocess.Popen], None]
    counted: Callable[[int], None]


@dataclass(frozen=True)
class OnThread:
    """A unit as a thread of the parent runs it: `fn(*args, child)` runs the unit's own process, reporting through `child` (`UnitChild`), and returns its result and its peak (`unit_peak`), or None where neither its footprint nor its resident peak can be read."""

    fn: Callable[..., tuple[conform.ConformanceConfigResult, int | None]]
    args: tuple


class Monitor(Protocol):
    """What reads the units' slots while they run (`run_units`). `due` gives the seconds until it next wants a reading, which `run_units` takes at most `SAMPLE_SECONDS` apart in any case; `observe` takes each spawned unit's count of texts shaped at each reading, with the unit's start on the parent's monotonic clock where it is known; `finish` takes each unit as it returns, with the texts it shaped; and `tick` follows every reading while a unit runs or waits, with the pid of each unit whose process has been spawned."""

    def due(self, now: float) -> float: ...

    def observe(self, slot: int, done: int, now: float, began: float | None) -> None: ...

    def finish(self, slot: int, now: float, done: int, began: float | None) -> None: ...

    def tick(self, now: float, wall: float, pids: Mapping[int, int]) -> None: ...


class _Children:
    """The processes the units on the parent's threads have spawned and not yet finished with, by slot, so a failure or a stop can kill every one (`kill`). Once it has killed them, a process spawned after that is killed as it is registered, so a unit whose thread started before the failure cannot leave one running."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._live: dict[int, subprocess.Popen] = {}
        self._killed = False

    def add(self, slot: int, process: subprocess.Popen) -> None:
        with self._lock:
            if not self._killed:
                self._live[slot] = process
                return
        process.kill()

    def remove(self, slot: int) -> None:
        with self._lock:
            self._live.pop(slot, None)

    def kill(self) -> None:
        with self._lock:
            self._killed = True
            live = list(self._live.values())
        for process in live:
            process.kill()


def unit_peak(peaks: peak_rss.ReapedPeaks) -> int | None:
    """An `ams-sweep` process's peak footprint, or its resident peak where the footprint cannot be read."""
    return peaks.footprint if peaks.footprint is not None else peaks.resident


def exhaustive_unit(
    spec: ResolvedSpec,
    facts: Path,
    font_path: Path,
    unit: SweepUnit,
    max_length: int,
    memo_windows: int | None,
    child: UnitChild,
) -> tuple[conform.ConformanceConfigResult, int | None]:
    """Sweep one unit of the exhaustive sweep in its own `ams-sweep` process (`sweep_exec.sweep_font_reaped`) over the facts file `facts`: a settlement unit, the texts up to `max_length` that end in its symbol and, given trigger letters, hold one, or the overlay or a cosmetic configuration whole at its own maximum length, which `sweep_font_reaped` gives it in place of `max_length`. Its walk releases its memos before they pass `memo_windows`, and keeps every window it settles but the pinned ones without one; it reports the process and its counts through `child`. Return the result with the process's peak (`unit_peak`)."""
    result, peaks = sweep_exec.sweep_font_reaped(
        spec,
        facts,
        font_path,
        unit.config,
        max_length,
        last=unit.last,
        triggers=unit.triggers,
        max_windows=memo_windows,
        progress=child.counted,
        spawned=child.spawned,
    )
    return result, unit_peak(peaks)


def run_units(
    count: int, jobs: int, task: Callable[[int], OnThread], monitor: Monitor | None = None
) -> tuple[dict[int, conform.ConformanceConfigResult], dict[str, int]]:
    """Run the `count` units in slots 0 to `count` - 1, `jobs` at a time whatever their kind, starting them in slot order, and return each slot's result and each configuration's highest unit peak, leaving out a unit whose peak could not be read. `task(slot)` gives the unit in `slot`, which runs on a thread of this process that starts and waits on the unit's own process and returns its result and its peak. `monitor`, when given, reads the slots as the module docstring describes. When a unit raises, or a KeyboardInterrupt arrives, the units still queued never start and every process the threads started is killed before the error reaches the caller."""
    collected: dict[int, conform.ConformanceConfigResult] = {}
    peaks: dict[str, int] = {}
    tasks = [task(slot) for slot in range(count)]
    shaped = [0] * count
    pids = [0] * count
    began = [0.0] * count
    children = _Children()

    def child(slot: int) -> UnitChild:
        def spawned(process: subprocess.Popen) -> None:
            began[slot] = time.time()
            pids[slot] = process.pid
            children.add(slot, process)

        def counted(done: int) -> None:
            shaped[slot] = done

        return UnitChild(spawned, counted)

    def on_thread(unit_task: OnThread, slot: int) -> tuple[conform.ConformanceConfigResult, int | None]:
        try:
            return unit_task.fn(*unit_task.args, child(slot))
        finally:
            children.remove(slot)

    queued = deque(range(count))
    running: dict[Future, int] = {}
    with ThreadPoolExecutor(max_workers=max(1, jobs), thread_name_prefix="sweep-unit") as threads:
        try:
            while queued or running:
                while queued and len(running) < jobs:
                    slot = queued.popleft()
                    running[threads.submit(on_thread, tasks[slot], slot)] = slot
                timeout = (
                    None if monitor is None else max(0.0, min(SAMPLE_SECONDS, monitor.due(time.monotonic())))
                )
                finished, _ = wait(running, timeout=timeout, return_when=FIRST_COMPLETED)
                now = time.monotonic()
                wall = time.time()
                starts = [now - max(0.0, wall - start) if start > 0 else None for start in began]
                if monitor is not None:
                    for slot in range(count):
                        if pids[slot]:
                            monitor.observe(slot, shaped[slot], now, starts[slot])
                for future in finished:
                    slot = running.pop(future)
                    result, peak = future.result()
                    collected[slot] = result
                    if peak is not None:
                        peaks[result.config] = max(peaks.get(result.config, 0), peak)
                    if monitor is not None:
                        monitor.finish(slot, now, result.sequences, starts[slot])
                    console.progress(len(collected), count, "units")
                if monitor is not None and (queued or running):
                    monitor.tick(now, wall, {slot: pid for slot, pid in enumerate(pids) if pid})
        except BaseException:
            children.kill()
            raise
    return collected, peaks
