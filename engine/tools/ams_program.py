"""Start `ams`, the one program every tool here runs, and have it compiled first where the one on disk is not what its sources make. `engine/bootstrap.sh` compiles it, and `engine/ams-blood/main.blood` gives its commands: `ams kernel`, `ams spec` and `ams sweep` each run a command of one package, and any other `ams <command>` is the font builder's.

A command of a group starts with the group's word (`command`). `spawn` starts one, `invoke` runs one to its end and `output` returns the stdout of one that succeeds, for the modules that hold each group's requests and answers; a caller that wants a command of the font builder's run as a person follows it, a build or the fonts, uses `run`.

What of a checkout is current, the program says (`status`): the stamp of the tables its sources make, what a build of it would do, whether its Senior may be published and where its checks stand. It says of itself what it was compiled from (`record`). No Python works out any of it. `lend` gives another checkout what the script has made in this one.

The alphabet switch, `AMS_RUNES` (`RUNES_ENV`), narrows a build to a small alphabet for the fault kit: a caller hands it to a command that takes it as `--runes=` (`alphabet_token`), and the entry points that write the live tree refuse it outside the kit (`small_alphabet_refusal`).

The module imports only the standard library and leaves of `engine/tools`, so the root conftest can import the modules that use it.
"""

from __future__ import annotations

import contextlib
import fcntl
import functools
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any

from engine.tools import closure_record
from engine.tools.cycle_stop import stop_signals

REPO_ROOT = Path(__file__).resolve().parents[2]
# Where a compile puts the program, by a renaming, so one that starts it meanwhile gets the old one or the new one whole.
TARGET = Path("engine") / "blood-target"
BINARY = REPO_ROOT / TARGET / "ams"
BOOTSTRAP = Path("engine") / "bootstrap.sh"
# What the script leaves in a checkout: the source of HarfBuzz it downloads, by its hash, the library it compiles from that, and the program.
MADE = (Path("engine") / "harfbuzz", Path("engine") / "sweep-blood" / "harfbuzz", TARGET)
# The file beside the library that says what it was made from, and so that it is whole.
LIBRARY_MADE = MADE[1] / "made"
# The lock of the workspace's packages, which says which release of Blood compiles them (`pinned_blood`).
PACKAGE_LOCK = Path("engine") / "package.lock"
# How many lines of a failed compile the exception includes: the compiler reports the error in its last few lines.
BUILD_TAIL_LINES = 20
# The start of the line a failed run ends its stderr with.
ERROR_PREFIX = "ams: "
# How long a run that is told to stop is given to end before it is killed. It ends its own kernels, and takes back what no longer describes the files it was replacing.
STOP_SECONDS = 30.0
STATUS_FORMAT = "ams-status/1"
RECORD_FORMAT = "ams-record/1"
# Every file `ams status` may read of a checkout, and more, as patterns under its root: the data, the reviewed ledgers, the records and what a build left.
STATUS_FILES = (
    "*.yaml",
    "glyph_data/*.yaml",
    "glyph_data/runes/*.yaml",
    "engine/*.yaml",
    "engine/schema/*.json",
    "engine/out/*-green.json",
    "engine/out/build/*",
)
# How old a file's last change has to be before its times tell it from a later content of the same size, in nanoseconds: more than a step of the clock the system stamps files with.
SETTLED_AGE = 20_000_000
RUNES_ENV = "AMS_RUNES"
# `cycle_timings.CYCLE_RUN_ENV`, restated because importing `cycle_timings` would put its imports into every code closure that holds this module, and the value of it the fault kit runs its steps under.
CYCLE_RUN_ENV = "AMS_CYCLE_RUN"
FAULT_KIT_RUN = "fault-kit"

_BUILT = False
_BUILT_LOCK = threading.Lock()
_COMPILES = True


# How long `invoke` waits for a command before it kills it: a limit that stops a hung process, not one that bounds a slow one.
TIMEOUT = 1800


def command(group: str) -> tuple[str, ...]:
    """What starts a command of `group`, one of `build`, `kernel`, `spec` and `sweep`: the binary, which a test may replace with a stand-in (`BINARY`), and the word that names the group where it has one."""
    return (str(BINARY),) if group == "build" else (str(BINARY), group)


class BuildError(RuntimeError):
    """The program did not compile. Distinct from a run failure, which is a binary that exists and answered badly."""


class RunError(RuntimeError):
    """The program is missing, gave no answer, or did not run as asked. Each group's own run error is a subclass."""


class MissingError(RunError):
    """There is no binary to start."""


class StaleError(RunError):
    """The binary is missing, or is not the one its sources make (`require_current`)."""


def is_current(binary: Path | None = None, root: Path | None = None) -> bool:
    """Whether `binary` is the one the sources of the checkout `root` make, which it says itself: by default this checkout's program and its sources. An edit to a comment counts."""
    try:
        checked = subprocess.run(
            [binary or BINARY, "record", f"--root={root or REPO_ROOT}", "--check"],
            capture_output=True,
            stdin=subprocess.DEVNULL,
        )
    except OSError:
        return False
    return checked.returncode == 0


def missing() -> MissingError:
    return MissingError(f"no program at {BINARY}; run `make ams`")


def require_current() -> None:
    """Return when the binary is the one its sources make, and raise `StaleError`, naming `make ams`, when it is missing or is not. It compiles nothing, for a caller that must not."""
    if not BINARY.is_file():
        raise StaleError(str(missing()))
    if not is_current():
        raise StaleError(f"the program at {BINARY} is not the one its sources make; run `make ams`")


def build_binary() -> None:
    """Have `engine/bootstrap.sh` compile the program, which does nothing when it is current. What the script and the compiler say goes to this process's standard error as they say it, and the exception for a program that does not compile has the last of it."""
    said: list[str] = []
    with subprocess.Popen(
        [REPO_ROOT / BOOTSTRAP],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        errors="replace",
    ) as process:
        assert process.stdout is not None
        for line in process.stdout:
            said.append(line)
            print(line, end="", file=sys.stderr, flush=True)
    if process.returncode != 0:
        raise BuildError(f"the program did not compile:\n{''.join(said[-BUILD_TAIL_LINES:]).rstrip()}")


def ensure_built() -> None:
    """Run `build_binary` once per process and do nothing on later calls, which a suite or a stage that starts the program hundreds of times makes. A thread that calls it while another compiles waits for it. A caller that wants the sources looked at again calls `ensure_current`. In a process that compiles nothing (`compile_nothing`) each call is `require_current`."""
    global _BUILT
    if not _COMPILES:
        return require_current()
    if _BUILT:
        return
    with _BUILT_LOCK:
        if not _BUILT:
            build_binary()
            _BUILT = True


def ensure_current() -> None:
    """Compile the program unless it is the one its sources make now, however early this process last looked. A caller that runs for minutes calls it before a step that has to run the sources as they stand, and so does one that takes a key over the program's code (`record`), which is that of the program on disk."""
    global _BUILT
    if not _COMPILES:
        return require_current()
    build_binary()
    _BUILT = True


def compile_nothing() -> None:
    """Have every call here that would compile the program refuse one that is not current instead, naming `make ams`: for the review server, which answers while it runs for days and would hold a request for as long as a compile takes."""
    global _COMPILES
    _COMPILES = False


def lend(root: Path, source: Path = REPO_ROOT) -> None:
    """Copy into the checkout `root` what the script has made in `source` (`MADE`), so that the script downloads and compiles there only what `source` lacks or its sources make otherwise. A checkout whose own program is current keeps what it has. The copy waits for a compile in `source` to end, by the script's lock. A copy that is cut off, by a kill among others, leaves nothing the script takes for whole: it holds the source to its hash and the program to its record, and what says that the library is whole is copied last (`LIBRARY_MADE`). Raises `OSError` for a copy that fails, `shutil.Error` among them."""
    if is_current(root / TARGET / BINARY.name, root) or not (source / TARGET).is_dir():
        return
    with (source / TARGET / ".bootstrap.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_SH)
        (root / LIBRARY_MADE).unlink(missing_ok=True)
        for folder in MADE:
            if (source / folder).is_dir():
                last = [LIBRARY_MADE.name] if folder == LIBRARY_MADE.parent else []
                left_out = shutil.ignore_patterns(".*", *last)
                shutil.copytree(source / folder, root / folder, ignore=left_out, dirs_exist_ok=True)
        if (source / LIBRARY_MADE).is_file():
            shutil.copyfile(source / LIBRARY_MADE, root / LIBRARY_MADE)


def pinned_blood(lock: str) -> str:
    """The release of Blood that the text of an `engine/package.lock` takes Blood's own packages from, which is the one that compiles them (`engine/bootstrap.sh` reads it so). Raises `ValueError` when it names none, or several."""
    entries = re.findall(r'url: "([^"]*)"[^}]*?ref: "refs/tags/v([^"]+)"', lock)
    releases = {release for url, release in entries if url.endswith("/blood.git")}
    if len(releases) != 1:
        raise ValueError("the lock takes its packages from no one release of Blood")
    return releases.pop()


def adopt_parent_build() -> None:
    """Make `ensure_built` do nothing in this process: for a process whose parent ran `ensure_built` before starting it, an xdist worker of the font suite (the root conftest's `pytest_configure`), and for a caller that has found the binary current (`require_current`) and must compile nothing, the accept's dry run (`accept.run`)."""
    global _BUILT
    _BUILT = True


def spawn(
    group: str,
    arguments: Sequence[str],
    *,
    stdin: int | None,
    stderr: int | None = subprocess.PIPE,
    pass_fds: Sequence[int] = (),
) -> subprocess.Popen[Any]:
    """Start the command of `group` with `arguments`, its stdout on a pipe. `stdin` is the child's standard input as `subprocess.Popen` takes it. `pass_fds` are the descriptors the child inherits at their own numbers; `subprocess` closes every other one. Raises `MissingError` for a missing binary."""
    try:
        return subprocess.Popen(
            [*command(group), *arguments],
            stdin=stdin,
            stdout=subprocess.PIPE,
            stderr=stderr,
            pass_fds=tuple(pass_fds),
        )
    except FileNotFoundError:
        raise missing() from None


def no_answer(arguments: Sequence[str], timeout: float) -> str:
    """The message of a command that gave no answer within `timeout` seconds and was killed."""
    return f"the program gave no answer within {timeout:.0f} seconds on {' '.join(arguments)}"


def invoke(
    group: str, arguments: Sequence[str], *, stdin: bytes | None = None, timeout: float = TIMEOUT
) -> subprocess.CompletedProcess[bytes]:
    """Run the command of `group` with `arguments` to its end, `stdin` on its standard input or none, and return its exit status, stdout and stderr, whatever the status. Raises `MissingError` for a missing binary and `RunError` for a command that has not answered within `timeout`, which it kills, as it does one an exception interrupts."""
    process = spawn(group, arguments, stdin=subprocess.DEVNULL if stdin is None else subprocess.PIPE)
    try:
        stdout, stderr = process.communicate(stdin, timeout=timeout)
    except BaseException as error:
        process.kill()
        process.communicate()
        if isinstance(error, subprocess.TimeoutExpired):
            raise RunError(no_answer(arguments, timeout)) from None
        raise
    return subprocess.CompletedProcess([*command(group), *arguments], process.returncode, stdout, stderr)


def output(
    group: str, arguments: Sequence[str], *, stdin: bytes | None = None, timeout: float = TIMEOUT
) -> bytes:
    """The stdout of `invoke`. Raises `RunError` as `invoke` does, and for a nonzero exit, with the command's stderr in the message."""
    finished = invoke(group, arguments, stdin=stdin, timeout=timeout)
    if finished.returncode != 0:
        errors = finished.stderr.decode(errors="replace").strip()
        raise RunError(f"the program exited {finished.returncode} on {arguments[0]}: {errors}")
    return finished.stdout


def run(arguments: Sequence[str], *, stream: bool = False) -> subprocess.CompletedProcess[str]:
    """Build the program unless this process has, run a command of the font builder's to its end, and return its exit status, its standard output and its standard error, whatever the status. With `stream`, what the run writes on standard error goes where this process's does as it comes, for a command a person follows, and the result holds none of it. A stop of this process is passed on: the run is told to end, and killed when it is still there `STOP_SECONDS` later. Raises `BuildError` for a program that does not compile and `MissingError` for one that is gone."""
    ensure_built()
    process: subprocess.Popen[bytes] | None = None
    with stop_signals():
        try:
            process = spawn(
                "build", arguments, stdin=subprocess.DEVNULL, stderr=None if stream else subprocess.PIPE
            )
            said, errors = process.communicate()
        except BaseException:
            if process is not None:
                process.terminate()
                with contextlib.suppress(subprocess.TimeoutExpired):
                    process.communicate(timeout=STOP_SECONDS)
                process.kill()
                process.wait()
            raise
    return subprocess.CompletedProcess(
        [*command("build"), *arguments],
        process.returncode,
        said.decode(errors="replace"),
        (errors or b"").decode(errors="replace"),
    )


def failure(ran: subprocess.CompletedProcess[str]) -> str:
    """What a run that failed wrote of it: its message, less the program's name, or all of its standard error where it names none."""
    _, named, message = f"\n{ran.stderr}".partition(f"\n{ERROR_PREFIX}")
    return (message if named else ran.stderr).strip() or f"{Path(ran.args[0]).name} exited {ran.returncode}"


def answer(arguments: Sequence[str]) -> dict[str, Any]:
    """Run a command that answers in JSON (`run`), its lines going where this process's do as they come, and return the object it answered, whatever the exit status: that of `ams build --answer`, which `engine/build-blood/build_command.blood` specifies, says why a build is red. Raises `RunError` for a run that answered nothing, which has written why."""
    ran = run(arguments, stream=True)
    try:
        document = json.loads(ran.stdout)
    except ValueError:
        document = None
    if not isinstance(document, dict):
        raise RunError(f"ams {arguments[0]} gave no answer (exit {ran.returncode})")
    return document


def files_key(paths: Iterable[Path]) -> object:
    """What tells the files of `paths` that are there from a later content of theirs, by what `stat` says of each: the path, the inode, the size, and the times of the last change to the content and to the file. It is equal to no other key while one of them changed so recently that another change could leave its times as they are (`SETTLED_AGE`), so an answer kept under it is asked for again."""
    now = time.time_ns()
    states = []
    for path in paths:
        try:
            found = path.stat()
        except OSError:
            continue
        states.append((str(path), found.st_ino, found.st_size, found.st_mtime_ns, found.st_ctime_ns))
    settled = all(now - changed > SETTLED_AGE for *_rest, changed in states)
    return tuple(states) if settled else (tuple(states), now)


def _document(arguments: Sequence[str], form: str) -> dict[str, Any]:
    ran = run(arguments)
    if ran.returncode != 0:
        raise RunError(failure(ran))
    try:
        document = json.loads(ran.stdout)
    except ValueError:
        document = None
    if not isinstance(document, dict) or document.get("format") != form:
        raise RunError(f"ams {arguments[0]} answered something other than an {form} document")
    return document


@functools.lru_cache(maxsize=8)
def _status_document(root: Path, _alphabet: str | None, _files: object) -> dict[str, Any]:
    return _document(["status", f"--root={root}", "--json"], STATUS_FORMAT)


@functools.lru_cache(maxsize=1)
def _record_document(_files: object) -> dict[str, Any]:
    return _document(["record", f"--root={REPO_ROOT}"], RECORD_FORMAT)


def record() -> dict[str, Any]:
    """Return the program's record of what it was compiled from, once it is compiled (`engine/build-blood/program_record.blood` specifies it): `code`, the digest of all its code, and the digests of the parts that make the tables and the font. An edit to a comment moves none of them, so a key over the program's code holds the one it is about. It is this checkout's program that a key names, over whatever root its other lines are, since that is the program that runs over it; an edit to the sources moves the key once the program is compiled again."""
    sys.audit(closure_record.PROGRAM_EVENT, "build")
    ensure_built()
    return _record_document(files_key([BINARY]))


def status(root: Path = REPO_ROOT) -> dict[str, Any]:
    """Return what `ams status --json` says of the checkout `root` (`engine/build-blood/status_command.blood` specifies it): `tables`, the stamp of the tables the sources on disk make; `build`, what `ams build` would do there and why; and `font`, whether the Senior on disk is what the sources make, and why not. It is by the program on disk, which this builds first unless this process has, so in a process that runs for days an edit to the program's sources shows once the program is built again. The answer is kept for as long as `stat` says the same of every file it is about, and no caller changes it."""
    root = Path(os.path.abspath(root))
    sys.audit(closure_record.PROGRAM_EVENT, "checkout")
    ensure_built()
    files = [path for pattern in STATUS_FILES for path in sorted(root.glob(pattern))]
    return _status_document(root, os.environ.get(RUNES_ENV), files_key([*files, BINARY]))


def switch_runes() -> tuple[str, ...] | None:
    """Return the rune names the alphabet switch (`RUNES_ENV`) lists, sorted and without repeats, or None when it is unset. The value is a comma-separated list of rune names, and blanks around a name are dropped. A set value that names nothing gives an empty tuple, which the loader refuses."""
    value = os.environ.get(RUNES_ENV)
    if value is None:
        return None
    return tuple(sorted({name.strip() for name in value.split(",") if name.strip()}))


def alphabet_token() -> str | None:
    """Return the alphabet token, the switch's rune names (`switch_runes`) joined by commas, or None when the switch is unset. It is how `ams build --runes` and `ams spec --runes` take them, and a build of them carries it in its stamps (`alphabet_token` in `engine/build-blood/build_state.blood`)."""
    runes = switch_runes()
    return None if runes is None else ",".join(runes)


def small_alphabet_refusal(what: str) -> str | None:
    """Return why `what`, an entry point that writes the live tree's builds, corpus or verdict store, refuses to run, or None when it may. It refuses while the alphabet switch (`RUNES_ENV`) is set, unless `CYCLE_RUN_ENV` says the fault kit started it (`FAULT_KIT_RUN`), so a shell that leaks the switch cannot build a small alphabet into the live tree. The artifact cycle and the review build each call it first, and the land and `ams build` refuse in the same words (`small_alphabet_refusal` in `engine/sweep-blood/land.blood`, `switched_alphabet` in `engine/build-blood/stamped_checkout.blood`)."""
    if RUNES_ENV not in os.environ or os.environ.get(CYCLE_RUN_ENV) == FAULT_KIT_RUN:
        return None
    return (
        f"{what} refuses: {RUNES_ENV} is set ({os.environ[RUNES_ENV]!r}), which narrows the alphabet, "
        f"and only the fault kit ({CYCLE_RUN_ENV}={FAULT_KIT_RUN}) builds a small alphabet, in a tree of its own; "
        f"unset {RUNES_ENV} to run {what} on the whole alphabet"
    )
