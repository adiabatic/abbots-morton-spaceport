"""Run the commands of the sweeps and of the review, `ams sweep <command>`: the font-versus-settlement sweeps, the review corpus build, the accepted snapshot and the accept's sweep, and the `data-expect` pin checker. They are the Blood package `engine/sweep-blood`, and `USAGE` in `engine/sweep-blood/main.blood` gives the subcommands with their arguments. The callers hold their subcommands' requests and answers: `engine/tools/sweep_run_exec.py` the sweep driver's, `engine/tools/sweep_exec.py` `shape`'s, `engine/review/review_corpus.py` the review corpus build's, `engine/review/snapshot_exec.py` the snapshot's take, load and install and the accept's sweep, and `engine/tools/pins_exec.py` the pin checker's `check-pins`, `check-texts` and `parse-glyph-names`.

`engine/tools/ams_program.py` builds the program and holds the lock its starts take. A caller that must not wait on a build (the review server's readiness check) gives `spawn` a `lock_timeout`, after which it gives up with `ams_program.BusyError`; one that starts the program with a `subprocess.Popen` of its own, as the artifact cycle starts the land (`artifact_cycle._do_land`), holds the lock for that spawn through `ams_program.spawn_held`; and one that must build nothing (a dry run, the review server) asks `ams_program.require_current` first.

The module imports no pipeline or review code, only the standard library and leaves of `engine/tools`, so the review corpus build and the root conftest can import it without importing the sweeps' pipeline code. It is in the corpus's `review_code` component (`fingerprint.review_code_paths`) and in gate:make-test's closure (`make_test_key.MAKE_TEST_ENGINE_FILES`) with the sources it builds from.
"""

from __future__ import annotations

import subprocess
from collections.abc import Sequence

from engine.tools import ams_program

# The word that names these commands (`blood_build.GROUPS`).
GROUP = "sweep"
# How one of these commands starts. A test puts a stand-in here.
COMMAND = ams_program.command(GROUP)
# How long a `run` call is waited for before it is killed: a limit that stops a hung process, not one that bounds a slow one.
TIMEOUT = 1800
# How long a caller that must not wait on a build waits for the relink lock before it gives up (`spawn`'s `lock_timeout`).
BUSY_WAIT_SECONDS = 2.0


def spawn(
    arguments: Sequence[str],
    *,
    stdin: int | None,
    stderr: int = subprocess.PIPE,
    pass_fds: Sequence[int] = (),
    lock_timeout: float | None = None,
) -> subprocess.Popen:
    """Start one of these commands with `arguments`, holding the relink lock shared for the spawn only, so a caller waits on the process without the lock. `pass_fds` are descriptors the process inherits under the same numbers, such as the corpus build's lifeline (`review_corpus._ask`). `lock_timeout`, when given, is the longest the caller waits for the lock while a build holds it, after which `ams_program.BusyError` is raised. Raises `ams_program.RunError` for a missing binary."""
    try:
        return ams_program.spawn(
            [*COMMAND, *arguments], stdin=stdin, stderr=stderr, pass_fds=pass_fds, lock_timeout=lock_timeout
        )
    except FileNotFoundError:
        raise ams_program.missing(COMMAND[0]) from None


def run(arguments: Sequence[str], stdin: bytes | None = None, *, timeout: float = TIMEOUT) -> bytes:
    """Run one of these commands to completion and return its stdout. Raises `ams_program.RunError` for a missing binary, a call that has not answered within `timeout` (after killing it), or a nonzero exit, with the binary's stderr in the message."""
    process = spawn(arguments, stdin=subprocess.PIPE if stdin is not None else None)
    try:
        stdout, stderr = process.communicate(stdin, timeout=timeout)
    except subprocess.TimeoutExpired:
        process.kill()
        process.communicate()
        raise ams_program.RunError(
            f"the sweep binary gave no answer within {timeout:.0f} seconds on {' '.join(arguments)}"
        ) from None
    if process.returncode != 0:
        errors = stderr.decode(errors="replace").strip()
        raise ams_program.RunError(
            f"the sweep binary exited {process.returncode} on {arguments[0]}: {errors}"
        )
    return stdout
