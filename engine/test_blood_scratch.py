"""Tests for `engine/tools/blood_scratch.py`: which of the scratch that Blood runs leave in a temporary directory `clear_stale` deletes, and the RAM disks of `make blood-check`, of the engine suite and of direct pytest runs on Darwin, the last through the root conftest's hook, run against stand-ins for `hdiutil` and `diskutil` that keep their volumes in a folder of the test's own."""

from __future__ import annotations

import fcntl
import os
import plistlib
import shutil
import signal
import subprocess
import tempfile
import threading
import types
from collections.abc import Callable, Generator
from pathlib import Path

import pytest

from engine.tools import blood_scratch

NOW = 1_000_000_000.0
OLD = NOW - blood_scratch.STALE_SECONDS - 1
RECENT = NOW - 60
PREFIX = blood_scratch.BLOOD_CHECK.prefix
SAY = blood_scratch.printer("blood-check")


def _blood_check_disk():
    return blood_scratch.ram_disk(blood_scratch.BLOOD_CHECK, SAY)


def _base36(number: int) -> str:
    digits = "0123456789abcdefghijklmnopqrstuvwxyz"
    text = ""
    while number:
        number, digit = divmod(number, 36)
        text = digits[digit] + text
    return text or "0"


@pytest.fixture(scope="module")
def gone() -> int:
    """The PID of a child that has ended and been reaped."""
    child = subprocess.Popen(["true"])
    child.wait()
    return child.pid


def _made(path: Path, at: float, *, filled: bool = True) -> Path:
    path.mkdir(parents=True)
    if filled:
        (path / "scratch").write_bytes(b"x" * 64)
    os.utime(path, (at, at))
    return path


def test_only_the_old_scratch_of_runs_that_ended_goes(tmp_path, gone):
    """A directory goes when its name is Blood's scratch, it is older than a day and its PID runs neither in decimal nor in base 36; a running PID, a recent time, another name or a link keeps it."""
    alive = os.getpid()
    dead = _made(tmp_path / f".k2-cohort.blood-tmp-{gone}-1723952186634", OLD)
    archive = _made(tmp_path / f".blood-std-archive.blood-tmp-{gone}-77", OLD)
    running = _made(tmp_path / f".k2-cohort.blood-tmp-{alive}-1", OLD)
    recent = _made(tmp_path / f".k2-plan.blood-tmp-{gone}-2", RECENT)
    other = _made(tmp_path / f"k2-cohort.blood-tmp-{gone}-3", OLD)
    publish = _made(tmp_path / "blood-publish-1000", OLD)
    linked = tmp_path / f".k2-batch.blood-tmp-{gone}-4"
    linked.symlink_to(publish)
    os.utime(linked, (OLD, OLD), follow_symlinks=False)
    assert blood_scratch.clear_stale(tmp_path, now=NOW) == 2
    assert not dead.exists() and not archive.exists()
    assert all(path.exists() for path in (running, recent, other, publish, linked))


def test_another_user_s_scratch_stays(tmp_path, gone, monkeypatch):
    dead = _made(tmp_path / f".k2-cohort.blood-tmp-{gone}-1", OLD)
    tests = _made(tmp_path / ".bt-1eqb4iethxaup", OLD, filled=False)
    monkeypatch.setattr(blood_scratch.os, "getuid", lambda: os.stat(tmp_path).st_uid + 1)
    assert blood_scratch.clear_stale(tmp_path, now=NOW) == 0
    assert dead.exists() and tests.exists()


def test_a_tests_folder_loses_its_ended_tests_and_goes_once_empty_and_old(tmp_path, gone):
    """Inside `.bt-*` the PIDs are in base 36. An old `.bt-*` that is empty once its ended tests' directories go goes too; one that still holds a running test's directory, or that changed within the day, stays."""
    alive = os.getpid()
    mixed = tmp_path / ".bt-1eqb4iethxaup"
    ended = _made(mixed / f".ams-run-alone.blood-tmp-{_base36(gone)}-3snmg0ql38faf", OLD)
    running = _made(mixed / f".ams-trial-order.blood-tmp-{_base36(alive)}-4rfzc0x77hcw", OLD)
    os.utime(mixed, (OLD, OLD))
    emptied = tmp_path / ".bt-wqxohodqjzpd"
    _made(emptied / f".ams-whole-kill.blood-tmp-{_base36(gone)}-1muea5qdre7hu", OLD)
    os.utime(emptied, (OLD, OLD))
    fresh = _made(tmp_path / ".bt-2xdb10xpxxcuv", RECENT, filled=False)
    assert blood_scratch.clear_stale(tmp_path, now=NOW) == 3
    assert not ended.exists() and running.exists() and mixed.exists()
    assert not emptied.exists() and fresh.exists()


def test_a_tests_folder_that_is_a_link_is_not_read(tmp_path, gone):
    """A `.bt-*` link is not followed, so the stale-named directories where it points stay."""
    elsewhere = tmp_path / "elsewhere"
    outside = _made(elsewhere / f".keep.blood-tmp-{_base36(gone)}-1", OLD)
    cleared = tmp_path / "T"
    cleared.mkdir()
    (cleared / ".bt-abc").symlink_to(elsewhere)
    assert blood_scratch.clear_stale(cleared, now=NOW) == 0
    assert outside.is_dir() and (cleared / ".bt-abc").is_symlink()


def test_a_pid_that_reads_as_a_running_one_in_either_base_is_kept():
    alive = os.getpid()
    assert blood_scratch._pid_runs(str(alive)) and blood_scratch._pid_runs(_base36(alive))
    assert blood_scratch._pid_runs("0") and not blood_scratch._pid_runs("zzzzzzzzzzzzz")


class _Mac:
    """Stand-ins for `hdiutil` and `diskutil` that attach `/dev/disk<n>` from 20 up, printing it after `attach_says`, make a volume a folder under `volumes`, fail an eject while `busy` holds the device, run `on_attach` as each attach ends, `on_format` before each format and `on_formatted` after it, and `on_eject` before each eject, report each volume of `foreign` as on the disk it names, which is no disk image, and answer `diskutil info` for a link by the volume it points to. `holding` records, for each command, whether the gate's handler held SIGTERM and SIGINT as it ran, and `sizes` the size of each disk attached."""

    def __init__(self, volumes: Path) -> None:
        self.volumes = volumes
        self.calls: list[tuple[str, ...]] = []
        self.holding: list[tuple[tuple[str, ...], bool]] = []
        self.attached: dict[str, str | None] = {}
        self.disks = 20
        self.busy: set[str] = set()
        self.attach_fails = False
        self.format_fails = False
        self.attach_says = ""
        self.on_attach: Callable[[], None] = lambda: None
        self.on_format: Callable[[], None] = lambda: None
        self.on_formatted: Callable[[], None] = lambda: None
        self.on_eject: Callable[[], None] = lambda: None
        self.foreign: dict[str, str] = {}
        self.sizes: list[int] = []

    def __call__(self, *argv: str) -> subprocess.CompletedProcess[str]:
        self.calls.append(argv)
        self.holding.append((argv[:2], _holding()))
        out, status = "", 0
        match argv:
            case ("hdiutil", "attach", "-nomount", size):
                self.sizes.append(int(size.removeprefix("ram://")) * 512)
                device = self._disk()
                self.attached[device] = None
                out = f"{self.attach_says}{device}          \t\n"
                self.on_attach()
                if self.attach_fails:
                    return subprocess.CompletedProcess(argv, 1, out, "hdiutil: attach failed - no memory")
            case ("diskutil", "erasevolume", "APFS", name, device):
                self.on_format()
                if self.format_fails:
                    status = 1
                else:
                    (self.volumes / name).mkdir()
                    self.attached[device] = name
                self.on_formatted()
            case ("diskutil", "eject", device):
                self.on_eject()
                if device in self.busy or device not in self.attached:
                    status = 1
                else:
                    name = self.attached.pop(device)
                    if name is not None:
                        shutil.rmtree(self.volumes / name)
            case ("diskutil", "unmountDisk", "force", device):
                self.busy.discard(device)
            case ("hdiutil", "info", "-plist"):
                out = plistlib.dumps(
                    {"images": [{"system-entities": [{"dev-entry": device}]} for device in self.attached]}
                ).decode()
            case ("diskutil", "info", "-plist", mount):
                held = [
                    device
                    for device, name in self.attached.items()
                    if name and (self.volumes / name).resolve() == Path(mount).resolve()
                ]
                if Path(mount).name in self.foreign:
                    held = [f"/dev/{self.foreign[Path(mount).name]}"]
                if not held:
                    return subprocess.CompletedProcess(argv, 1, "", "Could not find disk")
                device = held[0]
                whole = device.removeprefix("/dev/")
                out = plistlib.dumps(
                    {
                        "DeviceIdentifier": f"disk{int(whole[4:]) + 1}s1",
                        "ParentWholeDisk": f"disk{int(whole[4:]) + 1}",
                        "APFSPhysicalStores": [{"APFSPhysicalStore": whole}],
                    }
                ).decode()
            case _:
                pytest.fail(f"an unexpected command: {argv}")
        return subprocess.CompletedProcess(argv, status, out, "")

    def _disk(self) -> str:
        self.disks += 1
        return f"/dev/disk{self.disks - 1}"

    def leave(self, name: str) -> str:
        """A disk named `name` that an earlier gate attached and never ejected."""
        device = self._disk()
        (self.volumes / name).mkdir()
        self.attached[device] = name
        return device


_RAISES = {signal.SIGTERM: blood_scratch.Terminated, signal.SIGINT: KeyboardInterrupt}


class _Stopped(Exception):
    """What the SIGTERM handler that a test puts in place before the gate's raises."""


def _stopped(signum: int, frame: object) -> None:
    raise _Stopped


@pytest.fixture
def mac(tmp_path, monkeypatch) -> Generator[_Mac, None, None]:
    """The stand-ins, with SIGINT at Python's handler and SIGTERM at one raising `_Stopped`, so that a SIGTERM outside the gate's context does not end the test's process. Each test ends with those handlers back."""
    volumes = tmp_path / "Volumes"
    volumes.mkdir()
    stand_in = _Mac(volumes)
    monkeypatch.setattr(blood_scratch, "DARWIN", True)
    monkeypatch.setattr(blood_scratch, "VOLUMES", volumes)
    monkeypatch.setattr(blood_scratch, "ATTACH_LOCK", tmp_path / "Caches" / "attach.lock")
    monkeypatch.setattr(blood_scratch, "_command", stand_in)
    earlier = {signum: signal.getsignal(signum) for signum in blood_scratch.SIGNALS}
    signal.signal(signal.SIGINT, signal.default_int_handler)
    signal.signal(signal.SIGTERM, _stopped)
    try:
        yield stand_in
        assert signal.getsignal(signal.SIGTERM) in (_stopped, signal.SIG_IGN)
    finally:
        for signum, handler in earlier.items():
            signal.signal(signum, signal.SIG_DFL if handler is None else handler)


def _holding() -> bool:
    """Whether SIGTERM and SIGINT go to the gate's handler, and it holds them."""
    handlers = {signal.getsignal(signum) for signum in blood_scratch.SIGNALS}
    return len(handlers) == 1 and getattr(handlers.pop(), "held", None) is not None


def test_the_gate_s_scratch_is_on_its_ram_disk_until_the_disk_is_ejected(mac, monkeypatch, tmp_path):
    """The disk attaches, formats and ejects with SIGTERM and SIGINT held, and the steps run with the gate's handler in place, holding neither; afterwards `TMPDIR`, `tempfile` and the handlers are as they were."""
    (tmp_path / "T").mkdir()
    monkeypatch.setenv("TMPDIR", f"{tmp_path / 'T'}/")
    monkeypatch.setattr(tempfile, "tempdir", None)
    name = f"{PREFIX}{os.getpid()}"
    with _blood_check_disk() as disk:
        assert disk == blood_scratch.RamDisk("/dev/disk20", mac.volumes / name)
        assert os.environ["TMPDIR"] == f"{mac.volumes / name}/"
        assert tempfile.gettempdir() == str(mac.volumes / name)
        assert isinstance(signal.getsignal(signal.SIGTERM), blood_scratch._Stops) and not _holding()
    assert os.environ["TMPDIR"] == f"{tmp_path / 'T'}/" and tempfile.gettempdir() == str(tmp_path / "T")
    assert signal.getsignal(signal.SIGTERM) is _stopped
    assert signal.getsignal(signal.SIGINT) is signal.default_int_handler
    assert mac.attached == {} and not (mac.volumes / name).exists()
    assert mac.sizes == [1 << 30]
    assert mac.holding == [
        (("hdiutil", "attach"), True),
        (("diskutil", "erasevolume"), True),
        (("diskutil", "eject"), True),
    ]


@pytest.mark.parametrize("signum", blood_scratch.SIGNALS, ids=["sigterm", "sigint"])
def test_a_signal_or_a_failure_in_the_gate_still_ejects_the_disk(mac, signum):
    with pytest.raises(_RAISES[signum]):
        with _blood_check_disk():
            os.kill(os.getpid(), signum)
            pytest.fail("the signal did not end the body")
    with pytest.raises(RuntimeError, match="a step failed"):
        with _blood_check_disk():
            raise RuntimeError("a step failed")
    assert mac.attached == {}


@pytest.mark.parametrize("signum", blood_scratch.SIGNALS, ids=["sigterm", "sigint"])
@pytest.mark.parametrize("body", ["ends", "is_signaled"])
def test_a_signal_during_the_eject_waits_for_it_and_then_ends_the_gate(mac, body, signum):
    """A SIGTERM or SIGINT sent while the disk is being ejected, whether the body ended or a first signal ended it, stops neither the eject nor the forced unmount after a failed one; it raises its exception once the disk is gone and the earlier handlers are back."""

    def signaled() -> None:
        if mac.attached:
            mac.busy.update(mac.attached)
        os.kill(os.getpid(), signum)
        mac.on_eject = lambda: None

    mac.on_eject = signaled
    with pytest.raises(_RAISES[signum]):
        with _blood_check_disk():
            if body == "is_signaled":
                os.kill(os.getpid(), signum)
    assert mac.attached == {}
    assert [call[:2] for call in mac.calls[-3:]] == [
        ("diskutil", "eject"),
        ("diskutil", "unmountDisk"),
        ("diskutil", "eject"),
    ]


@pytest.mark.parametrize("signum", blood_scratch.SIGNALS, ids=["sigterm", "sigint"])
@pytest.mark.parametrize("when", ["on_attach", "on_format", "on_formatted"])
def test_a_signal_while_the_disk_attaches_is_held_until_it_is_formatted_and_then_ejects_it(mac, when, signum):
    """A SIGTERM or SIGINT that arrives as `hdiutil attach` ends, while the disk formats or just after, stops neither command; it raises before the body runs, and the disk is ejected."""
    setattr(mac, when, lambda: os.kill(os.getpid(), signum))
    ran: list[bool] = []
    with pytest.raises(_RAISES[signum]):
        with _blood_check_disk():
            ran.append(True)
    assert not ran and mac.attached == {}
    assert [call[:2] for call in mac.calls] == [
        ("hdiutil", "attach"),
        ("diskutil", "erasevolume"),
        ("diskutil", "eject"),
    ]


def test_a_signal_while_a_disk_fails_to_attach_raises_before_the_body(mac):
    mac.attach_fails = True
    mac.on_attach = lambda: os.kill(os.getpid(), signal.SIGTERM)
    ran: list[bool] = []
    with pytest.raises(blood_scratch.Terminated):
        with _blood_check_disk():
            ran.append(True)
    assert not ran and mac.attached == {}


def test_a_signal_the_gate_started_with_ignored_stays_ignored(mac):
    """A shell without job control starts a background job with SIGINT ignored, and a Ctrl-C meant for the foreground job does not stop the gate; a SIGTERM ignored at the start stays ignored too."""
    for signum in blood_scratch.SIGNALS:
        signal.signal(signum, signal.SIG_IGN)
    with _blood_check_disk() as disk:
        assert disk is not None
        assert all(signal.getsignal(signum) is signal.SIG_IGN for signum in blood_scratch.SIGNALS)
        for signum in blood_scratch.SIGNALS:
            os.kill(os.getpid(), signum)
    assert all(signal.getsignal(signum) is signal.SIG_IGN for signum in blood_scratch.SIGNALS)
    assert mac.attached == {}


def test_the_attach_lock_is_held_while_killed_gates_disks_go_and_this_one_attaches(mac, gone):
    """Two gates that start together would otherwise race: one could eject a killed gate's disk by its device after the other was given that device for its own."""
    mac.leave(f"{PREFIX}{gone}")
    held: list[bool] = []

    def locked() -> None:
        blood_scratch.ATTACH_LOCK.parent.mkdir(parents=True, exist_ok=True)
        with blood_scratch.ATTACH_LOCK.open("a") as handle:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                held.append(True)
            else:
                held.append(False)

    mac.on_eject = locked
    mac.on_formatted = locked
    with _blood_check_disk() as disk:
        assert disk is not None
        assert held == [True, True]
    assert held == [True, True, False] and mac.attached == {}


@pytest.mark.skipif(os.geteuid() == 0, reason="root writes to a read-only folder")
def test_a_volume_the_gate_cannot_write_to_is_ejected_and_the_scratch_stays(mac, capsys):
    mac.on_formatted = lambda: [volume.chmod(0o555) for volume in mac.volumes.iterdir()]
    with _blood_check_disk() as disk:
        assert disk is None
    assert mac.attached == {}
    assert "the gate cannot write to" in capsys.readouterr().out


def test_the_disk_is_found_in_what_hdiutil_prints_and_one_that_attaches_with_an_error_is_ejected(mac):
    mac.attach_says = "hdiutil: a warning\n"
    with _blood_check_disk() as disk:
        assert disk is not None and disk.device == "/dev/disk20"
    mac.attach_fails = True
    with _blood_check_disk() as disk:
        assert disk is None
    assert mac.attached == {} and ("diskutil", "eject", "/dev/disk21") in mac.calls


def test_the_disk_commands_run_out_of_the_terminal_s_process_group():
    """A Ctrl-C at the terminal goes to the foreground process group, so `diskutil` and `hdiutil` run in one of their own."""
    group = blood_scratch._command("sh", "-c", "ps -o pgid= -p $$").stdout.strip()
    assert group and int(group) != os.getpgrp()


def test_a_volume_of_the_gate_s_name_already_there_stops_the_disk_before_it_attaches(mac, capsys):
    (mac.volumes / f"{PREFIX}{os.getpid()}").mkdir()
    with _blood_check_disk() as disk:
        assert disk is None
    assert not any(call[:2] == ("hdiutil", "attach") for call in mac.calls)
    assert "is already there" in capsys.readouterr().out


def test_a_disk_a_child_still_holds_is_unmounted_by_force(mac, capsys):
    with _blood_check_disk() as disk:
        assert disk is not None
        mac.busy.add(disk.device)
    assert mac.attached == {}
    assert ("diskutil", "unmountDisk", "force", "/dev/disk20") in mac.calls
    assert "did not eject" not in capsys.readouterr().out


def test_the_disks_of_killed_gates_go_first_and_a_running_gate_s_stays(mac, gone, monkeypatch):
    """The disks named for a PID that no longer runs, or for this process's, which has attached none yet, are ejected before the gate attaches its own; a running gate's stays, and so does a volume of the name that is on no disk, or on a disk that is no disk image, and a link of the name to another disk's volume."""
    killed = mac.leave(f"{PREFIX}{gone}")
    reused = mac.leave(f"{PREFIX}{os.getpid()}")
    running = mac.leave(f"{PREFIX}{os.getppid()}")
    (mac.volumes / f"{PREFIX}99999999").mkdir()
    (mac.volumes / f"{PREFIX}99999998").mkdir()
    mac.foreign[f"{PREFIX}99999998"] = "disk3"
    mac.leave("Backups")
    (mac.volumes / f"{PREFIX}99999997").symlink_to(mac.volumes / "Backups")
    with _blood_check_disk() as disk:
        assert disk is not None and disk.mount.name == f"{PREFIX}{os.getpid()}"
        assert killed not in mac.attached and reused not in mac.attached and running in mac.attached
    assert set(mac.attached.values()) == {"Backups", f"{PREFIX}{os.getppid()}"}
    assert (mac.volumes / f"{PREFIX}99999999").is_dir()
    assert not any(call == ("diskutil", "eject", "/dev/disk3") for call in mac.calls)


def test_a_command_that_cannot_start_or_answers_a_broken_plist_fails_quietly(monkeypatch, tmp_path):
    assert blood_scratch._command(str(tmp_path / "no-such-command")).returncode == 127
    truncated = plistlib.dumps({"images": []}).decode()[:40]
    monkeypatch.setattr(
        blood_scratch, "_command", lambda *argv: subprocess.CompletedProcess(argv, 0, truncated, "")
    )
    assert blood_scratch._image_devices() == set()


@pytest.mark.parametrize("fails", ["attach", "format"])
def test_a_disk_that_does_not_attach_leaves_the_scratch_where_it_was(mac, monkeypatch, capsys, fails):
    monkeypatch.setenv("TMPDIR", "/var/folders/xy/T/")
    setattr(mac, f"{fails}_fails", True)
    with _blood_check_disk() as disk:
        assert disk is None and os.environ["TMPDIR"] == "/var/folders/xy/T/" and not _holding()
    assert mac.attached == {}
    assert "no RAM disk" in capsys.readouterr().out


def test_off_darwin_there_is_no_disk(monkeypatch):
    monkeypatch.setattr(blood_scratch, "DARWIN", False)
    monkeypatch.setattr(blood_scratch, "_command", lambda *argv: pytest.fail(f"ran {argv}"))
    with _blood_check_disk() as disk:
        assert disk is None


def test_a_failed_pytest_step_s_folders_are_copied_off_the_disk(tmp_path):
    mount = tmp_path / "volume"
    session = mount / "pytest-of-me" / "pytest-0"
    (session / "test_a_run0").mkdir(parents=True)
    (session / "test_a_run0" / "out.json").write_text("{}")
    (mount / "pytest-of-me" / "pytest-current").symlink_to(session)
    kept = tmp_path / "tmp" / "blood-check-pytest"
    (kept / "stale").mkdir(parents=True)
    disk = blood_scratch.RamDisk("/dev/disk20", mount)
    assert blood_scratch.keep_pytest(disk, kept, SAY) == kept
    assert sorted(path.name for path in kept.iterdir()) == ["pytest-of-me"]
    assert (kept / "pytest-of-me" / "pytest-0" / "test_a_run0" / "out.json").read_text() == "{}"
    assert (kept / "pytest-of-me" / "pytest-current").is_symlink()
    assert sorted(path.name for path in kept.parent.iterdir()) == ["blood-check-pytest"]


def test_a_copy_that_fails_leaves_the_kept_folders_as_they_were(tmp_path, monkeypatch, capsys):
    mount = tmp_path / "volume"
    (mount / "pytest-of-me" / "pytest-1").mkdir(parents=True)
    kept = tmp_path / "tmp" / "blood-check-pytest"
    (kept / "pytest-of-me" / "pytest-0").mkdir(parents=True)

    def fails(*args, **kwargs):
        raise OSError("No space left on device")

    monkeypatch.setattr(blood_scratch.shutil, "copytree", fails)
    assert blood_scratch.keep_pytest(blood_scratch.RamDisk("/dev/disk20", mount), kept, SAY) is None
    assert (kept / "pytest-of-me" / "pytest-0").is_dir()
    assert sorted(path.name for path in kept.parent.iterdir()) == ["blood-check-pytest"]
    assert "were not kept: No space left on device" in capsys.readouterr().out
    assert (
        blood_scratch.keep_pytest(blood_scratch.RamDisk("/dev/disk21", tmp_path / "empty"), kept, SAY) is None
    )


def test_a_copy_that_a_signal_stops_is_deleted_and_the_signal_goes_on(tmp_path, monkeypatch):
    mount = tmp_path / "volume"
    (mount / "pytest-of-me" / "pytest-1").mkdir(parents=True)
    kept = tmp_path / "tmp" / "blood-check-pytest"
    (kept / "pytest-of-me" / "pytest-0").mkdir(parents=True)

    def stopped(*args, **kwargs):
        raise blood_scratch.Terminated

    monkeypatch.setattr(blood_scratch.shutil, "copytree", stopped)
    with pytest.raises(blood_scratch.Terminated):
        blood_scratch.keep_pytest(blood_scratch.RamDisk("/dev/disk20", mount), kept, SAY)
    assert sorted(path.name for path in kept.parent.iterdir()) == ["blood-check-pytest"]
    assert (kept / "pytest-of-me" / "pytest-0").is_dir()


@pytest.mark.skipif(os.geteuid() == 0, reason="root deletes from a read-only folder")
def test_a_stale_folder_that_does_not_go_is_not_counted(tmp_path, gone):
    dead = _made(tmp_path / f".k2-cohort.blood-tmp-{gone}-1", OLD)
    locked = dead / "locked"
    locked.mkdir()
    (locked / "scratch").write_bytes(b"x")
    locked.chmod(0o555)
    os.utime(dead, (OLD, OLD))
    try:
        assert blood_scratch.clear_stale(tmp_path, now=NOW) == 0
        assert (locked / "scratch").exists()
    finally:
        locked.chmod(0o755)


def test_an_entry_that_does_not_copy_is_left_out_of_the_kept_folders(tmp_path, capsys):
    """A named pipe, which `shutil.copytree` does not copy, costs only itself: the rest is kept, and the gate says what was left out."""
    mount = tmp_path / "volume"
    session = mount / "pytest-of-me" / "pytest-1"
    session.mkdir(parents=True)
    (session / "out.json").write_text("{}")
    os.mkfifo(session / "pipe")
    kept = tmp_path / "tmp" / "blood-check-pytest"
    assert blood_scratch.keep_pytest(blood_scratch.RamDisk("/dev/disk20", mount), kept, SAY) == kept
    assert (kept / "pytest-of-me" / "pytest-1" / "out.json").read_text() == "{}"
    assert not (kept / "pytest-of-me" / "pytest-1" / "pipe").exists()
    assert (
        f"1 entries of pytest's directories did not copy, among them {session / 'pipe'}"
        in capsys.readouterr().out
    )


def test_a_read_only_folder_in_the_kept_copy_does_not_stop_the_next_copy(tmp_path):
    mount = tmp_path / "volume"
    (mount / "pytest-of-me" / "pytest-2").mkdir(parents=True)
    kept = tmp_path / "tmp" / "blood-check-pytest"
    locked = kept / "pytest-of-me" / "pytest-1" / "test_a0"
    locked.mkdir(parents=True)
    (locked / "out.json").write_text("{}")
    locked.chmod(0o555)
    assert blood_scratch.keep_pytest(blood_scratch.RamDisk("/dev/disk20", mount), kept, SAY) == kept
    assert sorted(path.name for path in (kept / "pytest-of-me").iterdir()) == ["pytest-2"]
    assert sorted(path.name for path in kept.parent.iterdir()) == ["blood-check-pytest"]


def test_the_engine_suite_s_disk_is_4_gib_and_named_for_its_kind(mac):
    with blood_scratch.ram_disk(blood_scratch.ENGINE_SUITE, SAY) as disk:
        assert disk is not None
        assert disk.mount == mac.volumes / f"{blood_scratch.ENGINE_SUITE.prefix}{os.getpid()}"
    assert mac.sizes == [4 << 30] and mac.attached == {}


def test_the_disks_of_killed_gates_of_either_kind_go_and_running_gates_of_either_kind_stay(mac, gone):
    """A gate ejects the disks that killed gates of both kinds left, and never a running gate's, of its own kind or the other."""
    engine = blood_scratch.ENGINE_SUITE.prefix
    killed = {mac.leave(f"{PREFIX}{gone}"), mac.leave(f"{engine}{gone}")}
    running = {mac.leave(f"{PREFIX}{os.getppid()}"), mac.leave(f"{engine}{os.getppid()}")}
    for kind in blood_scratch.KINDS:
        with blood_scratch.ram_disk(kind, SAY) as disk:
            assert disk is not None and not killed & set(mac.attached) and running < set(mac.attached)
    assert set(mac.attached) == running


def test_a_disk_for_a_child_leaves_the_process_s_state_alone_and_ejects_from_any_thread(
    mac, monkeypatch, tmp_path
):
    """`child_ram_disk` changes neither `TMPDIR`, `tempfile` nor a signal handler, so a worker thread can attach it beside other gates, and it ejects the disk when the body ends, an exception included."""
    monkeypatch.setenv("TMPDIR", f"{tmp_path}/")
    monkeypatch.setattr(tempfile, "tempdir", None)
    handlers = {signum: signal.getsignal(signum) for signum in blood_scratch.SIGNALS}
    seen: list[object] = []

    def gate() -> None:
        with blood_scratch.child_ram_disk(blood_scratch.ENGINE_SUITE, SAY) as disk:
            seen.append(disk)
            seen.append((os.environ["TMPDIR"], tempfile.gettempdir(), dict(mac.attached)))
            seen.append({signum: signal.getsignal(signum) for signum in blood_scratch.SIGNALS})
        with pytest.raises(RuntimeError, match="the suite failed"):
            with blood_scratch.child_ram_disk(blood_scratch.ENGINE_SUITE, SAY):
                raise RuntimeError("the suite failed")

    thread = threading.Thread(target=gate)
    thread.start()
    thread.join()
    name = f"{blood_scratch.ENGINE_SUITE.prefix}{os.getpid()}"
    assert seen[0] == blood_scratch.RamDisk("/dev/disk20", mac.volumes / name)
    assert seen[1] == (f"{tmp_path}/", str(tmp_path), {"/dev/disk20": name})
    assert seen[2] == handlers and mac.attached == {} and mac.sizes == [4 << 30] * 2


def test_a_disk_for_a_child_that_does_not_attach_or_off_darwin_is_none(mac, monkeypatch, capsys):
    mac.attach_fails = True
    with blood_scratch.child_ram_disk(
        blood_scratch.ENGINE_SUITE, blood_scratch.printer("make test-engine")
    ) as disk:
        assert disk is None
    assert "make test-engine: no RAM disk (hdiutil attach ended with status 1" in capsys.readouterr().out
    monkeypatch.setattr(blood_scratch, "DARWIN", False)
    calls = len(mac.calls)
    with blood_scratch.child_ram_disk(blood_scratch.ENGINE_SUITE, SAY) as disk:
        assert disk is None
    assert len(mac.calls) == calls


def _usage(free: int):
    return lambda path: types.SimpleNamespace(total=4 << 30, used=(4 << 30) - free, free=free)


@pytest.mark.parametrize(
    ("free", "output", "named"),
    [
        (1 << 30, "FAILED engine/test_a.py::test_b - AssertionError", False),
        (1 << 30, "E   OSError: [Errno 28] No space left on device: '/Volumes/x/a'", True),
        (blood_scratch.ROOM_LEFT - 1, "FAILED engine/test_a.py::test_b", True),
    ],
    ids=["room", "enospc", "nearly-full"],
)
def test_a_failed_run_names_a_full_disk_as_its_cause(tmp_path, monkeypatch, free, output, named):
    monkeypatch.setattr(blood_scratch.shutil, "disk_usage", _usage(free))
    said = blood_scratch.out_of_room(blood_scratch.RamDisk("/dev/disk20", tmp_path), output)
    assert (said is not None) == named
    if said is not None:
        assert said.startswith(f"the RAM disk {tmp_path} ran out of room ({free >> 20} MiB of 4096 MiB free")


def test_a_disk_that_cannot_be_measured_is_named_too(tmp_path):
    said = blood_scratch.out_of_room(blood_scratch.RamDisk("/dev/disk20", tmp_path / "gone"), "")
    assert said is not None and "could not be measured" in said


def test_a_failed_run_says_the_disk_was_full_and_where_its_folders_are(tmp_path, monkeypatch, capsys):
    mount = tmp_path / "volume"
    (mount / "pytest-of-me" / "pytest-0" / "test_a0").mkdir(parents=True)
    kept = tmp_path / "tmp" / "test-engine-pytest"
    monkeypatch.setattr(blood_scratch.shutil, "disk_usage", _usage(0))
    blood_scratch.keep_failed_run(
        blood_scratch.RamDisk("/dev/disk20", mount), kept, "", blood_scratch.printer("make test-engine")
    )
    out = capsys.readouterr().out.splitlines()
    assert out[0].startswith(f"make test-engine: the RAM disk {mount} ran out of room (0 MiB")
    assert out[1:] == [f"make test-engine: pytest's directories are kept in {kept}"]
    assert (kept / "pytest-of-me" / "pytest-0" / "test_a0").is_dir()


# --- a direct pytest run ---------------------------------------------------------------------


@pytest.fixture
def root_hook(pytestconfig) -> types.ModuleType:
    """The root conftest as pytest loaded it (the `root_hook` fixture in engine/test_cores.py says why it is not imported)."""
    plugin = pytestconfig.pluginmanager.get_plugin(str(blood_scratch.REPO_ROOT / "conftest.py"))
    assert isinstance(plugin, types.ModuleType)
    return plugin


def _config(*targets: str, failed: int = 0, worker: bool = False, **options: object) -> types.SimpleNamespace:
    """A session's config, with workers unless `options` says otherwise, whose session ends with `failed` failures."""
    stated = {"numprocesses": "auto", "collectonly": False, "basetemp": None, **options}
    config = types.SimpleNamespace(
        args=list(targets or ("engine/",)),
        invocation_params=types.SimpleNamespace(dir=blood_scratch.REPO_ROOT),
        getoption=lambda name, default=None: stated.get(name, default),
        pluginmanager=types.SimpleNamespace(
            get_plugin=lambda name: types.SimpleNamespace(testsfailed=failed) if name == "session" else None
        ),
    )
    if worker:
        config.workerinput = {}
    return config


def _begin(root_hook: types.ModuleType, config: object) -> Generator[None, object, object]:
    """Start a session that `pytest_cmdline_main` wraps, in the environment of a direct run: no test is running, which pytest's variable would say from before a test's body to after it, and nothing says where the scratch goes."""
    with pytest.MonkeyPatch.context() as patch:
        patch.delenv("PYTEST_CURRENT_TEST", raising=False)
        patch.delenv("PYTEST_DEBUG_TEMPROOT", raising=False)
        session = root_hook.pytest_cmdline_main(config)
        next(session)
    return session


def _end(session: Generator[None, object, object], result: object) -> object:
    """End a session that `pytest_cmdline_main` wraps with `result`, and return what the hook returns."""
    with pytest.raises(StopIteration) as done:
        session.send(result)
    return done.value.value


@pytest.fixture
def direct(mac, monkeypatch, tmp_path) -> _Mac:
    """The stand-ins, with `TMPDIR` a folder on the home folder's volume and the kept folders in the test's own."""
    (tmp_path / "T").mkdir()
    monkeypatch.setenv("TMPDIR", f"{tmp_path / 'T'}/")
    monkeypatch.setattr(tempfile, "tempdir", None)
    monkeypatch.setattr(blood_scratch.Path, "home", lambda: tmp_path)
    monkeypatch.setattr(blood_scratch, "KEPT_DIRECT", tmp_path / "kept")
    return mac


def test_a_direct_run_with_workers_has_a_disk_around_its_whole_session(direct, root_hook, tmp_path):
    mount = direct.volumes / f"{blood_scratch.DIRECT_PYTEST.prefix}{os.getpid()}"
    session = _begin(root_hook, _config())
    assert os.environ["TMPDIR"] == f"{mount}/" and mount.is_dir() and direct.sizes == [4 << 30]
    (mount / "pytest-of-someone").mkdir()
    assert _end(session, pytest.ExitCode.OK) is pytest.ExitCode.OK
    assert os.environ["TMPDIR"] == f"{tmp_path / 'T'}/" and direct.attached == {}
    assert not blood_scratch.KEPT_DIRECT.exists()


@pytest.mark.parametrize("result", [pytest.ExitCode.TESTS_FAILED, pytest.ExitCode.INTERRUPTED])
def test_a_direct_run_with_a_failure_keeps_its_folders(direct, root_hook, capsys, result):
    """A session that `-x` stops ends as interrupted under xdist, so the failures decide, not the status."""
    session = _begin(root_hook, _config(failed=1))
    left = Path(os.environ["TMPDIR"]) / "pytest-of-someone" / "pytest-0" / "left.txt"
    left.parent.mkdir(parents=True)
    left.write_text("kept")
    assert _end(session, result) is result
    kept = blood_scratch.KEPT_DIRECT / str(os.getpid())
    assert (kept / "pytest-of-someone" / "pytest-0" / "left.txt").read_text() == "kept"
    assert f"pytest: pytest's directories are kept in {kept}" in capsys.readouterr().out
    assert direct.attached == {}


@pytest.mark.parametrize(
    "failed, result", [(0, pytest.ExitCode.INTERRUPTED), (1, pytest.ExitCode.INTERNAL_ERROR)]
)
def test_a_direct_run_stopped_with_no_failure_or_by_a_sigterm_keeps_nothing(
    direct, root_hook, failed, result
):
    session = _begin(root_hook, _config(failed=failed))
    (Path(os.environ["TMPDIR"]) / "pytest-of-someone").mkdir()
    _end(session, result)
    assert direct.attached == {} and not blood_scratch.KEPT_DIRECT.exists()


def test_a_direct_run_that_ends_in_a_usage_error_ejects_its_disk(direct, root_hook):
    session = _begin(root_hook, _config())
    with pytest.raises(pytest.UsageError):
        session.throw(pytest.UsageError("no such file"))
    assert direct.attached == {}


def test_a_direct_run_whose_scratch_is_off_the_home_volume_attaches_nothing(direct, root_hook, monkeypatch):
    """A gate's run and a side tree's have `TMPDIR` on a RAM disk already."""
    monkeypatch.setattr(blood_scratch.Path, "home", lambda: Path("/dev"))
    session = _begin(root_hook, _config())
    assert _end(session, pytest.ExitCode.OK) is pytest.ExitCode.OK
    assert direct.calls == []


@pytest.mark.parametrize(
    "config",
    [
        _config(numprocesses=None),
        _config(numprocesses=0),
        _config(collectonly=True),
        _config(basetemp="elsewhere"),
        _config("test", "site"),
        _config(worker=True),
    ],
    ids=["serial", "n-0", "collect-only", "basetemp", "font-suite", "worker"],
)
def test_other_sessions_have_no_disk(root_hook, config):
    assert not root_hook._wants_ram_disk(config, {})


@pytest.mark.parametrize("target", ["engine", "engine/test_cores.py::test_x", ".", "engine/build-blood"])
def test_a_target_in_engine_or_around_it_has_a_disk(root_hook, target):
    assert root_hook._wants_ram_disk(_config("test", target), {})


@pytest.mark.parametrize("name", ["PYTEST_CURRENT_TEST", "PYTEST_DEBUG_TEMPROOT"])
def test_a_session_a_test_starts_or_one_told_where_its_scratch_goes_has_no_disk(root_hook, name):
    assert not root_hook._wants_ram_disk(_config(), {name: "set"})


def test_only_the_newest_kept_direct_runs_stay(monkeypatch, tmp_path):
    """Each failed run keeps its own folder, so two that fail at once do not replace each other's."""
    monkeypatch.setattr(blood_scratch, "KEPT_DIRECT", tmp_path / "kept")
    for age, name in enumerate(["1", "2", "3", "4"], start=1):
        (tmp_path / "kept" / name / "held").mkdir(parents=True)
        os.utime(tmp_path / "kept" / name, (OLD - age, OLD - age))
    (tmp_path / "volume" / "pytest-of-someone").mkdir(parents=True)
    blood_scratch.keep_direct_run(blood_scratch.RamDisk("/dev/disk20", tmp_path / "volume"), SAY)
    assert {path.name for path in (tmp_path / "kept").iterdir()} == {str(os.getpid()), "1", "2"}
