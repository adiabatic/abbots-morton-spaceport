"""Run the commands of the sweeps and of the review, `ams sweep <command>`: a unit of the font-versus-settlement sweeps, which `ams conform` starts itself, the review corpus build, the accepted snapshot and the accept's sweep, and the `data-expect` pin checker. They are the Blood package `engine/sweep-blood`, and `USAGE` in `engine/sweep-blood/main.blood` gives the subcommands with their arguments. The callers hold their subcommands' requests and answers: `engine/review/review_corpus.py` the review corpus build's, `engine/review/snapshot_exec.py` the snapshot's take, load and install and the accept's sweep, and `engine/tools/pins_exec.py` the pin checker's `check-pins`, `check-texts` and `parse-glyph-names`.

`engine/tools/ams_program.py` has the program compiled and starts it. A caller that must compile nothing (a dry run, the review server) asks `ams_program.require_current` first.

The module imports no pipeline or review code, only the standard library and leaves of `engine/tools`, so the review corpus build and the root conftest can import it without importing the sweeps' pipeline code. It is in the corpus's `review_code` component (`fingerprint.review_code_paths`) and in gate:make-test's closure (`make_test_key.MAKE_TEST_ENGINE_FILES`) with the sources it builds from.
"""

from __future__ import annotations

import subprocess
from collections.abc import Sequence

from engine.tools import ams_program

# The word that names these commands (`ams_program.command`).
GROUP = "sweep"
# How one of these commands starts. A test puts a stand-in here.
COMMAND = ams_program.command(GROUP)
# How long a `run` call is waited for before it is killed: a limit that stops a hung process, not one that bounds a slow one.
TIMEOUT = 1800


def spawn(
    arguments: Sequence[str],
    *,
    stdin: int | None,
    stderr: int = subprocess.PIPE,
    pass_fds: Sequence[int] = (),
) -> subprocess.Popen:
    """Start one of these commands with `arguments`. `pass_fds` are descriptors the process inherits under the same numbers, such as the corpus build's lifeline (`review_corpus._ask`). Raises `ams_program.MissingError` for a missing binary."""
    try:
        return ams_program.spawn([*COMMAND, *arguments], stdin=stdin, stderr=stderr, pass_fds=pass_fds)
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
            f"the program gave no answer within {timeout:.0f} seconds on {' '.join(arguments)}"
        ) from None
    if process.returncode != 0:
        errors = stderr.decode(errors="replace").strip()
        raise ams_program.RunError(f"the program exited {process.returncode} on {arguments[0]}: {errors}")
    return stdout
