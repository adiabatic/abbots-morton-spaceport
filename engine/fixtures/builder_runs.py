"""The stdout of one command of the font builder (`ams <command>`, `engine/pipeline/build_exec.py`), for the tests and the fixture writers that need its answer and no failure of it."""

from __future__ import annotations

from collections.abc import Sequence

from engine.pipeline import build_exec
from engine.tools import ams_program


def run(arguments: Sequence[str], *, timeout: float = build_exec.TIMEOUT) -> bytes:
    """Run the binary to completion and return its stdout. Raises `ams_program.RunError` as `build_exec.invoke` does, and for a nonzero exit, with the binary's stderr in the message."""
    finished = build_exec.invoke(arguments, timeout=timeout)
    if finished.returncode != 0:
        errors = finished.stderr.decode(errors="replace").strip()
        raise ams_program.RunError(
            f"the build binary exited {finished.returncode} on {arguments[0]}: {errors}"
        )
    return finished.stdout
