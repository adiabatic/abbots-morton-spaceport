"""Run the spec loader, `ams spec`, which every build and tool loads the rune store through (`spec_load.load_spec`): the Blood package `engine/spec-blood`. The opening comment of `engine/spec-blood/main.blood` gives the subcommands, their arguments and their exit statuses. `engine/tools/ams_program.py` builds the program and holds the lock its starts take.

The module lives under `engine/pipeline`, in the tables' stamp (`fingerprint.pipeline_code_paths`), because every build loads its spec through it. `spec_load` turns the loader's inputs into its command line and reads its answers.
"""

from __future__ import annotations

import subprocess
from collections.abc import Sequence
from typing import NamedTuple

from engine.tools import ams_program

# The word that names the loader's commands (`blood_build.GROUPS`).
GROUP = "spec"
# How a command of the loader starts. A test puts a stand-in here.
COMMAND = ams_program.command(GROUP)
# How long a load is waited for before it is killed: a limit that stops a hung process, not one that bounds a slow one.
TIMEOUT = 1800


class SpecRunError(ams_program.RunError):
    """The spec loader gave no answer, or answered with something other than its documents."""


class Answer(NamedTuple):
    """What one run of the loader returned: its exit status, stdout and stderr, decoded as UTF-8."""

    returncode: int
    stdout: str
    stderr: str


def run(arguments: Sequence[str], *, stdin: bytes | None = None) -> Answer:
    """Run a command of the loader with `arguments`, holding the relink lock shared for the spawn only, and wait for it. With `stdin`, the child's standard input carries those bytes and is then closed."""
    try:
        process = ams_program.spawn(
            [*COMMAND, *arguments],
            stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL,
        )
    except FileNotFoundError:
        raise ams_program.missing(COMMAND[0]) from None
    try:
        stdout, stderr = process.communicate(stdin, timeout=TIMEOUT)
    except subprocess.TimeoutExpired:
        process.kill()
        process.communicate()
        raise SpecRunError(f"the spec loader gave no answer within {TIMEOUT} seconds") from None
    return Answer(process.returncode, stdout.decode("utf-8"), stderr.decode("utf-8"))
