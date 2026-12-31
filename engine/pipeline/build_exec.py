"""Run the font builder's commands, `ams <command>`, which make a build and settle in process: the Blood package `engine/build-blood`. The opening comment of `engine/build-blood/main.blood` lists the subcommands, each with the file whose opening comment gives its request and its answer. `engine/tools/ams_program.py` builds the program and holds the lock its starts take.

`spawn` waits for a build that is replacing the binary, or, for a caller that must not (the review app's live kern preview), refuses at once while a build holds the lock (`ams_program.BusyError`), or when the binary does not run the code on disk (`ams_program.StaleError`). `run` returns a clean run's stdout and raises on any other exit; `invoke` returns the exit status, stdout and stderr whatever they are. `run_command_line` is the command lines' path: `python -m engine.pipeline.explain` and `engine/tools/probe.py` are the program's subcommands over the rune files' dump. `follow` runs the commands that start kernels and replace a build's files.

The module lives under `engine/pipeline`, in the tables' stamp (`fingerprint.pipeline_code_paths`), because every build runs the program's after-tables run through it.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import IO

from engine.pipeline import kernel_exec
from engine.tools import ams_program
from engine.tools.peak_rss import ReapedPeaks, reap_peaks_bytes

# The builder's name among the groups of commands (`blood_build.GROUPS`).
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
    wait_for_relink: bool = True,
    env: Mapping[str, str] | None = None,
) -> subprocess.Popen:
    """Start a command of the builder with `arguments`, holding the relink lock shared for the spawn only, so a caller waits on the process without the lock. The process inherits the descriptors `pass_fds` names at their own numbers, and runs in the environment `env`, or in this process's own when it is None. Raises `ams_program.RunError` for a missing binary, and, without `wait_for_relink`, which is for a caller that builds nothing, `ams_program.BusyError` at once while a build holds the lock and `ams_program.StaleError` for a binary that does not run the code on disk (`ams_program.runs_other_code`)."""
    try:
        return ams_program.spawn(
            [*COMMAND, *arguments],
            stdin=stdin,
            pass_fds=pass_fds,
            env=env,
            lock_timeout=None if wait_for_relink else 0.0,
            same_code=not wait_for_relink,
        )
    except FileNotFoundError:
        raise ams_program.missing(COMMAND[0]) from None


def exited_by(process: subprocess.Popen, deadline: float) -> bool:
    """Whether `process` has exited by `deadline` (a `time.monotonic` value), waited for without reaping it, so `peak_rss.reap_peaks_bytes` can still read its peaks: the bound a caller that reads the binary's pipes on threads and reaps it for its peaks puts on the exit as well as on the reads, so a binary that closes its pipes and keeps running, or answers and lingers, holds it no longer than one that keeps them open. Without `os.waitid` it is reaped here, and its peaks are not read."""
    if not hasattr(os, "waitid"):
        try:
            process.wait(max(0.0, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            return False
        return True
    while True:
        try:
            if os.waitid(os.P_PID, process.pid, os.WEXITED | os.WNOWAIT | os.WNOHANG) is not None:
                return True
        except ChildProcessError:
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.01)


def invoke(
    arguments: Sequence[str], *, timeout: float = TIMEOUT, wait_for_relink: bool = True
) -> subprocess.CompletedProcess[bytes]:
    """Run the binary to completion with no standard input and return its exit status, stdout and stderr, whatever the status. Raises `ams_program.RunError` for a missing binary or a call that has not answered within `timeout`, after killing it, and what `spawn` raises without `wait_for_relink`."""
    process = spawn(arguments, stdin=subprocess.DEVNULL, wait_for_relink=wait_for_relink)
    try:
        stdout, stderr = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        process.kill()
        process.communicate()
        raise ams_program.RunError(
            f"the build binary gave no answer within {timeout:.0f} seconds on {' '.join(arguments)}"
        ) from None
    return subprocess.CompletedProcess([*COMMAND, *arguments], process.returncode, stdout, stderr)


def run(arguments: Sequence[str], *, timeout: float = TIMEOUT) -> bytes:
    """Run the binary to completion and return its stdout. Raises `ams_program.RunError` as `invoke` does, and for a nonzero exit, with the binary's stderr in the message."""
    finished = invoke(arguments, timeout=timeout)
    if finished.returncode != 0:
        errors = finished.stderr.decode(errors="replace").strip()
        raise ams_program.RunError(
            f"the build binary exited {finished.returncode} on {arguments[0]}: {errors}"
        )
    return finished.stdout


# The start of the line a failed run ends its stderr with.
ERROR_PREFIX = "ams: "
# How long `follow` waits for its readers of a process that has ended, whose pipes close with it unless something else holds them open.
DRAIN_SECONDS = 10.0


@dataclass(frozen=True)
class Followed:
    """A run `follow` waited out: its exit status, its stdout, the message it ended its stderr with, less the binary's name, or nothing, and the reaped process's peaks."""

    status: int
    stdout: bytes
    message: str
    peaks: ReapedPeaks


def follow(
    arguments: Sequence[str],
    *,
    say: Callable[[str], None],
    timeout: float,
    grace: float,
    env: Mapping[str, str] | None = None,
    pass_fds: Sequence[int] = (),
    error: type[ams_program.RunError] = ams_program.RunError,
) -> Followed:
    """Run the binary to its end, handing `say` each line it writes on stderr as it comes, on a thread of this call's own, up to the line that starts its error message (`ERROR_PREFIX`), and return how it ended, whatever the status. It is how the subcommands that start kernels and replace a build's files are run (`build-tables` and `run`), and the one that makes the fonts alone (`after-tables`), so a run that has to be stopped is stopped with a SIGTERM, on which the binary kills its kernels, takes back what no longer describes the build and exits (`engine/build-blood/run_watch.blood`, **The rule for a stop.**), and is killed only when it is still there `grace` seconds later. The binary inherits the descriptors `pass_fds` names.

    It is stopped when it has not ended within `timeout` seconds, which raises `error`, as does a run that has ended while something it started holds its pipes open `DRAIN_SECONDS` later; when `say` raises, whose exception is raised here; and when this process is told to stop, by a SIGINT, a SIGTERM or a SIGHUP, each of which raises `KeyboardInterrupt` in the main thread for the length of the call (`kernel_exec._stop_signals_interrupt`), so a stop that reaches this process alone leaves no build running, one that arrives while a run is being stopped for another reason among them.
    """
    failures: list[BaseException] = []
    held: list[str] = []
    saying = threading.Event()
    answered: list[bytes] = []

    def read_stdout(stream: IO[bytes]) -> None:
        answered.append(stream.read())

    def read_stderr(stream: IO[bytes]) -> None:
        for raw in stream:
            line = raw.decode(errors="replace").rstrip("\n")
            if held or line.startswith(ERROR_PREFIX):
                held.append(line)
                continue
            if failures:
                continue
            saying.set()
            try:
                say(line)
            except BaseException as raised:
                failures.append(raised)
            saying.clear()

    readers: dict[IO[bytes], threading.Thread] = {}
    process: subprocess.Popen | None = None
    with kernel_exec._stop_signals_interrupt():
        try:
            process = spawn(arguments, stdin=subprocess.DEVNULL, pass_fds=pass_fds, env=env)
            deadline = time.monotonic() + timeout
            assert process.stdout is not None and process.stderr is not None
            for read, stream in ((read_stdout, process.stdout), (read_stderr, process.stderr)):
                readers[stream] = threading.Thread(target=read, args=(stream,), daemon=True)
                readers[stream].start()
            drained: float | None = None
            for reader in readers.values():
                # A step at a time, so a caller whose `say` has failed is not held by a process that does not stop, nor by one that has ended and whose pipes something it started holds open.
                while (
                    reader.is_alive()
                    and not failures
                    and time.monotonic() < min(deadline, drained or deadline)
                ):
                    reader.join(min(0.25, max(0.0, deadline - time.monotonic())))
                    if saying.is_set():
                        # What a line waits for is this process's own reader, as a terminal its user has paused.
                        drained = None
                    elif drained is None and exited_by(process, 0.0):
                        drained = time.monotonic() + DRAIN_SECONDS
            if failures:
                raise failures[0]
            if drained is not None and drained <= time.monotonic() < deadline:
                raise error(
                    f"the build binary ended on {arguments[0]}, and something it started still holds its output open"
                )
            exited = exited_by(process, deadline)
            if not exited or any(reader.is_alive() for reader in readers.values()):
                raise error(f"the build binary gave no answer within {timeout:.0f} seconds on {arguments[0]}")
            peaks = reap_peaks_bytes(process)
            if process.returncode is None:
                process.wait()
        except BaseException:
            if process is not None:
                try:
                    process.terminate()
                    exited_by(process, time.monotonic() + grace)
                finally:
                    # Reached by a stop that lands in the wait above too. A process that has exited is not touched.
                    process.kill()
                    process.wait()
            raise
        finally:
            if process is not None:
                drained = time.monotonic() + DRAIN_SECONDS
                for stream in (process.stdout, process.stderr):
                    assert stream is not None
                    reader = readers.get(stream)
                    if reader is not None and reader.ident is not None:
                        reader.join(max(0.0, drained - time.monotonic()))
                    # A close waits for a read another thread has under way, so a stream something else holds open is left to its reader.
                    if reader is None or not reader.is_alive():
                        stream.close()
    assert process is not None and process.returncode is not None
    return Followed(
        process.returncode, answered[0], "\n".join(held).strip().removeprefix(ERROR_PREFIX), peaks
    )


HELP_FLAGS = frozenset(("-h", "--help"))


def run_command_line(
    subcommand: str,
    arguments: Sequence[str] | None,
    spec_dump: Callable[[], bytes],
    usage: str,
    help_text: str,
) -> int:
    """A command line over `ams <subcommand>`: run it on the spec dump `spec_dump` returns (`kernel_io.spec_bytes`'s bytes, which `spec_load.default_dump` takes from the spec loader) and return the exit status the command line exits with. `arguments` default to this process's command line.

    - With `-h` or `--help` among the arguments, `usage` and `help_text` go to stdout, and nothing is loaded or run; the status is 0.
    - Otherwise the binary runs as `ams <subcommand> <dump> <arguments>`. The dump is written to a file in a scratch directory removed when the run ends.
    - A usage mistake, the binary's exit 2, writes the line the binary names it with, if it gave one, and then `usage`, in place of the binary's usage, which names a binary and a `<spec>` the person did not type.
    - A binary killed by a signal writes `ams: killed by signal <N>` and no stdout; the status is 128 plus the signal's number, as a shell gives it.
    - Any other run writes the binary's stdout and stderr as they are and exits as it exited.
    """
    given = list(sys.argv[1:] if arguments is None else arguments)
    if HELP_FLAGS & set(given):
        sys.stdout.write(f"{usage}\n{help_text}")
        sys.stdout.flush()
        return 0
    dump_bytes = spec_dump()
    ams_program.ensure_built()
    with tempfile.TemporaryDirectory() as scratch:
        dump = Path(scratch) / "spec.json"
        dump.write_bytes(dump_bytes)
        finished = invoke([subcommand, str(dump), *given])
    if finished.returncode < 0:
        signal = -finished.returncode
        sys.stderr.write(f"ams: killed by signal {signal}\n")
        sys.stderr.flush()
        return 128 + signal
    if finished.returncode == 2:
        first = finished.stderr.decode().split("\n", 1)[0]
        reason = f"{first}\n" if first.startswith("ams: ") else ""
        sys.stderr.write(f"{reason}{usage}\n")
        sys.stderr.flush()
        return 2
    sys.stdout.write(finished.stdout.decode())
    sys.stdout.flush()
    sys.stderr.write(finished.stderr.decode())
    sys.stderr.flush()
    return finished.returncode
