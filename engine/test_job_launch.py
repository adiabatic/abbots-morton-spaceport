import io
import os
import plistlib
import re
import shutil
import subprocess
import sys
from datetime import datetime

import pytest

from engine.tools import job_launch

ENVIRON = {
    "HOME": "/Users/someone",
    "USER": "someone",
    "LOGNAME": "someone",
    "LANG": "en_US.UTF-8",
    "TMPDIR": "/var/folders/xy/T/",
    "PATH": "/opt/bin:/usr/bin:/bin",
    "UV_CACHE_DIR": "/checkout/.uv-cache",
    "AMS_CYCLE_RUN": "fault-kit",
    "AMS_KERNEL_THREADS": "4",
    "GITHUB_TOKEN": "secret",
    "SHELL": "/bin/zsh",
    "XAMS_LOOKALIKE": "1",
}
PASSED = (
    "HOME",
    "USER",
    "LOGNAME",
    "LANG",
    "TMPDIR",
    "PATH",
    "UV_CACHE_DIR",
    "AMS_CYCLE_RUN",
    "AMS_KERNEL_THREADS",
)


def test_the_plist_runs_the_command_under_caffeinate_with_only_the_whitelisted_environment(tmp_path):
    log = tmp_path / "logs" / "series.log"
    log.parent.mkdir()
    log.write_text("an earlier run\n")
    environ = ENVIRON
    command = ["uv", "run", "python", "-m", "engine.tools.fault_kit"]

    job = job_launch.write_job(
        command, kind="fault-kit", log=log, root=tmp_path, environ=environ, platform="darwin"
    )

    root = tmp_path.resolve()
    assert re.fullmatch(
        rf"local\.ams\.fault-kit\.{job_launch.checkout_digest(root)}\.\d{{8}}T\d{{6}}Z", job.label
    )
    assert job.plist == root / "var" / "jobs" / f"{job.label}.plist"
    assert plistlib.loads(job.plist.read_bytes()) == {
        "Label": job.label,
        "ProgramArguments": ["/usr/bin/caffeinate", "-i", *command],
        "WorkingDirectory": str(root),
        "EnvironmentVariables": {name: environ[name] for name in PASSED},
        "RunAtLoad": True,
        "KeepAlive": False,
        "AbandonProcessGroup": True,
        "ProcessType": "Interactive",
        "LimitLoadToSessionType": ["Aqua", "Background"],
        "StandardOutPath": str(log.resolve()),
        "StandardErrorPath": str(log.resolve()),
    }
    assert log.read_bytes() == b""


def test_on_linux_the_plist_runs_the_command_after_an_inhibitor_and_holds_no_launchd_key(tmp_path):
    """The Linux plist is the description `systemd-run` is given: the sleep guard's shell line ahead of the command, which passes the command through as its positional arguments, and none of the keys only launchd reads."""
    log = tmp_path / "kit.log"
    command = ["uv", "run", "python", "-m", "engine.tools.fault_kit"]

    job = job_launch.write_job(
        command, kind="fault-kit", log=log, root=tmp_path, environ=ENVIRON, platform="linux"
    )

    assert plistlib.loads(job.plist.read_bytes()) == {
        "Label": job.label,
        "ProgramArguments": [*job_launch.LINUX_SLEEP_GUARD, *command],
        "WorkingDirectory": str(tmp_path.resolve()),
        "EnvironmentVariables": {name: ENVIRON[name] for name in PASSED},
        "StandardOutPath": str(log.resolve()),
        "StandardErrorPath": str(log.resolve()),
    }
    shell, flag, line, name = job_launch.LINUX_SLEEP_GUARD
    assert (shell, flag, name) == ("/bin/sh", "-c", "job_launch")
    assert "systemd-inhibit --what=idle:sleep --mode=block" in line and "tail --pid=$$" in line
    assert line.endswith('& exec "$@"')


def test_the_guard_line_execs_the_command_in_the_shells_pid_with_its_arguments_intact(tmp_path):
    """With `systemd-inhibit` and `tail` replaced by stubs on PATH, the guard's shell runs the command as itself, so the pid the manager reports is the command's, and hands it its arguments word for word."""
    stubs = tmp_path / "bin"
    stubs.mkdir()
    for stub in ("systemd-inhibit", "tail"):
        (stubs / stub).write_text("#!/bin/sh\nexit 0\n")
        (stubs / stub).chmod(0o755)
    script = "import os, sys; print(os.getpid(), os.getppid(), sys.argv[1:])"
    probe = subprocess.Popen(
        [*job_launch.LINUX_SLEEP_GUARD, sys.executable, "-c", script, "a b", "$HOME", "%n"],
        stdout=subprocess.PIPE,
        text=True,
        env={"PATH": f"{stubs}:/usr/bin:/bin"},
    )
    out, _ = probe.communicate(timeout=30)
    pid, parent, args = out.split(" ", 2)
    assert (int(pid), int(parent)) == (probe.pid, os.getpid())
    assert args.strip() == str(["a b", "$HOME", "%n"])


def test_a_units_state_reads_from_systemctl_show():
    """`MainPID` is the running job's pid, and once the main process has exited `ExecMainCode` 1 gives its exit status and 2 or 3 the signal that ended it, as 128 plus its number; an unloaded unit reads as None."""
    running = (
        "LoadState=loaded\nMainPID=4242\nExecMainExitTimestampMonotonic=0\nExecMainCode=0\nExecMainStatus=0\n"
    )
    starting = (
        "LoadState=loaded\nMainPID=0\nExecMainExitTimestampMonotonic=0\nExecMainCode=0\nExecMainStatus=0\n"
    )
    exited = (
        "LoadState=loaded\nMainPID=0\nExecMainExitTimestampMonotonic=99\nExecMainCode=1\nExecMainStatus=7\n"
    )
    signaled = (
        "LoadState=loaded\nMainPID=0\nExecMainExitTimestampMonotonic=99\nExecMainCode=2\nExecMainStatus=15\n"
    )
    assert job_launch.parse_unit(running) == job_launch.Service(4242, None)
    assert job_launch.parse_unit(starting) == job_launch.Service(None, None)
    assert job_launch.parse_unit(exited) == job_launch.Service(None, 7)
    assert job_launch.parse_unit(signaled) == job_launch.Service(None, 143)
    assert job_launch.parse_unit("LoadState=not-found\nMainPID=0\n") is None


def test_the_backend_is_launchd_on_macos_and_the_systemd_user_manager_on_linux_and_nothing_elsewhere():
    assert isinstance(job_launch.job_backend("darwin"), job_launch.Launchd)
    assert isinstance(job_launch.job_backend("linux"), job_launch.SystemdUser)
    with pytest.raises(job_launch.JobError, match="needs macOS's launchd or Linux's systemd user manager"):
        job_launch.job_backend("freebsd14")


def test_a_second_launch_in_the_same_second_takes_a_label_of_its_own(tmp_path, monkeypatch):
    class Frozen(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 11, 5, 21, 6, 55, tzinfo=tz)

    monkeypatch.setattr(job_launch, "datetime", Frozen)
    jobs = [
        job_launch.write_job(["true"], kind="fault-kit", log=tmp_path / f"{n}.log", root=tmp_path, environ={})
        for n in range(3)
    ]

    stem = f"local.ams.fault-kit.{job_launch.checkout_digest(tmp_path)}.20261105T210655Z"
    assert [job.label for job in jobs] == [stem, f"{stem}-2", f"{stem}-3"]
    assert sorted(path.name for path in (tmp_path / "var" / "jobs").iterdir()) == sorted(
        f"{job.label}.plist" for job in jobs
    )


def _user_manager() -> bool:
    if not sys.platform.startswith("linux") or shutil.which("systemd-run") is None:
        return False
    found = subprocess.run(
        ["systemctl", "--user", "is-system-running"], capture_output=True, text=True, check=False
    )
    return found.stdout.strip() in ("running", "degraded")


@pytest.mark.skipif(sys.platform != "darwin", reason="launchd is macOS's")
def test_a_trivial_job_runs_under_launchd_and_its_exit_status_comes_back(tmp_path):
    out = io.BytesIO()

    status = job_launch.launch(
        ["/bin/sh", "-c", "echo out; echo err >&2; exit 7"],
        kind="test",
        log=tmp_path / "job.log",
        root=tmp_path,
        environ={"PATH": "/usr/bin:/bin"},
        out=out,
    )

    assert status == 7
    assert sorted(out.getvalue().splitlines()) == [b"err", b"out"]
    assert list((tmp_path / "var" / "jobs").iterdir()) == []
    loaded = subprocess.run(["/bin/launchctl", "list"], capture_output=True, text=True, check=True).stdout
    assert f"local.ams.test.{job_launch.checkout_digest(tmp_path)}." not in loaded


@pytest.mark.skipif(not _user_manager(), reason="needs Linux with a systemd user manager")
def test_a_trivial_job_runs_as_a_systemd_user_service_in_a_cgroup_of_its_own(tmp_path):
    """The job's output and exit status come back, it runs in its own unit's cgroup, the manager's `$` and `%` expansions leave its words alone, a `$$` included, and the unit and plist are gone afterwards."""
    out = io.BytesIO()

    status = job_launch.launch(
        ["/bin/sh", "-c", 'echo out "$1"; echo err >&2; cat /proc/$$/cgroup; exit 7', "sh", "$HOME %n $$"],
        kind="test",
        log=tmp_path / "job.log",
        root=tmp_path,
        environ={"PATH": "/usr/bin:/bin"},
        out=out,
    )

    assert status == 7
    lines = out.getvalue().decode().splitlines()
    assert "out $HOME %n $$" in lines and "err" in lines
    prefix = f"local.ams.test.{job_launch.checkout_digest(tmp_path)}."
    assert any(line.startswith("0::/") and prefix in line and line.endswith(".service") for line in lines)
    assert list((tmp_path / "var" / "jobs").iterdir()) == []
    units = subprocess.run(
        ["systemctl", "--user", "list-units", "--all", "--no-legend", f"{prefix}*"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    assert prefix not in units


@pytest.mark.skipif(not _user_manager(), reason="needs Linux with a systemd user manager")
def test_a_systemd_job_a_signal_ends_reports_128_plus_its_number(tmp_path):
    status = job_launch.launch(
        ["/bin/sh", "-c", "kill -KILL $$"],
        kind="test",
        log=tmp_path / "job.log",
        root=tmp_path,
        environ={"PATH": "/usr/bin:/bin"},
        out=io.BytesIO(),
    )
    assert status == 128 + 9
