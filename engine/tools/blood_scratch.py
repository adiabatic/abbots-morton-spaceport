"""The RAM disks that keep the test scratch of two gates and of direct pytest runs off a Mac's SSD (`ram_disk`, `child_ram_disk`), and the clearing of the scratch that killed Blood runs leave in a temporary directory (`clear_stale`).

Blood writes its scratch under `$TMPDIR`: `blood test` gives each test a directory and links each cohort of tests there, and a compile stages archives there. pytest puts every `tmp_path` there too and keeps each at least until its session ends. On macOS `$TMPDIR` is on the internal SSD, and a scratch file's bytes reach the device even when the file is deleted soon after, so on Darwin two gates run with `TMPDIR` on a RAM disk of their own, each of a `Kind`: `make blood-check` runs every step there, its pytest step included (`BLOOD_CHECK`), and `make test-engine` and the cycle's gate:engine-contracts run the engine suite there (`ENGINE_SUITE`). A disk is `hdiutil attach -nomount ram://` of its kind's size, formatted by `diskutil erasevolume APFS` as the volume of its kind's prefix followed by the PID of the process that attached it, and ejected by `diskutil eject` when the gate ends. Gates of either kind attach their disks one at a time, each holding `ATTACH_LOCK` while it ejects the disks of killed gates and attaches its own, so that no gate ejects another's disk under a device number that macOS gave out again. A disk that attaches but does not format, or whose volume the gate cannot write to, is ejected at once. When the disk does not attach, the gate says why; then, and off Darwin, its scratch stays in `$TMPDIR`.

`ram_disk` serves a gate whose main thread runs its steps, as `make blood-check` and `make test-engine` do. While the disk attaches and formats and while it ejects, the gate holds SIGTERM and SIGINT (`_Stops`), so neither stops `hdiutil` or `diskutil`: one held at the attach raises once the attach is done, inside the `try` whose `finally` ejects the disk, and one held at the eject raises once the disk is gone. While the steps run, a SIGTERM raises `Terminated` and a SIGINT `KeyboardInterrupt`, and that `finally` ejects the disk. A signal that the gate started with ignored stays ignored. A signal in the few bytecodes between the end of the steps and the `finally`'s hold, or in `contextlib`'s `__enter__` after `ram_disk` yields, can skip the eject and leave the disk attached, as a SIGKILL does.

A direct pytest run is one that no gate started, such as `uv run pytest engine/ -n auto`. The root conftest (`pytest_cmdline_main`) holds a disk of its own (`DIRECT_PYTEST`) around the whole session with `ram_disk`, when the session runs xdist workers and its targets reach engine/, and its scratch would otherwise be on the SSD (`scratch_on_home_volume`), which it is not inside a gate or in a side tree of `scratch_tree`. A session without workers runs a few files at most (`pytest_guards.serial_session`), so it stays in `$TMPDIR` and does not wait the two seconds or so that a disk takes to attach and eject. A SIGTERM ends such a session through pytest, as an internal error that names `Terminated`, and the disk is ejected once the workers have ended, for which xdist waits up to ten seconds.

`child_ram_disk` serves gate:engine-contracts, which the cycle runs in a worker thread and which gives the disk to the suite's child alone, in its environment. It installs no handler and leaves `TMPDIR` and `tempfile` as they are, since the cycle's other gates run beside it. A stop raises in the cycle's main thread (`cycle_stop.stop_signals`), which does not interrupt the gate's thread: the main thread terminates the children and waits for the gate's thread, which ejects the disk once the suite's child is reaped. The contracts lane's recorder puts only reads inside the checkout in a test's closure (`repo_relative_read` in engine/conftest.py), so a test's closure is the same whether `TMPDIR` is on the disk or not.

`hdiutil` and `diskutil` run in a process group of their own, so neither a Ctrl-C at the terminal nor a SIGTERM to the cycle's process group reaches them. A gate of either kind first ejects every disk of every kind whose PID no longer runs, once `diskutil info` and `hdiutil info` show that the volume is on an attached disk image. A SIGKILL between the attach and the format leaves a disk with no volume, which no gate finds; `hdiutil info` lists it and `diskutil eject` ejects it. When a gate is killed by SIGKILL, the processes it started go on running, and the next gate ejects its disk under them, unmounting it by force when they hold files on it.

When pytest fails on a disk, the gate copies its directories to a folder of its own under the project's `tmp/` before the disk goes (`keep_pytest`), where they stay until the gate's next failed run replaces them. Direct runs hold no gate lock, so several can fail at once, and each keeps its directories in a folder of its own, of which the newest `KEPT_DIRECT_RUNS` stay (`keep_direct_run`). The engine suite's gates and direct runs also say that the disk ran out of room when a red run's output names `ENOSPC`, which a direct run does not look for, or its disk has less than `ROOM_LEFT` free (`keep_failed_run`, `out_of_room`). A disk does not grow with the workers, though the scratch does, so a run of many more workers than its kind's size allows for can fill it. On Darwin the write meter's figures (`write_meter`) still count the writes to the disk, since they count the coalition's logical writes wherever they go, so they do not show what the disk keeps off the SSD.

Blood also keeps its publish locks under `$TMPDIR`, in `blood-publish-<uid>`, so on Darwin a gate's Blood processes do not share them with Blood processes outside the gate. Each lock serializes the publication of one link's binary and sidecars and is keyed by the output's path, as Blood's compiler source says; a gate's Blood processes link their tests' binaries into the gate's scratch and the program to a path in the checkout that the script's lock keeps to one process at a time (`engine/bootstrap.sh`), so no process outside the gate links to a path while the gate does.

The tests run the disks against stand-ins for `hdiutil` and `diskutil` on every platform, so only a gate or a direct run on a Mac attaches a real disk. All three kinds have run on a Mac.

`blood test` deletes its scratch when it ends, and when a test fails or times out, but a SIGINT, SIGTERM or SIGKILL of the driver leaves its `.k2-*` and `.b2-*` directories and its tests' `.bt-*` directory, and a compile it was running leaves its own, such as `.blood-std-archive.blood-tmp-*`; a test that was running when the driver went deletes its own directory inside `.bt-*` if it ends on its own. The driver's directories, a compile's and the tests' inside `.bt-*` are each named `.<label>.blood-tmp-<pid>-<suffix>` after the process that made it, with the PID in decimal at the top of the temporary directory and in base 36 inside `.bt-*`. `clear_stale` deletes those of this user that are older than `STALE_SECONDS` and whose PID no longer runs, and then each `.bt-*` directory that is empty and as old. The age keeps a running run's directories even when its PIDs are in another PID namespace, since no run lasts that long.
"""

from __future__ import annotations

import contextlib
import fcntl
import os
import plistlib
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from xml.parsers.expat import ExpatError

REPO_ROOT = Path(__file__).resolve().parents[2]
SECTOR_BYTES = 512
VOLUMES = Path("/Volumes")
# Held while a gate of either kind ejects the disks of killed gates and attaches its own. The gates of every checkout on the machine take this one file.
ATTACH_LOCK = Path.home() / "Library" / "Caches" / "ams-blood-check-ram-disk.lock"
# Where a failed pytest step of `make blood-check` has its directories copied from the RAM disk.
KEPT_PYTEST = REPO_ROOT / "tmp" / "blood-check-pytest"
# Where failed direct pytest runs have their directories copied, each in a folder named for its PID, and how many of those stay, as many as the runs pytest keeps in `$TMPDIR`.
KEPT_DIRECT = REPO_ROOT / "tmp" / "direct-pytest"
KEPT_DIRECT_RUNS = 3
# The free room below which a disk that a failed run leaves counts as having run out of room (`out_of_room`).
ROOM_LEFT = 64 << 20
DARWIN = sys.platform == "darwin"
STALE_SECONDS = 24 * 60 * 60
_SCRATCH = re.compile(r"\..+\.blood-tmp-(?P<pid>[0-9a-z]+)-[0-9a-z]+")
_TESTS = re.compile(r"\.bt-[0-9a-z]+")


@dataclass(frozen=True)
class Kind:
    """A gate's kind of RAM disk: the prefix of its volume's name, which the attaching process's PID follows, and its size."""

    prefix: str
    size: int


# `make blood-check`'s disk: more than four times the most the whole gate holds at two workers, which issue #713's second comment measures.
BLOOD_CHECK = Kind("AMS-blood-check-", 1 << 30)
# The engine suite's disk: about twice the 2.02 GB that the whole suite held at most on a RAM disk in issue #713's second comment, since pytest keeps every directory until the session ends.
ENGINE_SUITE = Kind("AMS-engine-suite-", 4 << 30)
# A direct pytest run's disk, as large as the engine suite's, since such a run can be the whole suite.
DIRECT_PYTEST = Kind("AMS-pytest-", 4 << 30)
KINDS = (BLOOD_CHECK, ENGINE_SUITE, DIRECT_PYTEST)

# How a gate says a line, which it puts after its own name.
Say = Callable[[str], None]


def printer(gate: str) -> Say:
    """A `Say` that prints each line after `gate` and a colon."""
    return lambda text: print(f"{gate}: {text}", flush=True)


class RamDiskError(RuntimeError):
    """The RAM disk did not attach, or the gate cannot use it. The message says why."""


class Terminated(BaseException):
    """A SIGTERM reached the gate inside `ram_disk` on Darwin (`_Stops`)."""


@dataclass(frozen=True)
class RamDisk:
    device: str
    mount: Path


def _runs(pid: int) -> bool:
    """Whether a process `pid` runs, or may: a PID that is not positive is taken as running."""
    if pid <= 0:
        return True
    try:
        os.kill(pid, 0)
    except ProcessLookupError, OverflowError:
        return False
    except PermissionError:
        return True
    return True


def _pid_runs(field: str) -> bool:
    """Whether the PID a scratch name carries runs, read in base 36 and, when it is all digits, in decimal too."""
    readings = {int(field, 36), *([int(field)] if field.isdigit() else [])}
    return any(_runs(pid) for pid in readings)


def _age(entry: os.DirEntry[str], now: float) -> float | None:
    """The seconds since `entry` last changed when it is a directory, not a link, of this user's; None otherwise."""
    try:
        if not entry.is_dir(follow_symlinks=False):
            return None
        stat = entry.stat(follow_symlinks=False)
    except OSError:
        return None
    return now - stat.st_mtime if stat.st_uid == os.getuid() else None


def _ours_and_old(entry: os.DirEntry[str], now: float) -> bool:
    """Whether `entry` is a directory, not a link, of this user's that has not changed for `STALE_SECONDS`."""
    age = _age(entry, now)
    return age is not None and age >= STALE_SECONDS


def _stale(entry: os.DirEntry[str], now: float) -> bool:
    found = _SCRATCH.fullmatch(entry.name)
    return found is not None and _ours_and_old(entry, now) and not _pid_runs(found["pid"])


def _entries(directory: str | Path) -> list[os.DirEntry[str]]:
    try:
        with os.scandir(directory) as entries:
            return list(entries)
    except OSError:
        return []


def clear_stale(directory: Path, now: float | None = None) -> int:
    """Delete the scratch directories in `directory`, and in its `.bt-*` directories, that killed Blood runs left, and return how many it deleted. A `.bt-*` entry that is a link, or not this user's, is left alone, unread."""
    now = time.time() if now is None else now
    cleared = 0
    for entry in _entries(directory):
        if _TESTS.fullmatch(entry.name):
            # Read before its entries go, which changes its time.
            age = _age(entry, now)
            if age is None:
                continue
            for inner in _entries(entry.path):
                if _stale(inner, now):
                    cleared += _deleted(inner.path)
            if age >= STALE_SECONDS:
                with contextlib.suppress(OSError):
                    os.rmdir(entry.path)
                    cleared += 1
        elif _stale(entry, now):
            cleared += _deleted(entry.path)
    return cleared


def _deleted(path: str) -> bool:
    """Delete the directory `path` as far as it goes, and return whether it is gone."""
    shutil.rmtree(path, ignore_errors=True)
    return not os.path.lexists(path)


def _command(*argv: str) -> subprocess.CompletedProcess[str]:
    """Run `argv` in a process group of its own, so that a Ctrl-C at the terminal does not reach it, giving status 127 when it cannot start."""
    try:
        return subprocess.run(
            argv, stdin=subprocess.DEVNULL, capture_output=True, text=True, check=False, process_group=0
        )
    except OSError as error:
        return subprocess.CompletedProcess(argv, 127, "", str(error))


def _eject_or_say(device: str, say: Say) -> None:
    """Eject `device`, and say the command that ejects it when it does not go."""
    if not eject(device):
        say(f"{device} did not eject; `diskutil eject {device}` ejects it")


def attach(name: str, size: int, say: Say) -> RamDisk:
    """Attach a RAM disk of `size` bytes and format it as the APFS volume `name`. Raises `RamDiskError` when `VOLUMES` already has an entry of that name, which would make macOS mount the new volume under another, when either command fails, or when this process cannot write to the volume. The disk is the first `/dev/disk<n>` in what `hdiutil attach` prints, and it is ejected first when `hdiutil attach` fails after printing it, when it does not format or cannot be written to, and when an exception stops its formatting."""
    mount = VOLUMES / name
    if os.path.lexists(mount):
        raise RamDiskError(f"{mount} is already there")
    made = _command("hdiutil", "attach", "-nomount", f"ram://{size // SECTOR_BYTES}")
    found = re.search(r"/dev/disk[0-9]+\b", made.stdout)
    if made.returncode != 0 or found is None:
        if found is not None:
            _eject_or_say(found[0], say)
        raise RamDiskError(f"hdiutil attach ended with status {made.returncode}: {made.stderr.strip()}")
    device = found[0]
    try:
        formatted = _command("diskutil", "erasevolume", "APFS", name, device)
    except BaseException:
        _eject_or_say(device, say)
        raise
    if formatted.returncode != 0 or not mount.is_dir():
        _eject_or_say(device, say)
        raise RamDiskError(
            f"diskutil erasevolume ended with status {formatted.returncode}: {formatted.stderr.strip()}"
        )
    if not _writable(mount):
        _eject_or_say(device, say)
        raise RamDiskError(f"the gate cannot write to {mount}")
    return RamDisk(device, mount)


def _writable(directory: Path) -> bool:
    """Whether this process can make a file in `directory` and delete it."""
    probe = directory / ".ams-write-probe"
    try:
        probe.touch(exist_ok=False)
        probe.unlink()
    except OSError:
        return False
    return True


def eject(device: str) -> bool:
    """Eject the disk `device`, unmounting it by force first when a plain eject fails, as when a killed child still holds a file on it. Returns whether it went."""
    if _command("diskutil", "eject", device).returncode == 0:
        return True
    _command("diskutil", "unmountDisk", "force", device)
    return _command("diskutil", "eject", device).returncode == 0


def _plist(*argv: str) -> dict[str, object]:
    answer = _command(*argv)
    if answer.returncode != 0:
        return {}
    try:
        loaded = plistlib.loads(answer.stdout.encode())
    except ValueError, ExpatError:
        return {}
    return loaded if isinstance(loaded, dict) else {}


def _image_devices() -> set[str]:
    """The devices of every attached disk image (`hdiutil info -plist`)."""
    images = _plist("hdiutil", "info", "-plist").get("images")
    return {
        entity["dev-entry"]
        for image in (images if isinstance(images, list) else [])
        if isinstance(image, dict)
        for entity in image.get("system-entities", [])
        if isinstance(entity, dict) and isinstance(entity.get("dev-entry"), str)
    }


def _image_of(mount: Path) -> str | None:
    """The whole disk-image device under the APFS volume at `mount`, its container's physical store, when `hdiutil info` lists it among the attached images; None otherwise."""
    stores = _plist("diskutil", "info", "-plist", str(mount)).get("APFSPhysicalStores")
    store = (
        stores[0].get("APFSPhysicalStore")
        if isinstance(stores, list) and stores and isinstance(stores[0], dict)
        else None
    )
    if not isinstance(store, str):
        return None
    device = "/dev/" + re.sub(r"s[0-9]+$", "", store)
    return device if device in _image_devices() else None


def _directory(entry: os.DirEntry[str]) -> bool:
    """Whether `entry` is a directory and not a link."""
    try:
        return entry.is_dir(follow_symlinks=False)
    except OSError:
        return False


def _pid_of(name: str) -> int | None:
    """The PID a volume of one of `KINDS` is named for, or None for a volume of no kind."""
    for kind in KINDS:
        field = name.removeprefix(kind.prefix)
        if field != name and field.isdigit():
            return int(field)
    return None


def eject_stale() -> list[str]:
    """Eject each RAM disk of every kind in `KINDS` whose PID no longer runs, or is this process's, which holds none of its own while it attaches one, and return their names. A link of such a name is passed over."""
    ejected = []
    for entry in sorted(_entries(VOLUMES), key=lambda entry: entry.name):
        pid = _pid_of(entry.name)
        if pid is None or (pid != os.getpid() and _runs(pid)):
            continue
        if not _directory(entry):
            continue
        device = _image_of(Path(entry.path))
        if device is not None and eject(device):
            ejected.append(entry.name)
    return ejected


SIGNALS = (signal.SIGTERM, signal.SIGINT)


def _exception(signum: int) -> BaseException:
    return Terminated() if signum == signal.SIGTERM else KeyboardInterrupt()


class _Stops:
    """The SIGTERM and SIGINT handler inside `ram_disk`. A signal raises `Terminated` for a SIGTERM or `KeyboardInterrupt` for a SIGINT, but while `held` is a list it is kept there instead. Python runs the handler in the main thread whichever thread the signal reached, so holding works in a process with other threads."""

    def __init__(self) -> None:
        self.held: list[int] | None = None

    def __call__(self, signum: int, frame: object) -> None:
        if self.held is None:
            raise _exception(signum)
        self.held.append(signum)

    def release(self) -> None:
        """Stop holding, and raise the exception of a held SIGTERM, or else of a held SIGINT."""
        held, self.held = self.held or [], None
        if held:
            raise _exception(signal.SIGTERM if signal.SIGTERM in held else signal.SIGINT)


@contextlib.contextmanager
def _attach_lock() -> Iterator[None]:
    """Hold `ATTACH_LOCK`, or raise `RamDiskError` when it cannot be opened."""
    try:
        ATTACH_LOCK.parent.mkdir(parents=True, exist_ok=True)
        handle = ATTACH_LOCK.open("a")
    except OSError as error:
        raise RamDiskError(f"{ATTACH_LOCK} did not open: {error}") from None
    with handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield


def _attach_own(kind: Kind, say: Say, attaching: Callable[[], None] = lambda: None) -> RamDisk | None:
    """With `ATTACH_LOCK` held, eject the disks of killed gates (`eject_stale`), call `attaching`, and attach this process's disk of `kind`; say what was ejected and where the scratch goes. Returns the disk, or None when it does not attach."""
    disk = None
    try:
        with _attach_lock():
            for name in eject_stale():
                say(f"ejected {name}, the RAM disk of a gate that was killed")
            attaching()
            disk = attach(f"{kind.prefix}{os.getpid()}", kind.size, say)
    except RamDiskError as error:
        say(f"no RAM disk ({error}), so the scratch goes to {tempfile.gettempdir()}")
    if disk is not None:
        say(f"the scratch goes to the RAM disk {disk.mount}")
    return disk


@contextlib.contextmanager
def ram_disk(kind: Kind, say: Say) -> Iterator[RamDisk | None]:
    """On Darwin, attach the gate's RAM disk of `kind` and point `TMPDIR` and `tempfile` at it, then put them back and eject the disk when the body ends, normally, by an exception, or by a SIGTERM or SIGINT. The disks of killed gates are ejected first (`eject_stale`), with `ATTACH_LOCK` held from before that until this gate's disk is formatted and found writable. Inside it SIGTERM and SIGINT go to a `_Stops` handler, unless the gate started with that signal ignored, which holds them while the disk attaches and while it ejects: one held while it attached raises before `ram_disk` yields, and one held while it ejected once it is gone and the earlier handlers are back. Yields the disk, or None off Darwin and when it does not attach."""
    if not DARWIN:
        yield None
        return
    before = os.environ.get("TMPDIR")
    earlier = {signum: signal.getsignal(signum) for signum in SIGNALS}
    stops = _Stops()
    disk = None
    try:
        for signum, handler in earlier.items():
            if handler is not signal.SIG_IGN:
                signal.signal(signum, stops)
        disk = _attach_own(kind, say, lambda: setattr(stops, "held", []))
        if disk is not None:
            os.environ["TMPDIR"] = f"{disk.mount}/"
            tempfile.tempdir = None
        # A signal held while the disk attached raises here, inside the `try` that ejects it.
        stops.release()
        yield disk
    finally:
        # An attribute store, which runs no handler first, as a call can.
        stops.held = []
        if disk is not None:
            if before is None:
                os.environ.pop("TMPDIR", None)
            else:
                os.environ["TMPDIR"] = before
            tempfile.tempdir = None
            _eject_or_say(disk.device, say)
        for signum, handler in earlier.items():
            # `signal.getsignal` gives None for a handler that Python did not install, which goes back as the default.
            signal.signal(signum, handler if handler is not None else signal.SIG_DFL)
        stops.release()


@contextlib.contextmanager
def child_ram_disk(kind: Kind, say: Say) -> Iterator[RamDisk | None]:
    """On Darwin, attach this process's RAM disk of `kind` for a gate that gives it to a child of its own, and eject it when the body ends, however it ends; the disks of killed gates are ejected first, as `ram_disk` does. It installs no signal handler and leaves `TMPDIR` and `tempfile` as they are, so it runs in any thread. Yields the disk, or None off Darwin and when it does not attach."""
    if not DARWIN:
        yield None
        return
    disk = _attach_own(kind, say)
    try:
        yield disk
    finally:
        if disk is not None:
            _eject_or_say(disk.device, say)


def _remove(path: Path) -> None:
    """Delete the tree at `path`, if there is one, making each directory in it writable first so that a read-only one does not keep its entries; what still does not go stays."""
    if path.is_symlink() or not path.is_dir():
        with contextlib.suppress(OSError):
            path.unlink()
        return
    with contextlib.suppress(OSError):
        path.chmod(0o700)
    for root, directories, _ in os.walk(path):
        for name in directories:
            inner = os.path.join(root, name)
            if not os.path.islink(inner):
                with contextlib.suppress(OSError):
                    os.chmod(inner, 0o700)
    shutil.rmtree(path, ignore_errors=True)


def keep_pytest(disk: RamDisk, kept: Path, say: Say) -> Path | None:
    """Copy pytest's directories on `disk` (`pytest-of-*`) to `kept`, in place of what it held, and return it, or None when there are none or the copy fails. The copy goes to a sibling of `kept` and replaces it once every directory is copied, so `kept` stays as it was until then, and a copy that fails or that an exception stops is deleted. An entry that does not copy, such as one that cannot be read, is left out, and the gate says how many were and the first of them. Links are copied as links, so one that points into the disk, such as `pytest-current`, points nowhere once the disk goes."""
    trees = sorted(disk.mount.glob("pytest-of-*"))
    if not trees:
        return None
    copy = kept.with_name(f".{kept.name}.copy")
    old = kept.with_name(f".{kept.name}.old")
    left_out: list[str] = []
    try:
        _remove(copy)
        _remove(old)
        copy.mkdir(parents=True)
        for tree in trees:
            try:
                shutil.copytree(tree, copy / tree.name, symlinks=True)
            except shutil.Error as error:
                left_out.extend(str(entry[0]) for entry in error.args[0])
        try:
            if os.path.lexists(kept):
                kept.rename(old)
            copy.rename(kept)
        except BaseException:
            if not os.path.lexists(kept) and os.path.lexists(old):
                old.rename(kept)
            raise
        _remove(old)
    except BaseException as error:
        _remove(copy)
        if not isinstance(error, OSError):
            raise
        say(f"pytest's directories were not kept: {error}")
        return None
    if left_out:
        say(f"{len(left_out)} entries of pytest's directories did not copy, among them {left_out[0]}")
    return kept


def out_of_room(disk: RamDisk, output: str) -> str | None:
    """What a gate says when pytest failed on `disk` and may have failed for want of room on it: when `output` names `ENOSPC` (`[Errno 28]` or `No space left on device`), or the disk has less than `ROOM_LEFT` free or cannot be measured. None otherwise."""
    named = "[Errno 28]" in output or "No space left on device" in output
    try:
        usage = shutil.disk_usage(disk.mount)
    except OSError as error:
        return f"the RAM disk {disk.mount} could not be measured ({error}), so tests may have failed for want of room on it"
    if not named and usage.free >= ROOM_LEFT:
        return None
    return f"the RAM disk {disk.mount} ran out of room ({usage.free >> 20} MiB of {usage.total >> 20} MiB free{', and the output names ENOSPC' if named else ''}), so tests that wrote to it may have failed for want of room alone"


def keep_failed_run(disk: RamDisk, kept: Path, output: str, say: Say) -> None:
    """After pytest failed on `disk`, say when the disk ran out of room (`out_of_room`), copy pytest's directories to `kept` (`keep_pytest`), and say where they are."""
    full = out_of_room(disk, output)
    if full is not None:
        say(full)
    if keep_pytest(disk, kept, say) is not None:
        say(f"pytest's directories are kept in {kept}")


def keep_direct_run(disk: RamDisk, say: Say) -> None:
    """Keep a failed direct pytest run's directories in a folder of `KEPT_DIRECT` named for this process (`keep_failed_run`), and delete all but the newest `KEPT_DIRECT_RUNS` entries there."""
    keep_failed_run(disk, KEPT_DIRECT / str(os.getpid()), "", say)
    dated = []
    for entry in _entries(KEPT_DIRECT):
        with contextlib.suppress(OSError):
            dated.append((entry.stat(follow_symlinks=False).st_mtime, entry.path))
    for _, path in sorted(dated, reverse=True)[KEPT_DIRECT_RUNS:]:
        _remove(Path(path))


def scratch_on_home_volume() -> bool:
    """Whether the temporary directory is on the volume of the user's home folder, which on a Mac is the internal SSD's. It is not when a gate or a side tree has put `TMPDIR` on a RAM disk."""
    try:
        return os.stat(tempfile.gettempdir()).st_dev == os.stat(Path.home()).st_dev
    except OSError:
        return False
