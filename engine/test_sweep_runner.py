"""The unit runner the HarfBuzz sweeps share (`engine/tools/sweep_runner.py`): gate:conform's per-edit sweep and `make conform-deep` run every unit through it, one `ams-sweep` process on a thread of the parent. Here each unit is a stand-in on its thread, so the runner's width, order, peaks and teardown are tested without the binary."""

import os
import queue
import signal
import subprocess
import threading
import time
from typing import cast

import pytest

from engine.pipeline import conform
from engine.tools import sweep_runner


class _Process:
    """A stand-in for a unit's `ams-sweep` process: this process's pid, and a `kill` that only records it was asked for."""

    def __init__(self) -> None:
        self.pid = os.getpid()
        self.killed = False

    def kill(self) -> None:
        self.killed = True


# The configuration of each slot: the overlay and a cosmetic configuration between settlement units.
MIXED = ("ss10", "default", conform.COSMETIC_CONFIGS[0], "default", "default", "ss03")


def test_the_runner_keeps_jobs_units_running_in_their_order_whatever_their_kind():
    """`run_units` two at a time over units of every kind, the overlay and a cosmetic configuration among settlement units, each on a thread of its own and held until the test releases it: the first two start together and no third until one finishes, and then the next in slot order takes the freed slot whichever kind finished, so every kind shares the width. A unit whose peak cannot be read records none, and each configuration records its units' highest peak."""
    started: queue.Queue[int] = queue.Queue()
    gates = {slot: threading.Event() for slot in range(len(MIXED))}

    def on_thread(slot: int, child: sweep_runner.UnitChild):
        child.spawned(cast(subprocess.Popen, _Process()))
        started.put(slot)
        assert gates[slot].wait(timeout=30)
        return conform.ConformanceConfigResult(config=MIXED[slot], sequences=1), (
            None if slot == 4 else 100 + slot
        )

    outcome: dict = {}
    runner = threading.Thread(
        target=lambda: outcome.update(
            ran=sweep_runner.run_units(len(MIXED), 2, lambda slot: sweep_runner.OnThread(on_thread, (slot,)))
        )
    )
    runner.start()
    assert {started.get(timeout=10), started.get(timeout=10)} == {0, 1}
    with pytest.raises(queue.Empty):
        started.get(timeout=0.3)
    for freed, taken in ((1, 2), (0, 3), (3, 4), (2, 5)):
        gates[freed].set()
        assert started.get(timeout=10) == taken
    gates[4].set()
    gates[5].set()
    runner.join(timeout=30)
    collected, peaks = outcome["ran"]
    assert sorted(collected) == list(range(len(MIXED)))
    assert peaks == {"ss10": 100, conform.COSMETIC_CONFIGS[0]: 102, "default": 103, "ss03": 105}


@pytest.mark.parametrize("error", [ValueError("unit 2 failed"), KeyboardInterrupt()])
def test_a_failing_unit_kills_the_running_processes_and_starts_no_more(error):
    """Three units at once, the first two each in a real process that would sleep for a minute, and two more queued. When the third raises, an error or the KeyboardInterrupt a stop signal raises (`artifact_cycle.stop_signals`), the run re-raises it within seconds, both running processes have been killed and reaped by their units, and the queued units never start. Once the run has killed its processes, a process a unit reports after that is killed as it is reported."""
    processes: dict[int, subprocess.Popen] = {}
    spawned = {slot: threading.Event() for slot in range(2)}
    began: list[int] = []

    def sleeper(slot: int, child: sweep_runner.UnitChild):
        began.append(slot)
        if slot == 2:
            for event in spawned.values():
                assert event.wait(timeout=30)
            raise error
        process = subprocess.Popen(["sleep", "60"])
        processes[slot] = process
        child.spawned(process)
        spawned[slot].set()
        process.wait()
        return conform.ConformanceConfigResult(config="default", sequences=1), None

    clock = time.monotonic()
    with pytest.raises(type(error)):
        sweep_runner.run_units(5, 3, lambda slot: sweep_runner.OnThread(sleeper, (slot,)))
    assert time.monotonic() - clock < 20
    assert sorted(began) == [0, 1, 2]
    assert all(process.returncode == -signal.SIGKILL for process in processes.values())
    assert sorted(processes) == [0, 1]
    children = sweep_runner._Children()
    children.kill()
    late = _Process()
    children.add(0, cast(subprocess.Popen, late))
    assert late.killed


def test_a_monitor_reads_each_spawned_units_count_and_each_finish():
    """A monitor is read at each wait, with the count of texts each spawned unit's thread stored and the unit's start, and told of each unit's finish with the texts it returned; its tick follows each reading while a unit runs or waits, with the pid of every unit that has spawned its process. Without a monitor the runner waits only for finishes."""

    class Recorded:
        def __init__(self) -> None:
            self.observed: dict[int, set[int]] = {}
            self.finished: dict[int, int] = {}
            self.ticks: list[dict[int, int]] = []

        def due(self, now: float) -> float:
            return 0.01

        def observe(self, slot: int, done: int, now: float, began: float | None) -> None:
            assert began is not None and began <= now
            self.observed.setdefault(slot, set()).add(done)

        def finish(self, slot: int, now: float, done: int, began: float | None) -> None:
            self.finished[slot] = done

        def tick(self, now: float, wall: float, pids) -> None:
            self.ticks.append(dict(pids))

    def counting(slot: int, child: sweep_runner.UnitChild):
        child.spawned(cast(subprocess.Popen, _Process()))
        child.counted(5 + slot)
        time.sleep(0.1)
        return conform.ConformanceConfigResult(config="default", sequences=10 + slot), None

    monitor = Recorded()
    collected, peaks = sweep_runner.run_units(
        3, 2, lambda slot: sweep_runner.OnThread(counting, (slot,)), monitor
    )
    assert sorted(collected) == [0, 1, 2] and peaks == {}
    assert monitor.finished == {0: 10, 1: 11, 2: 12}
    assert all(5 + slot in counts for slot, counts in monitor.observed.items())
    assert monitor.ticks and all(set(pids.values()) == {os.getpid()} for pids in monitor.ticks)
    collected, _ = sweep_runner.run_units(2, 2, lambda slot: sweep_runner.OnThread(counting, (slot,)))
    assert sorted(collected) == [0, 1]
