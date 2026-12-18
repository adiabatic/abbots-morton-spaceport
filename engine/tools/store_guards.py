"""The guards the table-diff accept (`engine.review.accept`), a hand-run writer of the verdict store, and the snapshot remake pass before they write. Each takes the artifact cycle's pass lock beside the store without waiting and holds it to its end (`pass_lock`), so no pass runs across it, and names the pass that holds it when it refuses (`pass_refusal`). The accept reads the served corpus's human units, so it first asks `make verdict-ready` and refuses while a blocking check fails (`readiness_refusal`), and it tells the open tabs to reload onto the store it emptied only when a review server listens that may write the store (`serves`)."""

from __future__ import annotations

import contextlib
import os
from collections.abc import Iterator
from pathlib import Path

from engine.review.store_lock import hold_flock, holder
from engine.tools.review_server import capabilities, server_listening

CYCLE = Path("var") / "cycle"
PASS_LOCK_NAME = "pass.lock"


def pass_lock_path_for(store: Path) -> Path:
    """Return the artifact cycle's pass lock beside the store, var/cycle/pass.lock, which for the live store is `artifact_cycle.pass_lock_path()`."""
    return Path(store).parent / CYCLE / PASS_LOCK_NAME


@contextlib.contextmanager
def pass_lock(store: Path) -> Iterator[None]:
    """Hold the artifact cycle's pass lock beside `store` without waiting, writing this process's pid into it as a pass does (`artifact_cycle.pass_lock`), so a pass that starts meanwhile names the holder while it waits. Raise `store_lock.LockBusy` while a pass holds it."""
    with hold_flock(pass_lock_path_for(store), blocking=False) as fd:
        os.ftruncate(fd, 0)
        os.pwrite(fd, f"{os.getpid()}\n".encode(), 0)
        yield


def serves(store: Path) -> bool:
    """Return whether a review server listens that may write `store`: its /capabilities answer names that store, or names none, as a listener that gives no answer does."""
    if not server_listening():
        return False
    answer = capabilities()
    served = answer.get("autosave") if isinstance(answer, dict) else None
    return not isinstance(served, str) or Path(served).resolve() == Path(store).resolve()


def pass_refusal(store: Path) -> str:
    """Return the refusal of a writer that found the pass lock beside `store` held (`pass_lock`), naming the holder's pid."""
    who = holder(pass_lock_path_for(store)) or "unknown"
    return f"a pass holds {pass_lock_path_for(store)} (pid {who}); wait for it to finish"


def readiness_refusal(result: dict, ready: bool, consequence: str) -> str | None:
    """Return the refusal a writer makes when `make verdict-ready`'s blocking checks fail (`status.BLOCKING` and the server's row), naming each failing blocking check with its remedy after `consequence`, what the writer cannot trust while they fail, or None when they pass. Checks that fail with the same detail and remedy, as every check does while the sweep binary cannot answer (`status.not_checked`), are named together once."""
    from engine.review.status import BLOCKING

    if ready:
        return None
    grouped: dict[tuple[str, str | None], list[str]] = {}
    for name, check in result["checks"].items():
        if check.get("level") == "fail" and (name in BLOCKING or name == "server"):
            grouped.setdefault((check["detail"], check.get("remedy")), []).append(name)
    failing = [
        f"{', '.join(names)}: {detail}" + (f" (remedy: {remedy})" if remedy else "")
        for (detail, remedy), names in grouped.items()
    ]
    return f"`make verdict-ready`'s blocking checks fail, so {consequence}: {'; '.join(failing)}"
