"""Run the font builder's commands, `ams <command>`, which make a build and settle in process: the Blood package `engine/build-blood`. The opening comment of `engine/build-blood/main.blood` lists the subcommands, each with the file whose opening comment gives its request and its answer. `engine/tools/ams_program.py` has the program compiled and starts it.

`invoke` returns the exit status, stdout and stderr whatever they are. The commands that people and passes run, a build, the fonts, the sweeps and the replay, go through `ams_program.run`.

No build key holds this module, since the program it starts decides what a build makes.
"""

from __future__ import annotations

import subprocess
from collections.abc import Mapping, Sequence

from engine.tools import ams_program

# The builder's name among the groups of commands (`ams_program.command`).
GROUP = "build"
# How a command of the builder starts. A test puts a stand-in here.
COMMAND = ams_program.command(GROUP)
# How long a run is waited for before it is killed: a limit that stops a hung process, not one that bounds a slow one.
TIMEOUT = 1800


def spawn(
    arguments: Sequence[str],
    *,
    stdin: int | None,
    pass_fds: Sequence[int] = (),
    env: Mapping[str, str] | None = None,
) -> subprocess.Popen:
    """Start a command of the builder with `arguments`. The process inherits the descriptors `pass_fds` names at their own numbers, and runs in the environment `env`, or in this process's own when it is None. Raises `ams_program.MissingError` for a missing binary."""
    try:
        return ams_program.spawn([*COMMAND, *arguments], stdin=stdin, pass_fds=pass_fds, env=env)
    except FileNotFoundError:
        raise ams_program.missing(COMMAND[0]) from None


def invoke(arguments: Sequence[str], *, timeout: float = TIMEOUT) -> subprocess.CompletedProcess[bytes]:
    """Run the binary to completion with no standard input and return its exit status, stdout and stderr, whatever the status. Raises `ams_program.RunError` for a missing binary or a call that has not answered within `timeout`, after killing it."""
    process = spawn(arguments, stdin=subprocess.DEVNULL)
    try:
        stdout, stderr = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        process.kill()
        process.communicate()
        raise ams_program.RunError(
            f"the program gave no answer within {timeout:.0f} seconds on {' '.join(arguments)}"
        ) from None
    return subprocess.CompletedProcess([*COMMAND, *arguments], process.returncode, stdout, stderr)


ERROR_PREFIX = ams_program.ERROR_PREFIX
