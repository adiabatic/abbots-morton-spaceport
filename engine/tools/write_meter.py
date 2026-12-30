"""SSD-write readings for a cycle pass, a fault-kit run or a check invocation, in bytes, from the kernel's counters for a whole process tree, so a child's writes still count after it exits. `read()` returns a `WriteReading`, and `delta(earlier, later)` returns the bytes written between two readings as a `WriteDelta` that names the basis its figure rests on. Each platform has its own source of counters and its own reading (Darwin's resource coalition, Linux's cgroup and ledger, below); what a reading holds, the bases and `delta` are the same on both.

On Darwin the source is the reading process's resource coalition, which the kernel keeps for a process tree: a child inherits its parent's coalition, a new session does not leave it, and the coalition keeps an exited member's counters, so one read covers every process a pass has run, those that uv, pytest-xdist and make reaped included. `proc_pidinfo`'s coalition flavor gives a pid's coalition and `coalition_info_resource_usage` reads its counters, without root. That call is a private libsystem export, and `_COALITION_FIELDS` is the leading part of XNU's `struct coalition_resource_usage`, which no public header declares, so every reading checks the layout it reads (below).

The Darwin figure is the coalition's logical writes, immediate plus deferred plus metadata less invalidated (`WriteReading.logical`), which the kernel counts at `write()` time whoever later flushes the pages. `byteswritten` (`WriteReading.diskio`) is kept beside it and reads low: it counts only the I/O the writer's own threads issue, so a file held open while the kernel flushed it reads 0 of its 4 MB. Logical writes over-count sub-page writes (by a quarter for 4 KB writes into 16 KB pages) and count each rewrite of a page still in the cache at full size, and read within 0.25% for the 64 KB and 1 MiB writes that carry nearly all of a pass's bytes. Writes to the null device, into a drained pipe, named (a FIFO) or anonymous, and by an APFS clone count nothing.

Each Darwin reading also scans every pid (`proc_listallpids`) for the coalition's live members and records each one's pid, parent, start time and own `ri_logical_writes` as a `Member`, reading `proc_pid_rusage` into `peak_rss`'s `rusage_info_v4` structure. A process another user owns, such as a terminal's `login`, gives its parent through the short BSD-info flavor, and neither its start time nor its writes.

On Linux the source is the reading process's cgroup v2 group (the `0::` line of `/proc/<pid>/cgroup`), whose `cgroup.procs` lists its live processes: a child starts in its parent's group and a new session does not leave it, though a process can move itself to another group the user's manager delegates, as `systemd-run --scope` does. A plain user's group has no `io.stat`, since the user manager delegates only the cpu, memory and pids controllers, so the counters are each member's `/proc/<pid>/io`: `write_bytes`, the bytes of the page-cache pages the process dirtied, counted as each page turns dirty, and of its direct I/O, and `cancelled_write_bytes`, those of dirty pages a truncation dropped before writeback, each over the process's threads and the children it reaped. A process's counter goes with it: the parent that reaps it adds it to its own, and nothing in the group does when the user manager or init reaps an orphan, or when a zombie, whose counter this user cannot read, is never reaped. So the reading process keeps a ledger (`_Ledger`) over its readings of one group. It credits each member's rise since the reading before; when a member it saw has gone, the parent it had at that sighting, when still a member and not ignoring SIGCHLD, has reaped it, and the member's last-seen counter is withheld from that parent's later rises, so a reaped child counts once and what it wrote after its last sighting counts through the parent; a process that has left the live members but still exists (a zombie, one that moved out of the group, one this user may no longer read) keeps what it was credited until it is gone. `WriteReading.usage` holds the ledger's two credited totals since the process's first reading, which only rise, and the figure is the first less the second; `diskio` is None. A `Member`'s writes are what the ledger has credited it, written less cancelled, so a reaped child's writes stay the child's and an outsider's share is its own; its start time comes from `/proc/<pid>/stat`.

Where Linux's figure is weaker than Darwin's: a process reaped outside the group, by a parent that ignores SIGCHLD, or never, loses what it wrote since the last reading that saw it, and one that started and ended between two readings so loses all of it (the fault kit's poll every `fault_kit.WRITE_POLL_S` bounds the first; a cycle pass reads only at each step's spawn and reap, so an orphan a step leaves can lose more); a parent that reaps with SA_NOCLDWAIT set rather than SIGCHLD ignored adds nothing, and the counter withheld from it then holds back as much of its own later writes; writes to a page already dirty count once; `cancelled_write_bytes` is charged to the process that truncates or deletes the dirty pages, whoever dirtied them, so a window in which a member deletes what an earlier window wrote, or what a process outside the group wrote, comes out low, and `delta` keeps a Linux window from going below zero; filesystem metadata and journal writes, which kernel threads issue, count nothing; a process that leaves the group takes its later writes with it; and a member reaped between two reads of one scan counts twice in that reading, an over-count the withheld counter takes back from the parent's later rises.

`delta` sorts the members of both readings by their relation to the earlier reading's process, the reader: the reader and its descendants are its tree, the members on its chain of parents are its ancestors, and every other member is an outsider. A member new in the later reading takes the side of its nearest parent the earlier reading classified, so a new child of an ancestor is an outsider; one whose parent is no member, an orphan the kernel reparented to launchd or to a Linux user manager, counts as the reader's, which keeps the bound an upper one. The basis is then one of three:

- `own`: no member is an outsider, as in a one-shot launchd job or systemd user service (`job_launch`). `bytes` is the source's logical delta, the writes of the reader's tree and its ancestors: exact on Darwin, and on Linux as exact as the ledger (above).
- `shared`: some member is an outsider, as in a terminal's coalition, where every tab's processes sit, or a Linux terminal's scope, where a tab's shell and its jobs do. `bytes` is the source's delta less each outsider's own writes over the window (`outsiders_bytes`), an upper bound over a pass: an outsider gone by the later reading, one this user cannot read, one first seen in the later reading that started before the earlier one, and one that started and exited between the readings leave their writes in it, and `outsiders_unread` counts the first three kinds, which a reading saw. An outsider first seen in the later reading that started after the earlier one comes off at its whole counter. Over a window of tens of milliseconds beside an outsider's writes the figure has read below a member's own writes (958,464 B for a child's 1 MiB beside 7.4 MB of another process's writes), so a short window's shared figure is approximate.
- `device`: either reading failed its self-check, the two readings are of different coalitions or groups, a field the figure rests on fell between them, or the platform has neither source. `bytes` is the device's delta, machine-wide, and `warning` says why.

`read(named=pid)` also records that process's own counter, whether or not it is in the coalition, so `delta` reports its writes over the window apart as `named_bytes`. It serves the review server, which runs in its own session and outlives the pass that started it, and which may sit in the pass's coalition, in the shared coalition as another pass's orphan, or in none. When it is a member, its share comes out of `bytes`, and it is never counted as an outsider. `delta` takes the later reading's named process; `named_bytes` is None when that process's share over the window cannot be read, and the process is then classified like any other member.

A reading checks itself and records what failed in `check`. On Darwin it reads the coalition before and after its scan, and no field the figure rests on (`_RISING_FIELDS`: the two task counts, `byteswritten` and the four logical-write fields) may fall between the two; the others go unchecked, since `cpu_time` can fall by microseconds as a task exits. The scan's member count must lie within what `tasks_started` less `tasks_exited` allows over the scan, which is that difference exactly when no task started or exited meanwhile, and may fall short of it by the listed pids the scan could not place because their process was exiting (ESRCH), whatever their coalition: a process tearing down its memory still counts as its coalition's for tens of milliseconds after its pid stops answering. The reader must be among the members, and the coalition's logical writes must be at least its live members' own, which a write field read from the wrong slot would likely fail. A reading that fails scans again after each pause in `_SCAN_RETRY_PAUSES_S` until the check passes, since the counters can count a task the kernel is still starting before a scan can find it, and keeps the last failure. An OS update can move a field of the private layout; the check turns that into the `device` basis and a warning rather than a wrong figure, and `engine/test_write_meter.py` reads a child's mebibyte back from the coalition. On Linux a reading fails when the group's files cannot be read, when the scan does not find the reader, or when the reader's `/proc/<pid>/io` lacks the two counters, as on a kernel without task I/O accounting; nothing it reads can fall within one reading, and the ledger's totals (`_IO_FIELDS`) may not fall between two.

`read(device=True)` also reads the machine's counters. On Darwin one `ioreg` run gives the internal SSD's `Bytes (Write)` from the block-storage driver above BSD `disk0` (`device`), and the `Bytes written to block device` of the APFS volume with the `VM` role under it (`swap`), which is swap in bytes. On Linux `device` is the sectors written, in 512-byte units, of each whole disk under the filesystem that holds this module, through its partition and device-mapper layers (`base_disks`), from `/sys/block/<disk>/stat`, and `swap` is `/proc/vmstat`'s `pswpout` pages in bytes. A filesystem whose device number has no `/sys/dev/block` entry, as on btrfs, ZFS, overlayfs or tmpfs, gives no device, and the reading's `device_note` says so. Both are machine-wide, and `delta` reports their deltas without netting either. `device=False` skips them, for a poll at a step's spawn and reap, where a reading is a few syscalls a process.

The callers print `warning` as a `[warn]` line. The cycle's step lines take `delta(at_spawn, at_reap).bytes` as `written_bytes`, and its run line's `written` block takes `basis`, `bytes`, `diskio_bytes`, `outsiders_bytes` and `outsiders_unread` (in the shared basis), `named_bytes` as `review_server_bytes`, `device_bytes` and `swap_bytes` from `delta(at_start, at_end)`. The cycle's step lines also take `reaped_bytes` of the rusage the driver's reap of the step gives as `own_written_bytes`, on Linux only. The meter writes no file.

Two figures serve one process tree or one check, and on Linux neither reads a group. `reaped_bytes` reads the rusage `os.wait4` gives for one reaped child: on Linux `ru_oublock` is the child's `write_bytes` over 512, with that of each thread and of every descendant the child reaped, so the figure is that tree's own, with no scan and no outsiders, at the cost of the reap and one read of this process's `/proc/<pid>/io`, which says whether the kernel keeps task I/O accounting (`_task_io_accounted`). It does not subtract `cancelled_write_bytes`, so a file deleted before writeback still counts; an orphan the kernel reparents outside the tree takes its writes with it, and so does a descendant reaped by a parent that ignores SIGCHLD; and it shares the ledger's other weak points (writes to a page already dirty count once, metadata and journal writes count nothing). On Darwin `ru_oublock` counts block operations, not bytes, and no per-process counter includes reaped children (`rusage_info_v4` has no child write field), so a step's own figure there would need a coalition of its own, which only a launchd job gives, and `reaped_bytes` is None. `Tally` is the check wrappers' figure, from its creation to its `figure`, as a `WriteFigure`: on Linux the rise of this process's `ru_oublock` and its reaped children's (`getrusage`'s `RUSAGE_SELF` plus `RUSAGE_CHILDREN`) in bytes, in the basis `reaped`, which is `reaped_bytes`'s count over this process and every child it reaped meanwhile; on Darwin `delta` of a reading without the device at each end, with its basis, `outsiders_bytes` and `outsiders_unread`, and no figure when it falls to the device basis. Under a terminal or an agent harness a Darwin tally is usually in the shared basis, an upper bound over a window of minutes, since any outsider that exits inside the window leaves its writes in the figure. The Darwin tally is untested on a Mac: `engine/test_write_meter.py` holds a test of it that runs only on Darwin, like the coalition's mebibyte test, and the platform's figure is otherwise the `delta` the cycle's windows already take.

On a platform with neither source, `read()` records why in `check` and reads no device, and `delta` returns the `device` basis with `bytes` None. The module imports only the standard library and `peak_rss`, which imports only the standard library, so a driver can import it without widening its import closure.
"""

from __future__ import annotations

import ctypes
import errno
import functools
import os
import plistlib
import resource
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from engine.tools import peak_rss

Basis = Literal["own", "shared", "device"]

_PROC_PIDTBSDINFO = 3
_PROC_PIDT_SHORTBSDINFO = 13
_PROC_PIDCOALITIONINFO = 20
_RUSAGE_INFO_V4 = 4
_COALITION_FIELDS = (
    "tasks_started",
    "tasks_exited",
    "time_nonempty",
    "cpu_time",
    "interrupt_wakeups",
    "platform_idle_wakeups",
    "bytesread",
    "byteswritten",
    "gpu_time",
    "cpu_time_billed_to_me",
    "cpu_time_billed_to_others",
    "energy",
    "logical_immediate_writes",
    "logical_deferred_writes",
    "logical_invalidated_writes",
    "logical_metadata_writes",
)
_RISING_FIELDS = (
    "tasks_started",
    "tasks_exited",
    "byteswritten",
    "logical_immediate_writes",
    "logical_deferred_writes",
    "logical_invalidated_writes",
    "logical_metadata_writes",
)
_USAGE_WORDS = 128
_SCAN_RETRY_PAUSES_S = (0.005, 0.02, 0.08, 0.2)
_IOREG = ("/usr/sbin/ioreg", "-r", "-c", "IOBlockStorageDriver", "-a", "-l", "-w0")
_IOREG_TIMEOUT_S = 30
_DEVICE_BSD_NAME = "disk0"
_SWAP_ROLE = "VM"
_CGROUP_MOUNT = Path("/sys/fs/cgroup")
_IO_FIELDS = ("write_bytes", "cancelled_write_bytes")
_SECTOR_BYTES = 512
_SIGCHLD_BIT = 1 << (signal.SIGCHLD - 1) if hasattr(signal, "SIGCHLD") else 0

_TREE = "tree"
_ANCESTOR = "ancestor"
_OUTSIDER = "outsider"


class _ProcBsdInfo(ctypes.Structure):
    _fields_ = (
        [
            (name, ctypes.c_uint32)
            for name in (
                "pbi_flags",
                "pbi_status",
                "pbi_xstatus",
                "pbi_pid",
                "pbi_ppid",
                "pbi_uid",
                "pbi_gid",
                "pbi_ruid",
                "pbi_rgid",
                "pbi_svuid",
                "pbi_svgid",
                "rfu_1",
            )
        ]
        + [("pbi_comm", ctypes.c_char * 16), ("pbi_name", ctypes.c_char * 32)]
        + [(name, ctypes.c_uint32) for name in ("pbi_nfiles", "pbi_pgid", "pbi_pjobc", "e_tdev", "e_tpgid")]
        + [
            ("pbi_nice", ctypes.c_int32),
            ("pbi_start_tvsec", ctypes.c_uint64),
            ("pbi_start_tvusec", ctypes.c_uint64),
        ]
    )


class _ProcBsdShortInfo(ctypes.Structure):
    _fields_ = (
        [(name, ctypes.c_uint32) for name in ("pbsi_pid", "pbsi_ppid", "pbsi_pgid", "pbsi_status")]
        + [("pbsi_comm", ctypes.c_char * 16)]
        + [
            (name, ctypes.c_uint32)
            for name in (
                "pbsi_flags",
                "pbsi_uid",
                "pbsi_gid",
                "pbsi_ruid",
                "pbsi_rgid",
                "pbsi_svuid",
                "pbsi_svgid",
                "pbsi_rfu",
            )
        ]
    )


@dataclass(frozen=True)
class Member:
    """One live process at a reading: its pid, its parent's pid, its start time in seconds since the epoch (None for a process another user owns), and its own logical writes since it started (`ri_logical_writes`, None where this user cannot read them). `key`, the pid with the start time, tells a process from a later one that reuses its pid."""

    pid: int
    ppid: int
    start: float | None
    logical: int | None

    @property
    def key(self) -> tuple[int, float | None]:
        return (self.pid, self.start)


@dataclass(frozen=True)
class WriteReading:
    """One reading of the meter. `pid` is the reader, `at` is `time.monotonic()` and `wall` the UTC `time.time()` stamp, both taken as the reading starts. `coalition` is the reader's resource coalition id on Darwin and its cgroup's inode number on Linux, `usage` the coalition's counters by `_COALITION_FIELDS` name as read after the scan on Darwin and the ledger's totals by `_IO_FIELDS` name with the group's process count on Linux, `members` its live members, and `check` None when the reading passed its self-check or what failed otherwise. `named` is the named process's own record. `device` and `swap` are the machine's counters, None when the reading skipped them or could not read them, and `device_note` says why a device the reading asked for is None, where the platform can tell."""

    pid: int
    at: float
    wall: float
    coalition: int | None
    usage: Mapping[str, int] | None
    members: tuple[Member, ...]
    check: str | None
    named: Member | None
    device: int | None
    swap: int | None
    device_note: str | None = None

    @property
    def logical(self) -> int | None:
        """The source's logical writes: on Darwin the coalition's immediate plus deferred plus metadata, less invalidated; on Linux the ledger's `write_bytes` less its `cancelled_write_bytes`."""
        return None if self.usage is None else _logical(self.usage)

    @property
    def diskio(self) -> int | None:
        """The coalition's `byteswritten`, the I/O its members' own threads issued; None on Linux, which has no such counter."""
        return None if self.usage is None else self.usage.get("byteswritten")


@dataclass(frozen=True)
class WriteDelta:
    """The bytes written between two readings. `basis` is `own`, `shared` or `device` (the module docstring says what each means). `bytes` is the figure, None when the basis is `device` and the device was not read. `diskio_bytes` is the coalition's `byteswritten` delta, None in the device basis. `outsiders_bytes` is what the outsiders wrote and came out of `bytes`, and `outsiders_unread` the outsiders whose share stayed in it; both are 0 in the own basis and None in the device one. `named_bytes` is the named process's own writes over the window. `device_bytes` and `swap_bytes` are the machine-wide deltas. `seconds` is the time between the readings, `warning` says why the basis is `device`, None otherwise, and `device_note` is the later reading's, or the earlier one's, account of a device it asked for and could not read."""

    basis: Basis
    bytes: int | None
    diskio_bytes: int | None
    outsiders_bytes: int | None
    outsiders_unread: int | None
    named_bytes: int | None
    device_bytes: int | None
    swap_bytes: int | None
    seconds: float
    warning: str | None
    device_note: str | None = None


def _logical(usage: Mapping[str, int]) -> int:
    if _IO_FIELDS[0] in usage:
        return usage["write_bytes"] - usage["cancelled_write_bytes"]
    return (
        usage["logical_immediate_writes"]
        + usage["logical_deferred_writes"]
        + usage["logical_metadata_writes"]
        - usage["logical_invalidated_writes"]
    )


@functools.cache
def _libc() -> ctypes.CDLL | None:
    if sys.platform != "darwin":
        return None
    try:
        # A scan makes a call a process. A CDLL call releases the GIL and can wait a switch interval to take it back from a busy thread, which stretched a 2 ms scan to 5 s beside four threads spawning processes; PyDLL keeps the GIL through each call, all of them syscalls of microseconds.
        libc = ctypes.PyDLL(None, use_errno=True)
        libc.proc_pidinfo.argtypes = [
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_uint64,
            ctypes.c_void_p,
            ctypes.c_int,
        ]
        libc.proc_listallpids.argtypes = [ctypes.c_void_p, ctypes.c_int]
        libc.proc_pid_rusage.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_void_p]
        libc.coalition_info_resource_usage.argtypes = [ctypes.c_uint64, ctypes.c_void_p, ctypes.c_size_t]
    except OSError, AttributeError:
        return None
    return libc


def _pidinfo(libc: ctypes.CDLL, pid: int, flavor: int, into: ctypes.Structure | ctypes.Array[Any]) -> bool:
    return libc.proc_pidinfo(pid, flavor, 0, ctypes.byref(into), ctypes.sizeof(into)) == ctypes.sizeof(into)


def _coalition_id(libc: ctypes.CDLL, pid: int) -> int | None:
    ids = (ctypes.c_uint64 * 5)()
    ctypes.set_errno(0)
    return int(ids[0]) if _pidinfo(libc, pid, _PROC_PIDCOALITIONINFO, ids) else None


def _usage(libc: ctypes.CDLL, coalition: int) -> dict[str, int] | None:
    words = (ctypes.c_uint64 * _USAGE_WORDS)()
    if libc.coalition_info_resource_usage(coalition, ctypes.byref(words), ctypes.sizeof(words)) != 0:
        return None
    return {name: int(words[index]) for index, name in enumerate(_COALITION_FIELDS)}


def _all_pids(libc: ctypes.CDLL) -> list[int]:
    count = libc.proc_listallpids(None, 0)
    while count > 0:
        capacity = count + 64
        pids = (ctypes.c_int * capacity)()
        count = libc.proc_listallpids(ctypes.byref(pids), ctypes.sizeof(pids))
        if 0 <= count < capacity:
            return list(pids[:count])
    return []


def _member(libc: ctypes.CDLL, pid: int) -> Member | None:
    info = _ProcBsdInfo()
    short = _ProcBsdShortInfo()
    if _pidinfo(libc, pid, _PROC_PIDTBSDINFO, info):
        ppid, start = int(info.pbi_ppid), info.pbi_start_tvsec + info.pbi_start_tvusec / 1e6
    elif _pidinfo(libc, pid, _PROC_PIDT_SHORTBSDINFO, short):
        ppid, start = int(short.pbsi_ppid), None
    else:
        return None
    rusage = peak_rss._RusageInfoV4()
    readable = libc.proc_pid_rusage(pid, _RUSAGE_INFO_V4, ctypes.byref(rusage)) == 0
    return Member(pid, ppid, start, int(rusage.ri_logical_writes) if readable else None)


def self_check(
    before: Mapping[str, int],
    after: Mapping[str, int],
    found: int,
    exiting: int,
    members: tuple[Member, ...],
    reader: int,
) -> str | None:
    """Return what a reading's self-check failed, or None when it passed. `before` and `after` are the coalition's counters read either side of the scan, `found` the number of pids the scan saw in the coalition, `exiting` the number of listed pids it could not place because their process was exiting, and `members` the records it read for them. The module docstring says what the check asks."""
    for name in _RISING_FIELDS:
        if after[name] < before[name]:
            return f"the coalition's {name} fell from {before[name]} to {after[name]} within one reading"
    least = before["tasks_started"] - after["tasks_exited"]
    most = after["tasks_started"] - before["tasks_exited"]
    if not least <= found + exiting or found > most:
        span = f"{least}" if least == most else f"{least} to {most}"
        unplaced = (
            f", and could not place {exiting} exiting {'pid' if exiting == 1 else 'pids'}" if exiting else ""
        )
        return f"tasks_started less tasks_exited puts {span} tasks in the coalition, but the scan found {found}{unplaced}"
    if all(member.pid != reader for member in members):
        return "the scan did not find the reader in its own coalition"
    own = sum(member.logical for member in members if member.logical is not None)
    if own > _logical(after):
        return f"the members' own logical writes ({own} B) exceed the coalition's ({_logical(after)} B)"
    return None


def _scan(
    libc: ctypes.CDLL, coalition: int, reader: int
) -> tuple[Mapping[str, int] | None, tuple[Member, ...], str | None]:
    before = _usage(libc, coalition)
    found = 0
    exiting = 0
    members: list[Member] = []
    for pid in _all_pids(libc):
        place = _coalition_id(libc, pid)
        if place is None:
            if ctypes.get_errno() == errno.ESRCH:
                exiting += 1
        elif place == coalition:
            found += 1
            member = _member(libc, pid)
            if member is not None:
                members.append(member)
    after = _usage(libc, coalition)
    if before is None or after is None:
        return None, (), f"coalition_info_resource_usage failed (errno {ctypes.get_errno()})"
    return after, tuple(members), self_check(before, after, found, exiting, tuple(members), reader)


def _read_coalition(
    reader: int,
) -> tuple[int | None, Mapping[str, int] | None, tuple[Member, ...], str | None]:
    libc = _libc()
    if libc is None:
        return None, None, (), "libsystem has no coalition_info_resource_usage"
    coalition = _coalition_id(libc, reader)
    if coalition is None:
        return None, None, (), "proc_pidinfo gave the reader no resource coalition"
    usage, members, check = _scan(libc, coalition, reader)
    for pause in _SCAN_RETRY_PAUSES_S:
        if check is None or usage is None:
            break
        time.sleep(pause)
        usage, members, check = _scan(libc, coalition, reader)
    return coalition, usage, members, check


_Key = tuple[int, int]


@dataclass(frozen=True)
class Sighting:
    """One Linux process as a reading saw it: its parent's pid and its `/proc/<pid>/io` counters by `_IO_FIELDS` order. A ledger keys it by the pid with the start time in clock ticks since boot, which tells a process from a later one that reuses its pid."""

    ppid: int
    counts: tuple[int, int]


class _Ledger:
    """The Linux meter's ledger over one reader's readings of one group (the module docstring says what it credits). `seen` holds the live members' last sightings, `away` the processes it saw that are no longer live members but still exist (a zombie, one this user may no longer read, one that left the group), `withheld` what each live member's later rises still owe for the children it reaped, `credited` what each process it saw has been credited, and `totals` the credited counters, their sums. `update` takes the live members' sightings, `state` to say whether a key's process still exists (its `/proc/<pid>/stat` state letter and parent, None once it is gone), and `ignores_children` to say whether a pid ignores SIGCHLD, so that its children are reaped without adding to its counter."""

    def __init__(self, reader: int, group: int) -> None:
        self.reader = reader
        self.group = group
        self.seen: dict[_Key, Sighting] = {}
        self.away: dict[_Key, Sighting] = {}
        self.withheld: dict[_Key, list[int]] = {}
        self.credited: dict[_Key, list[int]] = {}
        self.totals = [0] * len(_IO_FIELDS)

    def update(
        self,
        live: Mapping[_Key, Sighting],
        state: Callable[[_Key], tuple[str, int] | None],
        ignores_children: Callable[[int], bool],
    ) -> None:
        by_pid = {key[0]: key for key in live}
        for key in [key for key in self.seen if key not in live]:
            self.away[key] = self.seen.pop(key)
        for key in list(self.away):
            if key in live:
                self.seen[key] = self.away.pop(key)
                continue
            now = state(key)
            if now is not None:
                self.away[key] = Sighting(now[1], self.away[key].counts)
                continue
            self._reaped(self.away.pop(key), by_pid, ignores_children)
            del self.credited[key]
        for key, now in live.items():
            before = self.seen.get(key)
            owed = self.withheld.get(key)
            credit = self.credited.setdefault(key, [0] * len(_IO_FIELDS))
            for index in range(len(_IO_FIELDS)):
                rise = max(0, now.counts[index] - (0 if before is None else before.counts[index]))
                if owed is not None:
                    taken = min(rise, owed[index])
                    owed[index] -= taken
                    rise -= taken
                credit[index] += rise
                self.totals[index] += rise
            self.seen[key] = now
        for key in [key for key, owed in self.withheld.items() if key not in live or not any(owed)]:
            del self.withheld[key]

    def _reaped(
        self, last: Sighting, by_pid: Mapping[int, _Key], ignores_children: Callable[[int], bool]
    ) -> None:
        """Withhold a gone process's last-seen counter from its parent's later rises, when that parent is still a live member the ledger saw before, so it is the parent the process had and the one that reaped it, and it does not ignore SIGCHLD."""
        parent = by_pid.get(last.ppid)
        if parent is None or parent not in self.seen or ignores_children(last.ppid):
            return
        owed = self.withheld.setdefault(parent, [0] * len(_IO_FIELDS))
        for index, count in enumerate(last.counts):
            owed[index] += count

    def writes(self, key: _Key) -> int:
        """What the ledger has credited one live member, written less cancelled, which is the member's own share of the totals: a reaped child's writes stay its own rather than its parent's."""
        credit = self.credited[key]
        return credit[0] - credit[1]

    def usage(self, processes: int) -> dict[str, int]:
        return {**dict(zip(_IO_FIELDS, self.totals, strict=True)), "processes": processes}


_LEDGER_LOCK = threading.Lock()
_ledger: _Ledger | None = None


def parse_stat(text: str) -> tuple[str, int, int]:
    """The state letter, parent's pid and start time in clock ticks since boot from a `/proc/<pid>/stat` line, whose second field, the command in parentheses, may hold spaces and parentheses itself."""
    fields = text.rsplit(")", 1)[1].split()
    return fields[0], int(fields[1]), int(fields[19])


def parse_io(text: str) -> tuple[int, int] | None:
    """The `_IO_FIELDS` counters of a `/proc/<pid>/io` text, None when it lacks either."""
    fields = dict(line.split(": ", 1) for line in text.splitlines() if ": " in line)
    try:
        return int(fields["write_bytes"]), int(fields["cancelled_write_bytes"])
    except KeyError, ValueError:
        return None


def _proc_text(pid: int, name: str) -> str | None:
    """`/proc/<pid>/<name>`, None when the process is gone or this user may not read it."""
    try:
        return Path(f"/proc/{pid}/{name}").read_text()
    except OSError:
        return None


# Linux's id for the clock `time.CLOCK_BOOTTIME` names, a name `time` lacks on macOS, whose view pyright checks this module in too.
_CLOCK_BOOTTIME = 7


@functools.cache
def _boot_epoch() -> tuple[float, int]:
    """When the machine booted, in seconds since the epoch, and the clock ticks a second, taken once a process so that a start time reads the same at every reading."""
    return time.time() - time.clock_gettime(_CLOCK_BOOTTIME), os.sysconf("SC_CLK_TCK")


def _start_seconds(ticks: int) -> float:
    booted, per_second = _boot_epoch()
    return booted + ticks / per_second


def _proc_state(key: _Key) -> tuple[str, int] | None:
    """The state letter and parent of the process a ledger key names, None once it is gone or its pid names a later process."""
    text = _proc_text(key[0], "stat")
    if text is None:
        return None
    state, ppid, ticks = parse_stat(text)
    return (state, ppid) if ticks == key[1] else None


def _ignores_children(pid: int) -> bool:
    text = _proc_text(pid, "status") or ""
    ignored = next((line.split()[1] for line in text.splitlines() if line.startswith("SigIgn:")), "0")
    return bool(int(ignored, 16) & _SIGCHLD_BIT)


def _proc_sighting(pid: int) -> tuple[_Key, int, tuple[int, int] | None] | None:
    """A process's ledger key, parent and counters, the counters None when this user may not read them; None when the process is gone."""
    text = _proc_text(pid, "stat")
    if text is None:
        return None
    _, ppid, ticks = parse_stat(text)
    return (pid, ticks), ppid, parse_io(_proc_text(pid, "io") or "")


def _proc_member(pid: int) -> Member | None:
    """A process's record apart from any group: its own counter as `/proc/<pid>/io` gives it, its reaped children's writes included."""
    text = _proc_text(pid, "stat")
    if text is None:
        return None
    _, ppid, ticks = parse_stat(text)
    counts = parse_io(_proc_text(pid, "io") or "")
    return Member(pid, ppid, _start_seconds(ticks), None if counts is None else counts[0] - counts[1])


def _group_directory(pid: int) -> Path | None:
    """The cgroup v2 directory of a process, from the `0::` line of its `/proc/<pid>/cgroup`."""
    for line in (_proc_text(pid, "cgroup") or "").splitlines():
        if line.startswith("0::"):
            return _CGROUP_MOUNT / line[3:].lstrip("/")
    return None


def _read_group(
    reader: int,
) -> tuple[int | None, Mapping[str, int] | None, tuple[Member, ...], str | None]:
    """Read the reader's cgroup: list its processes, read each one's counters, and move the ledger on (the module docstring). The scan runs under the ledger's lock, since a caller may read from several threads, and a scan the ledger took after a later one would credit again what the later one had credited."""
    with _LEDGER_LOCK:
        return _scan_group(reader)


def _scan_group(
    reader: int,
) -> tuple[int | None, Mapping[str, int] | None, tuple[Member, ...], str | None]:
    global _ledger
    directory = _group_directory(reader)
    if directory is None:
        return None, None, (), "the reader is in no cgroup v2 group (its /proc/<pid>/cgroup has no 0:: line)"
    try:
        group = directory.stat().st_ino
        pids = [int(pid) for pid in (directory / "cgroup.procs").read_text().split()]
    except (OSError, ValueError) as error:
        return None, None, (), f"the cgroup {directory} cannot be read ({error})"
    found = [sighting for sighting in map(_proc_sighting, pids) if sighting is not None]
    live = {key: Sighting(ppid, counts) for key, ppid, counts in found if counts is not None}
    if all(key[0] != reader for key, _, _ in found):
        return group, None, (), "the scan did not find the reader in its own cgroup"
    if all(key[0] != reader for key in live):
        return (
            group,
            None,
            (),
            "the reader's /proc/<pid>/io has no write_bytes and cancelled_write_bytes, as on a kernel without task I/O accounting",
        )
    if _ledger is None or (_ledger.reader, _ledger.group) != (reader, group):
        _ledger = _Ledger(reader, group)
    _ledger.update(live, _proc_state, _ignores_children)
    members = tuple(
        Member(key[0], ppid, _start_seconds(key[1]), _ledger.writes(key) if key in live else None)
        for key, ppid, _ in found
    )
    return group, _ledger.usage(len(found)), members, None


def base_disks(device: Path) -> frozenset[Path]:
    """The sysfs directories of the whole disks under a block device's sysfs directory: through each device-mapper or md layer's `slaves`, and from a partition, which holds a `partition` file, to the disk directory above it."""
    slaves = device / "slaves"
    under = sorted(slaves.iterdir()) if slaves.is_dir() else []
    if under:
        return frozenset().union(*(base_disks(path.resolve()) for path in under))
    return frozenset({device.parent if (device / "partition").is_file() else device})


def sectors_written(stat: str) -> int:
    """The sectors written, the seventh field of a `/sys/block/<disk>/stat` line, which counts in 512-byte units whatever the disk's own sector size."""
    return int(stat.split()[6])


def swapped_out(vmstat: str) -> int | None:
    """`pswpout`, the pages swapped out since boot, from `/proc/vmstat`."""
    return next((int(line.split()[1]) for line in vmstat.splitlines() if line.startswith("pswpout ")), None)


def _read_linux_device() -> tuple[int | None, int | None, str | None]:
    written: int | None = None
    note = None
    holder = os.stat(Path(__file__)).st_dev
    entry = Path(f"/sys/dev/block/{os.major(holder)}:{os.minor(holder)}")
    try:
        device = entry.resolve(strict=True)
    except OSError:
        note = f"the filesystem that holds the meter is on device {os.major(holder)}:{os.minor(holder)}, which has no {entry} entry (as on btrfs, ZFS, overlayfs or tmpfs), so the device was not read"
    else:
        try:
            written = _SECTOR_BYTES * sum(
                sectors_written((disk / "stat").read_text()) for disk in base_disks(device)
            )
        except (OSError, ValueError, IndexError) as error:
            note = f"the disks under {device} could not be read ({error}), so the device was not read"
    try:
        pages = swapped_out(Path("/proc/vmstat").read_text())
    except OSError:
        pages = None
    return written, None if pages is None else pages * os.sysconf("SC_PAGE_SIZE"), note


def _walk(node: Mapping[str, Any]) -> Iterator[Mapping[str, Any]]:
    yield node
    for child in node.get("IORegistryEntryChildren", ()):
        yield from _walk(child)


def device_counters(drivers: Sequence[Mapping[str, Any]]) -> tuple[int | None, int | None]:
    """Return the internal SSD's `Bytes (Write)` and the swap volume's `Bytes written to block device` from the block-storage drivers of an `ioreg -a -l` tree (`_IOREG`), each None when the tree lacks it. The SSD is the driver whose media child is BSD `disk0`; the swap volume is the APFS volume under it whose roles include `VM`."""
    for driver in drivers:
        if not any(
            child.get("BSD Name") == _DEVICE_BSD_NAME for child in driver.get("IORegistryEntryChildren", ())
        ):
            continue
        device = (driver.get("Statistics") or {}).get("Bytes (Write)")
        swap = next(
            (
                (node.get("Statistics") or {}).get("Bytes written to block device")
                for node in _walk(driver)
                if node.get("IOObjectClass") == "AppleAPFSVolume" and _SWAP_ROLE in (node.get("Role") or ())
            ),
            None,
        )
        return (
            None if device is None else int(device),
            None if swap is None else int(swap),
        )
    return None, None


def _read_device() -> tuple[int | None, int | None]:
    if sys.platform != "darwin":
        return None, None
    try:
        reply = subprocess.run(_IOREG, capture_output=True, check=True, timeout=_IOREG_TIMEOUT_S)
        drivers = plistlib.loads(reply.stdout) if reply.stdout.strip() else []
    except OSError, subprocess.SubprocessError, ValueError:
        return None, None
    return device_counters(drivers)


def _machine_counters() -> tuple[int | None, int | None, str | None]:
    """The machine's device and swap counters, from `ioreg` on Darwin and sysfs and procfs on Linux, with why the device is None where Linux can tell."""
    if sys.platform.startswith("linux"):
        return _read_linux_device()
    return (*_read_device(), None)


def _read_source(
    reader: int,
) -> tuple[int | None, Mapping[str, int] | None, tuple[Member, ...], str | None]:
    """The platform's reading of the reader's coalition or group, the one place the meter chooses between them."""
    if sys.platform == "darwin":
        return _read_coalition(reader)
    if sys.platform.startswith("linux"):
        return _read_group(reader)
    return None, None, (), f"{sys.platform} has neither a resource coalition nor a cgroup v2 group"


def _lone_member(pid: int) -> Member | None:
    """One process's record, read apart from any scan."""
    if sys.platform.startswith("linux"):
        return _proc_member(pid)
    libc = _libc()
    return None if libc is None else _member(libc, pid)


def read(device: bool = True, named: int | None = None) -> WriteReading:
    """Read the meter: this process's coalition or group, its live members, the named process's own counter when `named` is a pid, and the machine's device and swap counters unless `device` is False. The module docstring says what each field holds and what the reading checks."""
    at, wall, pid = time.monotonic(), time.time(), os.getpid()
    coalition, usage, members, check = _read_source(pid)
    named_member = None
    if named is not None:
        named_member = next((member for member in members if member.pid == named), None)
        if named_member is None:
            named_member = _lone_member(named)
    device_bytes, swap_bytes, device_note = _machine_counters() if device else (None, None, None)
    return WriteReading(
        pid, at, wall, coalition, usage, members, check, named_member, device_bytes, swap_bytes, device_note
    )


def _difference(earlier: int | None, later: int | None) -> int | None:
    return None if earlier is None or later is None else later - earlier


def _pair_failure(earlier: WriteReading, later: WriteReading) -> str | None:
    for reading in (earlier, later):
        if reading.check is not None:
            return reading.check
        if reading.usage is None or reading.coalition is None:
            return "a reading has no coalition counters"
    if earlier.coalition != later.coalition:
        return f"the readings are of two coalitions ({earlier.coalition} and {later.coalition})"
    assert earlier.usage is not None and later.usage is not None
    for name in _IO_FIELDS if _IO_FIELDS[0] in earlier.usage else _RISING_FIELDS:
        if later.usage[name] < earlier.usage[name]:
            return f"the coalition's {name} fell from {earlier.usage[name]} to {later.usage[name]} between the readings"
    return None


def _share(before: Member | None, after: Member | None, since: float) -> int | None:
    """Return what one process wrote between two readings, or None when that cannot be read: it was gone by the later reading, this user cannot read its counter, or it was first seen in the later reading without having started after the earlier one."""
    if after is None or after.logical is None:
        return None
    if before is not None:
        return None if before.logical is None else after.logical - before.logical
    if after.start is not None and after.start >= since:
        return after.logical
    return None


def _descends(member: Member, by_pid: Mapping[int, Member], reader: int) -> bool:
    seen = {member.pid}
    pid = member.ppid
    while pid not in seen:
        if pid == reader:
            return True
        parent = by_pid.get(pid)
        if parent is None:
            return False
        seen.add(pid)
        pid = parent.ppid
    return False


def _sides(earlier: WriteReading, later: WriteReading) -> dict[tuple[int, float | None], str]:
    """Sort every member of both readings into the reader's tree, its ancestors and the outsiders, keyed by `Member.key`. The module docstring gives the rule."""
    reader = earlier.pid
    first = {member.pid: member for member in earlier.members}
    ancestors: set[int] = set()
    walk = first.get(reader)
    while walk is not None and walk.ppid in first and walk.ppid not in ancestors and walk.ppid != reader:
        ancestors.add(walk.ppid)
        walk = first[walk.ppid]
    sides: dict[tuple[int, float | None], str] = {}
    for member in earlier.members:
        if member.pid == reader or _descends(member, first, reader):
            sides[member.key] = _TREE
        else:
            sides[member.key] = _ANCESTOR if member.pid in ancestors else _OUTSIDER
    second = {member.pid: member for member in later.members}
    for member in later.members:
        if member.key in sides:
            continue
        side = _TREE
        seen = {member.pid}
        parent = second.get(member.ppid)
        while parent is not None and parent.pid not in seen:
            known = sides.get(parent.key)
            if known is not None:
                side = _TREE if known == _TREE else _OUTSIDER
                break
            seen.add(parent.pid)
            parent = second.get(parent.ppid)
        sides[member.key] = side
    return sides


def delta(earlier: WriteReading, later: WriteReading) -> WriteDelta:
    """Return the bytes written between two readings, `earlier` taken first, with the basis the figure rests on. The module docstring says how each basis is reached and what each field means."""
    device_bytes = _difference(earlier.device, later.device)
    swap_bytes = _difference(earlier.swap, later.swap)
    device_note = later.device_note or earlier.device_note
    seconds = later.at - earlier.at
    failure = _pair_failure(earlier, later)
    if failure is not None:
        warning = f"write meter: {failure}, so the figure is the device's, machine-wide"
        if device_bytes is None:
            warning += ", and the device was not read"
        return WriteDelta(
            "device",
            device_bytes,
            None,
            None,
            None,
            None,
            device_bytes,
            swap_bytes,
            seconds,
            warning,
            device_note,
        )
    first = {member.key: member for member in earlier.members}
    second = {member.key: member for member in later.members}
    named_bytes = None
    named_key = None
    if later.named is not None:
        before = earlier.named if earlier.named is not None and earlier.named.key == later.named.key else None
        named_bytes = _share(before or first.get(later.named.key), later.named, earlier.wall)
        if named_bytes is not None:
            named_key = later.named.key
    sides = _sides(earlier, later)
    outsiders_bytes = 0
    outsiders_unread = 0
    shared = False
    for key, side in sides.items():
        if side != _OUTSIDER or key == named_key:
            continue
        shared = True
        share = _share(first.get(key), second.get(key), earlier.wall)
        if share is None:
            outsiders_unread += 1
        else:
            outsiders_bytes += share
    written = _difference(earlier.logical, later.logical)
    diskio_bytes = _difference(earlier.diskio, later.diskio)
    assert written is not None
    written -= outsiders_bytes
    if named_key is not None and named_key in sides:
        assert named_bytes is not None
        written -= named_bytes
    if later.usage is not None and _IO_FIELDS[0] in later.usage:
        # A truncation or delete charges the pages it drops to the process that drops them, so a window that deletes what an earlier one wrote can come out below zero.
        written = max(0, written)
    return WriteDelta(
        "shared" if shared else "own",
        written,
        diskio_bytes,
        outsiders_bytes,
        outsiders_unread,
        named_bytes,
        device_bytes,
        swap_bytes,
        seconds,
        None,
        device_note,
    )


def reaped_bytes(usage: resource.struct_rusage | None) -> int | None:
    """The bytes a reaped child and every descendant it reaped wrote, from the rusage `os.wait4` gave for it: `ru_oublock` in 512-byte units on Linux, where the kernel keeps it as each process's `write_bytes` (the counter the ledger reads) over 512, summed over its threads and the children it reaped. None for no rusage, on a Linux kernel without task I/O accounting (`_task_io_accounted`), where `ru_oublock` is always 0, and on every other platform: Darwin's `ru_oublock` counts block operations, not bytes."""
    if usage is None or not sys.platform.startswith("linux") or not _task_io_accounted():
        return None
    return int(usage.ru_oublock) * _SECTOR_BYTES


def _task_io_accounted() -> bool:
    """Whether this kernel keeps per-task I/O counters, which `ru_oublock` comes from on Linux: this process's `/proc/<pid>/io` has `write_bytes` and `cancelled_write_bytes`."""
    return parse_io(_proc_text(os.getpid(), "io") or "") is not None


FigureBasis = Literal["reaped", "own", "shared"]


@dataclass(frozen=True)
class WriteFigure:
    """What one check invocation wrote over its tally (`Tally.figure`). `basis` is `reaped` on Linux and the coalition delta's `own` or `shared` on Darwin (the module docstring says what each means), None when there is no figure. `bytes` is the figure, None when the tally could not read one. `outsiders_bytes` and `outsiders_unread` are the delta's in the shared basis and None in every other. `warning` says why there is no figure, None otherwise."""

    basis: FigureBasis | None
    bytes: int | None
    outsiders_bytes: int | None = None
    outsiders_unread: int | None = None
    warning: str | None = None


def _tree_blocks() -> int:
    """`ru_oublock` of this process's threads plus that of every child it has reaped, with their reaped descendants."""
    return (
        resource.getrusage(resource.RUSAGE_SELF).ru_oublock
        + resource.getrusage(resource.RUSAGE_CHILDREN).ru_oublock
    )


class Tally:
    """The writes of this process and of the children it reaps from the tally's creation to its `figure`, for a check line. The module docstring says what each platform's figure counts. Creating one and reading it never raises: a failure gives a figure with no bytes and a warning, so a reading that fails never fails the check it measures."""

    def __init__(self) -> None:
        self._blocks: int | None = None
        self._reading: WriteReading | None = None
        self._warning: str | None = None
        try:
            if sys.platform.startswith("linux"):
                if not _task_io_accounted():
                    self._warning = "write meter: this process's /proc/<pid>/io has no write_bytes and cancelled_write_bytes, as on a kernel without task I/O accounting, so the check has no written figure"
                else:
                    self._blocks = _tree_blocks()
            elif sys.platform == "darwin":
                self._reading = read(device=False)
            else:
                self._warning = f"write meter: {sys.platform} has neither a resource coalition nor a cgroup v2 group, so the check has no written figure"
        except Exception as exc:
            self._warning = (
                f"write meter: the tally's first reading raised {exc!r}, so the check has no written figure"
            )

    def figure(self) -> WriteFigure:
        """What was written since the tally began: on Linux the rise of `_tree_blocks` in bytes, in the `reaped` basis; on Darwin the coalition's delta (`delta`) between the tally's reading and one taken now, both without the device, in its `own` or `shared` basis, with no bytes when it falls to the device basis."""
        if self._warning is not None:
            return WriteFigure(None, None, warning=self._warning)
        try:
            if self._blocks is not None:
                return WriteFigure("reaped", (_tree_blocks() - self._blocks) * _SECTOR_BYTES)
            assert self._reading is not None
            change = delta(self._reading, read(device=False))
        except Exception as exc:
            return WriteFigure(
                None,
                None,
                warning=f"write meter: the tally's last reading raised {exc!r}, so the check has no written figure",
            )
        if change.basis == "device":
            failure = (change.warning or "write meter: the window fell to the device basis").partition(
                ", so the figure is the device's"
            )[0]
            return WriteFigure(None, None, warning=f"{failure}, so the check has no written figure")
        shared = change.basis == "shared"
        return WriteFigure(
            "shared" if shared else "own",
            change.bytes,
            change.outsiders_bytes if shared else None,
            change.outsiders_unread if shared else None,
        )
