"""Run a command as a one-shot job of the user's service manager: launchd's on macOS, systemd's user manager on Linux. Each gives the job a process group of the kernel's that every process the command starts joins, a resource coalition on macOS and a cgroup on Linux, so the write meter (`engine/tools/write_meter.py`) reads the job's writes in its own basis. It is the launcher for the fault kit (`make fault-kit`). A cycle pass never launches through it: `make artifact-cycle ARGS=--detach` detaches one (`engine/tools/cycle_control.py`). The two managers differ only in the backend (`Launchd`, `SystemdUser`) that `job_backend` picks for the platform, which refuses any other.

A launch writes `var/jobs/<label>.plist` under the checkout, the job's description on both platforms. The label is `local.ams.<kind>.<checkout digest>.<stamp>`: the kind the caller names, the first eight hex digits of the SHA-256 of the checkout's path (`checkout_digest`), so two checkouts' jobs never share a label, and the UTC second the launch began, with `-2`, `-3` and so on after it when a launch of the same kind in that second holds the plain label (`write_job` creates the plist exclusively). The plist (`job_plist`) holds:

- `ProgramArguments`: the sleep guard (`sleep_guard`) ahead of the command, since neither manager holds a job's machine awake. On macOS it is `/usr/bin/caffeinate -i`, which holds off idle sleep: `caffeinate` execs the command and holds the assertion from a child it forks. On Linux it is a `/bin/sh -c` line that starts `systemd-inhibit --what=idle:sleep --mode=block` over a `tail --pid` of the shell in the background and then execs the command, so the inhibitor is the command's child and ends within a second of it; it holds off a suspend asked for by hand as well as an idle one, which `systemctl suspend -i` overrides. Either way the job's pid is the command's and a signal sent to the job reaches the command.
- `WorkingDirectory`: the checkout.
- `EnvironmentVariables`: `HOME`, `USER`, `LOGNAME`, `LANG`, `TMPDIR`, `PATH` and `UV_CACHE_DIR` as the caller has them, and every `AMS_*` variable the caller set, and nothing else (`job_environment`), so no secret in the caller's environment is written into the plist. Launchd adds a few of its own, `XPC_SERVICE_NAME` among them; the systemd user manager adds its own environment block (`systemctl --user show-environment`) and the variables it sets for every service, INVOCATION_ID among them.
- `StandardOutPath` and `StandardErrorPath`: the run's log, which the launcher empties first, as a shell's `>` would.
- On macOS only, the keys only launchd reads: `RunAtLoad` true and `KeepAlive` false, so the job runs once, at the bootstrap; `AbandonProcessGroup` true, so launchd leaves the processes still in the job's process group running when the command exits; `ProcessType` `Interactive`, the one value under which launchd applies no resource limits, since left unset it throttles CPU and I/O (launchd.plist(5)); and `LimitLoadToSessionType` `Aqua` and `Background`: a launch agent loads only into `Aqua` sessions by default, and `user/<uid>` is a `Background` session, where a bootstrap without the key fails with error 5.

On macOS the launcher bootstraps the plist into `gui/<uid>`, or into `user/<uid>` when that fails, as it does with no GUI login session, signals the job with `launchctl kill`, reads its state from `launchctl print` and boots it out at the end. On Linux it starts the plist's command as the transient service `<label>.service` with `systemd-run --user`, which puts it in a cgroup of its own under the user manager: `--remain-after-exit`, so the unit and its exit status stay until the launcher stops it, each `$` of the command doubled, since the manager expands `$NAME` in a service's command line and reads `$$` as one `$` (systemd-run's `--expand-environment=no` would do the same from systemd 254 on; the doubling works on every version), the working directory and the environment from the plist, standard input from the null device and both outputs appended to the log. It signals the job's main process with `systemctl --user kill --kill-whom=main`, reads its state from `systemctl --user show` (`parse_unit`), and at the end stops the unit, which kills whatever the command left in its cgroup, and resets it if it failed, which unloads it. A command that exits with a failure fails the unit, and systemd then kills what the command left running in its cgroup at once; after a clean exit that waits for the launcher's stop. The user manager runs only while the user has a session, unless lingering is on (`loginctl enable-linger`), so a logout of the last session stops a job then, detached or not.

The launcher then follows the log to standard output until the job exits, and forwards SIGINT, SIGTERM and SIGHUP to the job every time one arrives; a signal ignored when the launcher started stays ignored, so a launcher under `nohup` passes no hangup on. It takes the job's exit status from the manager: the exit code, or 128 plus the signal's number for a job a signal ended, as a shell reports one. Then it removes the job from the manager, deletes the plist and exits with that status. A launcher killed before then leaves the job running and its plist in `var/jobs/`, and `--attach` finishes it.

`--detach` returns once the job runs and prints its label and pid on standard output, `exited` in the pid's place for a job that has already ended. The job outlives the shell that launched it, since the manager runs it. `--attach LABEL` does the rest of a launch for a job under `var/jobs/`: it follows the log from its current end, forwards the stop signals, waits for the job to exit, removes it from the manager, deletes the plist and exits with the job's status. A plist whose job the manager no longer holds, as after a logout or a restart, is deleted and reported.

A failure of the launcher's own (a platform with neither manager, a job the manager refuses to start, a job that has not started `START_TIMEOUT_S` after it was handed over, a job someone else removed) prints the reason on standard error and exits 125, as `env` and `timeout` do for a failure of their own; a job it handed over is removed first. The module imports only the standard library.

Run as: uv run python -m engine.tools.job_launch --kind KIND --log FILE [--detach] -- COMMAND [ARG...]; or uv run python -m engine.tools.job_launch --attach LABEL.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import os
import plistlib
import re
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import BinaryIO, NamedTuple

ROOT = Path(__file__).resolve().parents[2]
JOBS_DIR = Path("var") / "jobs"
CAFFEINATE = "/usr/bin/caffeinate"
LAUNCHCTL = "/bin/launchctl"
SYSTEMD_RUN = "systemd-run"
SYSTEMCTL = "systemctl"
# The Linux sleep guard: an inhibitor the shell starts in the background over a `tail` that ends when the shell's pid does, before the shell execs the command in that pid.
LINUX_SLEEP_GUARD = (
    "/bin/sh",
    "-c",
    'systemd-inhibit --what=idle:sleep --mode=block --who=job_launch --why="a job_launch job is running" tail --pid=$$ -f /dev/null & exec "$@"',
    "job_launch",
)
ENVIRONMENT_NAMES = frozenset({"HOME", "USER", "LOGNAME", "LANG", "TMPDIR", "PATH", "UV_CACHE_DIR"})
ENVIRONMENT_PREFIX = "AMS_"
STOP_SIGNALS = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)
START_TIMEOUT_S = 30.0
POLL_S = 0.5
LAUNCHER_FAILURE = 125
READ_CHUNK_BYTES = 1 << 20
KIND = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
_FIELD = re.compile(r"^\t(\w[\w ]*?) = (.*)$", re.MULTILINE)
# `ExecMainCode` values: `waitid`'s CLD_EXITED, CLD_KILLED and CLD_DUMPED.
_CLD_EXITED = 1
_UNIT_PROPERTIES = (
    "LoadState",
    "MainPID",
    "ExecMainExitTimestampMonotonic",
    "ExecMainCode",
    "ExecMainStatus",
)


class JobError(RuntimeError):
    """A failure of the launcher's own, as opposed to the job's exit status."""


@dataclass(frozen=True)
class Job:
    label: str
    plist: Path
    log: Path


class Service(NamedTuple):
    """What the manager says of a job: its pid while it runs, and its exit status once it has exited."""

    pid: int | None
    status: int | None


def checkout_digest(root: Path) -> str:
    return hashlib.sha256(str(root.resolve()).encode()).hexdigest()[:8]


def job_environment(environ: Mapping[str, str]) -> dict[str, str]:
    return {
        name: value
        for name, value in environ.items()
        if name in ENVIRONMENT_NAMES or name.startswith(ENVIRONMENT_PREFIX)
    }


def sleep_guard(platform: str) -> tuple[str, ...]:
    """The words that go ahead of a job's command on `platform` to hold its machine awake (the module docstring)."""
    return (CAFFEINATE, "-i") if platform == "darwin" else LINUX_SLEEP_GUARD


def job_plist(
    label: str,
    command: Sequence[str],
    *,
    root: Path,
    log: Path,
    environ: Mapping[str, str],
    platform: str = sys.platform,
) -> dict[str, object]:
    plist: dict[str, object] = {
        "Label": label,
        "ProgramArguments": [*sleep_guard(platform), *command],
        "WorkingDirectory": str(root),
        "EnvironmentVariables": job_environment(environ),
    }
    if platform == "darwin":
        plist |= {
            "RunAtLoad": True,
            "KeepAlive": False,
            "AbandonProcessGroup": True,
            "ProcessType": "Interactive",
            "LimitLoadToSessionType": ["Aqua", "Background"],
        }
    return plist | {"StandardOutPath": str(log), "StandardErrorPath": str(log)}


def write_job(
    command: Sequence[str],
    *,
    kind: str,
    log: Path,
    root: Path,
    environ: Mapping[str, str],
    platform: str = sys.platform,
) -> Job:
    """Empty the job's log and create its plist under `root`'s `var/jobs/`, creating both directories as needed. The plist is created exclusively, so a label another launch holds is never reused, and a second launch of the kind in the same second takes the first free suffix."""
    if not command:
        raise ValueError("a job needs a command")
    if KIND.fullmatch(kind) is None:
        raise ValueError(f"a job's kind is lowercase letters and digits in hyphenated words, not {kind!r}")
    root = root.resolve()
    log = log.resolve()
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_bytes(b"")
    jobs = root / JOBS_DIR
    jobs.mkdir(parents=True, exist_ok=True)
    stem = f"local.ams.{kind}.{checkout_digest(root)}.{datetime.now(UTC):%Y%m%dT%H%M%SZ}"
    number = 1
    while True:
        label = stem if number == 1 else f"{stem}-{number}"
        plist = jobs / f"{label}.plist"
        try:
            with plist.open("xb") as stream:
                description = job_plist(
                    label, command, root=root, log=log, environ=environ, platform=platform
                )
                plistlib.dump(description, stream)
        except FileExistsError:
            number += 1
            continue
        return Job(label, plist, log)


def parse_service(text: str) -> Service:
    """Read `launchctl print`'s top-level fields, the lines one tab deep: `pid` while the job runs, then `last exit code` (`7`, or `78: EX_CONFIG`, and `(never exited)` before the first exit) or `last terminating signal` (`Terminated: 15`)."""
    fields = dict(_FIELD.findall(text))
    pid = int(fields["pid"]) if "pid" in fields else None
    status = None
    if fields.get("state") != "running":
        if "last terminating signal" in fields:
            status = 128 + int(fields["last terminating signal"].rsplit(":", 1)[1])
        elif (code := re.match(r"\d+", fields.get("last exit code", ""))) is not None:
            status = int(code.group())
    return Service(pid, status)


def parse_unit(text: str) -> Service | None:
    """Read `systemctl show`'s `NAME=value` lines for `_UNIT_PROPERTIES`, or return None for a unit the manager has not loaded. `MainPID` is 0 when no main process runs, and a nonzero `ExecMainExitTimestampMonotonic` says the main process exited, with `ExecMainCode` 1 for an exit, whose status is `ExecMainStatus`, and otherwise for a signal, whose number it is."""
    fields = dict(line.split("=", 1) for line in text.splitlines() if "=" in line)
    if fields.get("LoadState") != "loaded":
        return None
    pid = int(fields.get("MainPID") or 0) or None
    status = None
    if pid is None and int(fields.get("ExecMainExitTimestampMonotonic") or 0) > 0:
        code = int(fields.get("ExecMainStatus") or 0)
        status = code if int(fields.get("ExecMainCode") or 0) == _CLD_EXITED else 128 + code
    return Service(pid, status)


def _manager(*args: str) -> subprocess.CompletedProcess[str]:
    # A group of its own, so a Ctrl-C at the terminal reaches only the launcher, which forwards it to the job.
    return subprocess.run(list(args), capture_output=True, text=True, process_group=0, check=False)


def _message(result: subprocess.CompletedProcess[str]) -> str:
    return " ".join(result.stderr.split()) or f"exit {result.returncode}"


class Launchd:
    """macOS's backend: a launchd job in `gui/<uid>` or `user/<uid>`, named `<domain>/<label>`."""

    @staticmethod
    def _domains() -> tuple[str, str]:
        return f"gui/{os.getuid()}", f"user/{os.getuid()}"

    def start(self, job: Job) -> tuple[str, str]:
        """Bootstrap the plist into `gui/<uid>`, or `user/<uid>` when that fails, and return the service and the domain that took it."""
        refusals = []
        for domain in self._domains():
            result = _manager(LAUNCHCTL, "bootstrap", domain, str(job.plist))
            if result.returncode == 0:
                return f"{domain}/{job.label}", domain
            refusals.append(f"{domain}: {_message(result)}")
        raise JobError(f"launchctl bootstrap refused {job.plist.name} ({'; '.join(refusals)})")

    def read(self, service: str) -> Service:
        result = _manager(LAUNCHCTL, "print", service)
        if result.returncode != 0:
            raise JobError(f"launchctl print {service} failed: {_message(result)}")
        return parse_service(result.stdout)

    def kill(self, service: str, signum: int) -> None:
        _manager(LAUNCHCTL, "kill", signal.Signals(signum).name, service)

    def remove(self, service: str) -> None:
        _manager(LAUNCHCTL, "bootout", service)

    def find(self, label: str) -> str | None:
        return next(
            (
                f"{domain}/{label}"
                for domain in self._domains()
                if _manager(LAUNCHCTL, "print", f"{domain}/{label}").returncode == 0
            ),
            None,
        )

    def holders(self) -> str:
        return " or ".join(self._domains())


class SystemdUser:
    """Linux's backend: a transient service of the systemd user manager, named `<label>.service` (the module docstring)."""

    def start(self, job: Job) -> tuple[str, str]:
        spec = plistlib.loads(job.plist.read_bytes())
        unit = f"{job.label}.service"
        result = _manager(
            SYSTEMD_RUN,
            "--user",
            "--quiet",
            f"--unit={unit}",
            "--remain-after-exit",
            f"--working-directory={spec['WorkingDirectory']}",
            "--property=StandardInput=null",
            f"--property=StandardOutput=append:{spec['StandardOutPath']}",
            f"--property=StandardError=append:{spec['StandardErrorPath']}",
            *(f"--setenv={name}={value}" for name, value in spec["EnvironmentVariables"].items()),
            "--",
            *(word.replace("$", "$$") for word in spec["ProgramArguments"]),
        )
        if result.returncode != 0:
            raise JobError(f"systemd-run --user refused {job.plist.name} ({_message(result)})")
        return unit, "the systemd user manager"

    def _show(self, unit: str) -> Service | None:
        result = _manager(SYSTEMCTL, "--user", "show", unit, f"--property={','.join(_UNIT_PROPERTIES)}")
        if result.returncode != 0:
            raise JobError(f"systemctl --user show {unit} failed: {_message(result)}")
        return parse_unit(result.stdout)

    def read(self, service: str) -> Service:
        state = self._show(service)
        if state is None:
            raise JobError(f"the systemd user manager holds no {service}")
        return state

    def kill(self, service: str, signum: int) -> None:
        _manager(
            SYSTEMCTL,
            "--user",
            "kill",
            "--kill-whom=main",
            f"--signal={signal.Signals(signum).name}",
            service,
        )

    def remove(self, service: str) -> None:
        _manager(SYSTEMCTL, "--user", "stop", service)
        _manager(SYSTEMCTL, "--user", "reset-failed", service)

    def find(self, label: str) -> str | None:
        unit = f"{label}.service"
        return unit if self._show(unit) is not None else None

    def holders(self) -> str:
        return "the systemd user manager"


def job_backend(platform: str = sys.platform) -> Launchd | SystemdUser:
    """The service manager that runs jobs on `platform`, the one place the launcher chooses between them."""
    if platform == "darwin":
        return Launchd()
    if platform.startswith("linux"):
        return SystemdUser()
    raise JobError(f"a job needs macOS's launchd or Linux's systemd user manager, and this is {platform}")


def wait_started(backend: Launchd | SystemdUser, service: str) -> Service:
    deadline = time.monotonic() + START_TIMEOUT_S
    while True:
        state = backend.read(service)
        if state.pid is not None or state.status is not None:
            return state
        if time.monotonic() > deadline:
            raise JobError(f"{service} has not started {START_TIMEOUT_S:.0f} s after it was handed over")
        time.sleep(POLL_S)


def finish(backend: Launchd | SystemdUser, service: str, plist: Path) -> None:
    backend.remove(service)
    plist.unlink(missing_ok=True)


@contextlib.contextmanager
def _caught_signals() -> Iterator[list[int]]:
    """Queue SIGINT, SIGTERM and SIGHUP for forwarding instead of acting on them. A signal ignored on entry stays ignored, and off the main thread, where no handler can be installed, nothing is queued."""
    caught: list[int] = []
    previous = {}
    if threading.current_thread() is threading.main_thread():
        for signum in STOP_SIGNALS:
            handler = signal.getsignal(signum)
            if handler == signal.SIG_IGN:
                continue
            previous[signum] = signal.SIG_DFL if handler is None else handler
            signal.signal(signum, lambda received, _frame: caught.append(received))
    try:
        yield caught
    finally:
        for signum, handler in previous.items():
            signal.signal(signum, handler)


def _copy(stream: BinaryIO, out: BinaryIO | None) -> BinaryIO | None:
    """Copy what the log gained to `out`, and return None in its place once writing to it fails, as it does after the terminal closes, so the launcher still reaches its cleanup."""
    while chunk := stream.read(READ_CHUNK_BYTES):
        if out is None:
            continue
        try:
            out.write(chunk)
            out.flush()
        except OSError:
            out = None
    return out


def follow(
    backend: Launchd | SystemdUser,
    service: str,
    log: Path,
    *,
    offset: int,
    caught: list[int],
    out: BinaryIO | None,
) -> int:
    """Copy the log from `offset` to `out` and forward each queued signal until the job exits, and return its exit status. The state is read before the copy, so the copy after the state that shows the exit holds everything the job wrote."""
    with log.open("rb") as stream:
        stream.seek(offset)
        while True:
            while caught:
                backend.kill(service, caught.pop(0))
            state = backend.read(service)
            out = _copy(stream, out)
            if state.status is not None:
                return state.status
            time.sleep(POLL_S)


def launch(
    command: Sequence[str],
    *,
    kind: str,
    log: Path,
    detach: bool = False,
    root: Path = ROOT,
    environ: Mapping[str, str] | None = None,
    out: BinaryIO | None = None,
) -> int:
    """Run `command` as a one-shot job of the platform's service manager and return its exit status, or with `detach` return 0 once it runs. `out` takes the followed log, standard output by default."""
    backend = job_backend()
    environ = os.environ if environ is None else environ
    if detach:
        job, service = _handed_over(backend, command, kind=kind, log=log, root=root, environ=environ)
        try:
            state = wait_started(backend, service)
        except BaseException:
            finish(backend, service, job.plist)
            raise
        print(f"{job.label} {'exited' if state.pid is None else state.pid}", flush=True)
        print(
            f"job_launch: finish it with `uv run python -m engine.tools.job_launch --attach {job.label}`",
            file=sys.stderr,
            flush=True,
        )
        return 0
    with _caught_signals() as caught:
        job, service = _handed_over(backend, command, kind=kind, log=log, root=root, environ=environ)
        try:
            wait_started(backend, service)
            return follow(
                backend,
                service,
                job.log,
                offset=0,
                caught=caught,
                out=sys.stdout.buffer if out is None else out,
            )
        finally:
            finish(backend, service, job.plist)


def _handed_over(
    backend: Launchd | SystemdUser,
    command: Sequence[str],
    *,
    kind: str,
    log: Path,
    root: Path,
    environ: Mapping[str, str],
) -> tuple[Job, str]:
    job = write_job(command, kind=kind, log=log, root=root, environ=environ)
    try:
        service, holder = backend.start(job)
    except BaseException:
        job.plist.unlink(missing_ok=True)
        raise
    print(f"job_launch: {job.label} runs in {holder}, logging to {job.log}", file=sys.stderr, flush=True)
    return job, service


def attach(label: str, *, root: Path = ROOT, out: BinaryIO | None = None) -> int:
    """Finish a job a detached launch left under `root`'s `var/jobs/`: follow its log from the current end until it exits, remove it from the manager, delete its plist and return its exit status."""
    backend = job_backend()
    plist = root.resolve() / JOBS_DIR / f"{label}.plist"
    if not plist.is_file():
        raise JobError(f"no job {label} under {plist.parent}")
    log = Path(str(plistlib.loads(plist.read_bytes())["StandardOutPath"]))
    service = backend.find(label)
    if service is None:
        plist.unlink()
        raise JobError(f"no {label} in {backend.holders()}; its plist is deleted")
    offset = log.stat().st_size
    with _caught_signals() as caught:
        try:
            return follow(
                backend,
                service,
                log,
                offset=offset,
                caught=caught,
                out=sys.stdout.buffer if out is None else out,
            )
        finally:
            finish(backend, service, plist)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m engine.tools.job_launch",
        description="Run a command as a one-shot job of launchd (macOS) or the systemd user manager (Linux), in a resource coalition or cgroup of its own.",
    )
    parser.add_argument("--kind", help="what the job is, such as fault-kit; it goes into the label")
    parser.add_argument(
        "--log", type=Path, help="the run's log, which takes the job's standard output and error"
    )
    parser.add_argument(
        "--detach", action="store_true", help="return once the job runs, printing its label and pid"
    )
    parser.add_argument(
        "--attach", metavar="LABEL", help="finish a detached job: follow it, clean up, exit with its status"
    )
    parser.add_argument("command", nargs="*", help="the command to run, after --")
    args = parser.parse_args(argv)
    try:
        if args.attach is not None:
            if args.kind is not None or args.log is not None or args.detach or args.command:
                parser.error("--attach takes no other option and no command")
            return attach(args.attach)
        if args.kind is None or args.log is None or not args.command:
            parser.error("a launch needs --kind, --log and a command")
        if KIND.fullmatch(args.kind) is None:
            parser.error("--kind is lowercase letters and digits in hyphenated words")
        return launch(args.command, kind=args.kind, log=args.log, detach=args.detach)
    except (JobError, OSError) as error:
        print(f"job_launch: {error}", file=sys.stderr)
        return LAUNCHER_FAILURE


if __name__ == "__main__":
    raise SystemExit(main())
