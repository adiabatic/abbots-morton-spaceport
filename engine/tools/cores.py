"""The cores a fan-out's width counts. `usable_cores` is how many this process may run on, and `split_cores` divides a count of them between the artifact cycle's two lanes."""

from __future__ import annotations

import os


def usable_cores() -> int:
    """Return the cores this process may run on, at least one: `os.process_cpu_count()`, which reads the affinity mask on Linux."""
    return os.process_cpu_count() or 1


def split_cores(cores: int) -> tuple[int, int]:
    """Return how a gated artifact cycle divides `cores` between its two lanes while the build lane runs: the build lane's share, which holds the build lane's steps and the gate pools sized beside gate:make-test (`artifact_cycle._contracts_pool_terms`), then the gate lane's share, which holds gate:make-test's pytest pool. The build lane takes the odd core, and each share is at least one, so on one core the two lanes share it."""
    return cores - cores // 2, max(1, cores // 2)
