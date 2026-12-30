"""Where `make blood-check` keeps its scratch (`ram_disk`), and the clearing of the scratch that killed Blood runs leave in a temporary directory (`clear_stale`).

Blood writes its scratch under `$TMPDIR`: `blood test` gives each test a directory and links each cohort of tests there, and a compile stages archives there. On macOS `$TMPDIR` is on the internal SSD, and a scratch file's bytes reach the device even when the file is deleted soon after, so on Darwin the gate runs every step, its pytest step included, with `TMPDIR` on a RAM disk of its own: `hdiutil attach -nomount ram://` of `RAM_DISK_BYTES`, formatted by `diskutil erasevolume APFS` as the volume `VOLUME_PREFIX` followed by the gate's PID, and ejected by `diskutil eject` when the gate ends. Gates attach their disks one at a time, each holding `ATTACH_LOCK` while it ejects the disks of killed gates and attaches its own, so that no gate ejects another's disk under a device number that macOS gave out again. A disk that attaches but does not format, or whose volume the gate cannot write to, is ejected at once.

While the disk attaches and formats and while it ejects, the gate holds SIGTERM and SIGINT (`_Stops`), so neither stops `hdiutil` or `diskutil`: one held at the attach raises once the attach is done, inside the `try` whose `finally` ejects the disk, and one held at the eject raises once the disk is gone. While the steps run, a SIGTERM raises `Terminated` and a SIGINT `KeyboardInterrupt`, and that `finally` ejects the disk. `hdiutil` and `diskutil` run in a process group of their own, so a Ctrl-C at the terminal does not reach them. A signal that the gate started with ignored stays ignored. A signal in the few bytecodes between the end of the steps and the `finally`'s hold, or in `contextlib`'s `__enter__` after `ram_disk` yields, can skip the eject and leave the disk attached, as a SIGKILL does.

The next gate first ejects every disk of the prefix whose PID no longer runs, once `diskutil info` and `hdiutil info` show that the volume is on an attached disk image. A SIGKILL between the attach and the format leaves a disk with no volume, which no gate finds; `hdiutil info` lists it and `diskutil eject` ejects it. When the pytest step fails, its directories are copied to `KEPT_PYTEST` before the disk goes (`keep_pytest`), where they stay until the next failed pytest step replaces them. Off Darwin, or when the disk does not attach, the scratch stays in `$TMPDIR`. The disk does not grow with `BLOOD_JOBS`, though the scratch does, so a run of many more workers than the default two can fill it. On Darwin the check line's written figure (`write_meter.Tally`) still counts the writes to the disk, since it counts the coalition's logical writes wherever they go, so it does not show what the disk keeps off the SSD.

Blood also keeps its publish locks under `$TMPDIR`, in `blood-publish-<uid>`, so on Darwin the gate's Blood steps do not share them with Blood processes outside the gate. Each lock serializes the publication of one link's binary and sidecars and is keyed by the output's path, as Blood's compiler source says; the gate links its tests' binaries into its own scratch and each program to a path that holds the building process's PID (`blood_build.build`), so no process outside the gate links to a path the gate links to.

The tests run this path against stand-ins for `hdiutil` and `diskutil` on every platform, so only `make blood-check` on a Mac attaches a real disk.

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
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from xml.parsers.expat import ExpatError

REPO_ROOT = Path(__file__).resolve().parents[2]
# The RAM disk's size: more than four times the most the whole gate holds at two workers, which issue #713's second comment measures.
RAM_DISK_BYTES = 1 << 30
SECTOR_BYTES = 512
VOLUME_PREFIX = "AMS-blood-check-"
VOLUMES = Path("/Volumes")
# Held while a gate ejects the disks of killed gates and attaches its own.
ATTACH_LOCK = Path.home() / "Library" / "Caches" / "ams-blood-check-ram-disk.lock"
# Where a failed pytest step's directories are copied from the RAM disk.
KEPT_PYTEST = REPO_ROOT / "tmp" / "blood-check-pytest"
DARWIN = sys.platform == "darwin"
STALE_SECONDS = 24 * 60 * 60
_SCRATCH = re.compile(r"\..+\.blood-tmp-(?P<pid>[0-9a-z]+)-[0-9a-z]+")
_TESTS = re.compile(r"\.bt-[0-9a-z]+")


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


def _eject_or_say(device: str) -> None:
    """Eject `device`, and print the command that ejects it when it does not go."""
    if not eject(device):
        print(f"blood-check: {device} did not eject; `diskutil eject {device}` ejects it", flush=True)


def attach(name: str) -> RamDisk:
    """Attach a RAM disk of `RAM_DISK_BYTES` and format it as the APFS volume `name`. Raises `RamDiskError` when `VOLUMES` already has an entry of that name, which would make macOS mount the new volume under another, when either command fails, or when this process cannot write to the volume. The disk is the first `/dev/disk<n>` in what `hdiutil attach` prints, and it is ejected first when `hdiutil attach` fails after printing it, when it does not format or cannot be written to, and when an exception stops its formatting."""
    mount = VOLUMES / name
    if os.path.lexists(mount):
        raise RamDiskError(f"{mount} is already there")
    made = _command("hdiutil", "attach", "-nomount", f"ram://{RAM_DISK_BYTES // SECTOR_BYTES}")
    found = re.search(r"/dev/disk[0-9]+\b", made.stdout)
    if made.returncode != 0 or found is None:
        if found is not None:
            _eject_or_say(found[0])
        raise RamDiskError(f"hdiutil attach ended with status {made.returncode}: {made.stderr.strip()}")
    device = found[0]
    try:
        formatted = _command("diskutil", "erasevolume", "APFS", name, device)
    except BaseException:
        _eject_or_say(device)
        raise
    if formatted.returncode != 0 or not mount.is_dir():
        _eject_or_say(device)
        raise RamDiskError(
            f"diskutil erasevolume ended with status {formatted.returncode}: {formatted.stderr.strip()}"
        )
    if not _writable(mount):
        _eject_or_say(device)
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


def eject_stale() -> list[str]:
    """Eject each RAM disk of `VOLUME_PREFIX` whose PID no longer runs, or is this process's, which has attached none yet, and return their names. A link of such a name is passed over."""
    ejected = []
    for entry in sorted(_entries(VOLUMES), key=lambda entry: entry.name):
        field = entry.name.removeprefix(VOLUME_PREFIX)
        if field == entry.name or not field.isdigit() or (int(field) != os.getpid() and _runs(int(field))):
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


@contextlib.contextmanager
def ram_disk() -> Iterator[RamDisk | None]:
    """On Darwin, attach the gate's RAM disk and point `TMPDIR` and `tempfile` at it, then put them back and eject the disk when the body ends, normally, by an exception, or by a SIGTERM or SIGINT. The disks of killed gates are ejected first (`eject_stale`), with `ATTACH_LOCK` held from before that until this gate's disk is formatted and found writable. Inside it SIGTERM and SIGINT go to a `_Stops` handler, unless the gate started with that signal ignored, which holds them while the disk attaches and while it ejects: one held while it attached raises before `ram_disk` yields, and one held while it ejected once it is gone and the earlier handlers are back. Yields the disk, or None off Darwin and when it does not attach."""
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
        try:
            with _attach_lock():
                for name in eject_stale():
                    print(f"blood-check: ejected {name}, the RAM disk of a gate that was killed", flush=True)
                stops.held = []
                disk = attach(f"{VOLUME_PREFIX}{os.getpid()}")
        except RamDiskError as error:
            print(
                f"blood-check: no RAM disk ({error}), so the scratch goes to {tempfile.gettempdir()}",
                flush=True,
            )
        if disk is not None:
            print(f"blood-check: the scratch goes to the RAM disk {disk.mount}", flush=True)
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
            _eject_or_say(disk.device)
        for signum, handler in earlier.items():
            # `signal.getsignal` gives None for a handler that Python did not install, which goes back as the default.
            signal.signal(signum, handler if handler is not None else signal.SIG_DFL)
        stops.release()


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


def keep_pytest(disk: RamDisk, kept: Path = KEPT_PYTEST) -> Path | None:
    """Copy pytest's directories on `disk` (`pytest-of-*`) to `kept`, in place of what it held, and return it, or None when there are none or the copy fails. The copy goes to a sibling of `kept` and replaces it once every directory is copied, so `kept` stays as it was until then, and a copy that fails or that an exception stops is deleted. An entry that does not copy, such as one that cannot be read, is left out, and the gate prints how many were and the first of them. Links are copied as links, so one that points into the disk, such as `pytest-current`, points nowhere once the disk goes."""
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
        print(f"blood-check: pytest's directories were not kept: {error}", flush=True)
        return None
    if left_out:
        print(
            f"blood-check: {len(left_out)} entries of pytest's directories did not copy, among them {left_out[0]}",
            flush=True,
        )
    return kept
