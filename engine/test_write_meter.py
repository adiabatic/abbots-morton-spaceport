"""Tests for the write meter in `engine/tools/write_meter.py`.

Most tests build readings by hand: a coalition's counters, its members with their parents, start times and own writes, and the machine's counters, so the bases, the outsider arithmetic, the named process and the fallback to the device run on any platform. The self-check, the `ioreg` tree, the Linux ledger, the procfs lines and the sysfs disk walk are tested through their pure functions. One test, on Darwin only, writes a mebibyte in a child and reads it back from this process's coalition, which checks the private struct's layout on the machine that runs it, and its Linux twin reads the mebibyte back from this process's cgroup. On Linux two more read a process tree's writes back from the rusage of its reap (`reaped_bytes`) and from a tally (`Tally`), and a Darwin test reads a tree's writes back from a tally there; the Linux live tests skip when the test's directory is on tmpfs, where the kernel counts no writes.
"""

import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.tools import write_meter
from engine.tools.write_meter import Member, WriteReading

READER = 100
EARLIER_WALL = 1000.0
BEFORE = 990.0
AFTER = 1000.5


def usage(
    logical: int, *, diskio: int = 0, started: int = 1, exited: int = 0, **fields: int
) -> dict[str, int]:
    values: dict[str, int] = dict.fromkeys(write_meter._COALITION_FIELDS, 0)
    values |= {"tasks_started": started, "tasks_exited": exited, "byteswritten": diskio}
    values |= {"logical_deferred_writes": logical, **fields}
    return values


def reading(
    members: list[Member],
    logical: int,
    *,
    diskio: int = 0,
    later: bool = False,
    check: str | None = None,
    coalition: int = 7,
    named: Member | None = None,
    device: int | None = None,
    swap: int | None = None,
    **fields: int,
) -> WriteReading:
    return WriteReading(
        pid=READER,
        at=12.5 if later else 10.0,
        wall=EARLIER_WALL + 2.5 if later else EARLIER_WALL,
        coalition=coalition,
        usage=usage(logical, diskio=diskio, **fields),
        members=tuple(members),
        check=check,
        named=named,
        device=device,
        swap=swap,
    )


SHELL = Member(90, 1, BEFORE, 0)
DRIVER = Member(READER, 90, BEFORE, 0)


def test_the_coalitions_logical_writes_are_immediate_deferred_and_metadata_less_invalidated():
    counters = usage(
        400, logical_immediate_writes=30, logical_metadata_writes=20, logical_invalidated_writes=50, diskio=9
    )
    one = WriteReading(READER, 0.0, EARLIER_WALL, 7, counters, (), None, None, None, None)
    assert (one.logical, one.diskio) == (400, 9)


def test_the_own_basis_is_the_whole_coalitions_delta_with_the_machines_beside_it():
    """With every member the reader, an ancestor or a descendant, the figure is the coalition's logical delta, the ancestors' writes and a new child's included, with the device and swap deltas beside it and neither netted."""
    child = Member(101, READER, AFTER, 0)
    earlier = reading([SHELL, DRIVER], 1_000, diskio=500, device=10_000, swap=4_000)
    later = reading(
        [Member(90, 1, BEFORE, 300), Member(READER, 90, BEFORE, 200), child],
        9_000,
        diskio=6_500,
        later=True,
        device=90_000,
        swap=4_000,
    )
    window = write_meter.delta(earlier, later)
    assert window == write_meter.WriteDelta(
        basis="own",
        bytes=8_000,
        diskio_bytes=6_000,
        outsiders_bytes=0,
        outsiders_unread=0,
        named_bytes=None,
        device_bytes=80_000,
        swap_bytes=0,
        seconds=2.5,
        warning=None,
    )


def test_the_shared_basis_subtracts_each_outsiders_window_and_counts_the_ones_it_cannot_read():
    """An outsider alive at both readings comes off at its delta and one that started after the earlier reading at its whole counter. One gone by the later reading, one this user cannot read and one first seen later that started before the earlier reading stay in the figure, which is then an upper bound, and are counted as unread."""
    tab = Member(200, 1, BEFORE, 1_000)
    gone = Member(201, 1, BEFORE, 50)
    login = Member(202, 1, None, None)
    raced = Member(203, 200, BEFORE + 1, 70)
    earlier = reading([SHELL, DRIVER, tab, gone, login], 10_000)
    later = reading(
        [SHELL, DRIVER, Member(200, 1, BEFORE, 1_400), login, Member(210, 200, AFTER, 250), raced],
        12_000,
        later=True,
    )
    window = write_meter.delta(earlier, later)
    assert window.basis == "shared"
    assert window.outsiders_bytes == 400 + 250
    assert window.outsiders_unread == 3
    assert window.bytes == 2_000 - 650


def test_a_new_member_takes_its_nearest_known_parents_side():
    """A new descendant of the reader is its own, a new child of an ancestor or of an outsider is an outsider, and an orphan whose parent is no member counts as the reader's, which keeps the bound an upper one."""
    tab = Member(200, 1, BEFORE, 0)
    earlier = reading([SHELL, DRIVER, tab], 0)
    step = Member(101, READER, AFTER, 10)
    worker = Member(102, 101, AFTER, 20)
    sibling = Member(103, 90, AFTER, 40)
    tabs_child = Member(104, 200, AFTER, 80)
    orphan = Member(105, 1, AFTER, 160)
    later = reading([SHELL, DRIVER, tab, step, worker, sibling, tabs_child, orphan], 310, later=True)
    sides = write_meter._sides(earlier, later)
    assert {member.pid: sides[member.key] for member in later.members} == {
        90: "ancestor",
        READER: "tree",
        200: "outsider",
        101: "tree",
        102: "tree",
        103: "outsider",
        104: "outsider",
        105: "tree",
    }
    window = write_meter.delta(earlier, later)
    assert (window.basis, window.outsiders_bytes, window.bytes) == ("shared", 120, 190)


def test_a_reused_pid_is_a_new_process():
    """A pid whose start time differs between the readings is a different process, so an outsider's exit and a new process on its pid are not read as one counter that fell."""
    earlier = reading([SHELL, DRIVER, Member(200, 1, BEFORE, 5_000)], 5_000)
    later = reading([SHELL, DRIVER, Member(200, 90, AFTER, 30)], 5_100, later=True)
    window = write_meter.delta(earlier, later)
    assert (window.outsiders_bytes, window.outsiders_unread, window.bytes) == (30, 1, 70)


@pytest.mark.parametrize(
    ("where", "named_before", "named_after", "basis", "bytes_"),
    [
        ("the pass's child", Member(150, READER, BEFORE, 100), Member(150, READER, BEFORE, 700), "own", 400),
        ("an orphan in the coalition", Member(150, 1, BEFORE, 100), Member(150, 1, BEFORE, 700), "own", 400),
        ("outside the coalition", Member(150, 1, BEFORE, 100), Member(150, 1, BEFORE, 700), "own", 1_000),
    ],
)
def test_the_named_process_is_reported_apart_wherever_it_sits(
    where, named_before, named_after, basis, bytes_
):
    """The named process's writes over the window are reported apart and never as an outsider's; a member's come out of the figure, and a process outside the coalition leaves the figure as it is."""
    inside = where != "outside the coalition"
    earlier = reading([SHELL, DRIVER, named_before] if inside else [SHELL, DRIVER], 1_000, named=named_before)
    later = reading(
        [SHELL, DRIVER, named_after] if inside else [SHELL, DRIVER], 2_000, later=True, named=named_after
    )
    window = write_meter.delta(earlier, later)
    assert (window.basis, window.named_bytes, window.bytes, window.outsiders_bytes) == (basis, 600, bytes_, 0)


def test_a_named_process_that_restarted_in_the_window_reports_its_whole_counter():
    """When the later reading names a server the pass started after the earlier one, its whole counter is its window; the server it replaced is classified like any other member."""
    old = Member(150, 1, BEFORE, 100)
    new = Member(160, READER, AFTER, 250)
    earlier = reading([SHELL, DRIVER, old], 1_000, named=old)
    later = reading([SHELL, DRIVER, new], 2_000, later=True, named=new)
    window = write_meter.delta(earlier, later)
    assert (window.basis, window.named_bytes, window.outsiders_unread, window.bytes) == (
        "shared",
        250,
        1,
        750,
    )


def test_a_named_process_gone_by_the_later_reading_is_classified_like_any_other():
    server = Member(150, 1, BEFORE, 100)
    earlier = reading([SHELL, DRIVER, server], 1_000, named=server)
    later = reading([SHELL, DRIVER], 2_000, later=True)
    window = write_meter.delta(earlier, later)
    assert (window.basis, window.named_bytes, window.outsiders_unread, window.bytes) == (
        "shared",
        None,
        1,
        1_000,
    )


@pytest.mark.parametrize(
    ("earlier_kwargs", "later_kwargs", "reason"),
    [
        ({"check": "the scan did not find the reader in its own coalition"}, {}, "did not find the reader"),
        (
            {},
            {"check": "tasks_started less tasks_exited puts 3 tasks in the coalition, but the scan found 2"},
            "found 2",
        ),
        ({}, {"coalition": 8}, "two coalitions (7 and 8)"),
        ({"diskio": 50}, {"diskio": 40}, "byteswritten fell from 50 to 40 between the readings"),
    ],
)
def test_a_reading_that_fails_its_check_falls_back_to_the_device_with_a_warning(
    earlier_kwargs, later_kwargs, reason
):
    earlier = reading([SHELL, DRIVER], 1_000, device=10_000, swap=0, **earlier_kwargs)
    later = reading([SHELL, DRIVER], 2_000, later=True, device=70_000, swap=16_384, **later_kwargs)
    window = write_meter.delta(earlier, later)
    assert (window.basis, window.bytes, window.device_bytes, window.swap_bytes) == (
        "device",
        60_000,
        60_000,
        16_384,
    )
    assert (window.diskio_bytes, window.outsiders_bytes, window.outsiders_unread, window.named_bytes) == (
        None,
    ) * 4
    assert window.warning is not None and reason in window.warning and "machine-wide" in window.warning


def test_without_a_coalition_or_a_device_reading_the_figure_is_none_and_says_so():
    """What `read()` returns where the platform has no coalition and the poll skipped the device."""
    blank = WriteReading(
        READER, 0.0, EARLIER_WALL, None, None, (), "linux has no resource coalition", None, None, None
    )
    window = write_meter.delta(blank, blank)
    assert (window.basis, window.bytes) == ("device", None)
    assert window.warning is not None
    assert "linux has no resource coalition" in window.warning and "the device was not read" in window.warning


class TestTheSelfCheck:
    """`self_check` over counters read either side of a scan. The scan's count must lie within what the task counters allow over it, less the pids it found exiting, no field the figure rests on may fall, the reader must be among the members, and the members' own writes must fit in the coalition's."""

    MEMBERS = (Member(READER, 90, BEFORE, 300), Member(90, 1, BEFORE, None))

    def test_a_quiet_scan_must_find_exactly_the_live_task_count(self):
        counters = usage(1_000, started=9, exited=7)
        assert write_meter.self_check(counters, counters, 2, 0, self.MEMBERS, READER) is None
        failure = write_meter.self_check(counters, counters, 3, 0, self.MEMBERS, READER)
        assert (
            failure == "tasks_started less tasks_exited puts 2 tasks in the coalition, but the scan found 3"
        )

    def test_a_member_whose_pid_stopped_answering_as_it_exits_may_be_missing(self):
        """A process tearing down its memory still counts as the coalition's after its pid stops answering, so each exiting pid the scan listed lowers the count it must reach, and never raises the count it may reach."""
        counters = usage(1_000, started=10, exited=7)
        assert write_meter.self_check(counters, counters, 2, 1, self.MEMBERS, READER) is None
        failure = write_meter.self_check(counters, counters, 1, 1, self.MEMBERS, READER)
        assert failure == (
            "tasks_started less tasks_exited puts 3 tasks in the coalition, but the scan found 1, and could not place 1 exiting pid"
        )
        assert write_meter.self_check(counters, counters, 4, 2, self.MEMBERS, READER) is not None

    def test_tasks_that_start_or_exit_during_the_scan_widen_what_it_may_find(self):
        before = usage(1_000, started=9, exited=7)
        after = usage(1_000, started=10, exited=8)
        assert [
            write_meter.self_check(before, after, found, 0, self.MEMBERS, READER) is None
            for found in (0, 1, 2, 3, 4)
        ] == [
            False,
            True,
            True,
            True,
            False,
        ]

    def test_a_field_the_figure_rests_on_that_falls_within_the_reading_fails_it(self):
        """`cpu_time`, which can fall by microseconds as a task exits and which the figure does not read, may fall."""
        failure = write_meter.self_check(
            usage(1_000, started=2, diskio=50, cpu_time=50),
            usage(1_000, started=2, diskio=49, cpu_time=49),
            2,
            0,
            self.MEMBERS,
            READER,
        )
        assert failure == "the coalition's byteswritten fell from 50 to 49 within one reading"
        assert (
            write_meter.self_check(
                usage(1_000, started=2, cpu_time=50),
                usage(1_000, started=2, cpu_time=49),
                2,
                0,
                self.MEMBERS,
                READER,
            )
            is None
        )

    def test_the_reader_must_be_among_the_members(self):
        counters = usage(1_000, started=2)
        failure = write_meter.self_check(counters, counters, 2, 0, (Member(90, 1, BEFORE, 0),) * 2, READER)
        assert failure == "the scan did not find the reader in its own coalition"

    def test_the_members_own_writes_must_fit_in_the_coalitions(self):
        counters = usage(299, started=2)
        failure = write_meter.self_check(counters, counters, 2, 0, self.MEMBERS, READER)
        assert failure == "the members' own logical writes (300 B) exceed the coalition's (299 B)"


def test_the_device_counters_come_from_the_driver_above_disk0_and_its_vm_volume():
    """The first driver in the tree holds no disk, the external disk's volumes carry a `VM` role too, and only the driver whose media child is `disk0` and the `VM` volume under it count."""

    def volume(name: str, role: str, written: int) -> dict:
        return {
            "IOObjectClass": "AppleAPFSVolume",
            "BSD Name": name,
            "Role": [role],
            "Statistics": {"Bytes written to block device": written},
        }

    def driver(disk: str | None, written: int, volumes: list[dict]) -> dict:
        media = {
            "IOObjectClass": "IOMedia",
            "IORegistryEntryChildren": [{"IORegistryEntryChildren": volumes}],
        }
        if disk is not None:
            media["BSD Name"] = disk
        return {"Statistics": {"Bytes (Write)": written}, "IORegistryEntryChildren": [media]}

    tree = [
        driver(None, 0, []),
        driver("disk4", 555, [volume("disk5s6", "VM", 777)]),
        driver("disk0", 18_000, [volume("disk3s5", "Data", 17_000), volume("disk3s6", "VM", 1_280)]),
    ]
    assert write_meter.device_counters(tree) == (18_000, 1_280)
    assert write_meter.device_counters(tree[:2]) == (None, None)


@pytest.mark.skipif(sys.platform != "darwin", reason="the resource coalition is Darwin's")
def test_a_childs_mebibyte_reads_back_from_the_coalition(tmp_path):
    """A child writes 1 MiB and exits, and the coalition's figure over the window holds it. The window's two readings pass their self-check, so the private struct's layout holds on this machine: a misread layout fails every reading, and the window is measured again up to `attempts` times, so a scan that the processes around the suite upset passes on another try. The figure lies between the bytes written and those plus what this process's ancestors and any outsider that started or exited inside the window, such as another xdist worker's child, wrote meanwhile, which `slack` bounds. A window beside an outsider's writes can read below the child's own (958,464 B of 1 MiB beside 7.4 MB of another worker's writes), so the window is also measured again until no outsider wrote in it, and a window that never gets quiet is held only to the child's bytes less what the outsiders wrote."""
    slack = 64_000_000
    attempts = 20
    target = tmp_path / "mebibyte.bin"
    writer = "import os, sys\nfd = os.open(sys.argv[1], os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)\nos.write(fd, os.urandom(1 << 20))\nos.close(fd)"

    def measure() -> tuple[WriteReading, WriteReading]:
        before = write_meter.read(device=False)
        subprocess.run([sys.executable, "-c", writer, str(target)], check=True)
        return before, write_meter.read(device=False)

    def quiet(pair: tuple[WriteReading, WriteReading]) -> bool:
        early, late = pair
        return (early.check, late.check) == (None, None) and not write_meter.delta(
            early, late
        ).outsiders_bytes

    windows = [measure()]
    while len(windows) < attempts and not quiet(windows[-1]):
        windows.append(measure())
    checked = [pair for pair in windows if (pair[0].check, pair[1].check) == (None, None)]
    assert checked, [(early.check, late.check) for early, late in windows]
    before, after = checked[-1]
    window = write_meter.delta(before, after)
    assert window.basis in ("own", "shared"), window.warning
    floor = (1 << 20) - (window.outsiders_bytes or 0)
    assert window.bytes is not None and floor <= window.bytes < (1 << 20) + slack
    assert window.diskio_bytes is not None and window.diskio_bytes >= 0


class TestTheLinuxLedger:
    """`_Ledger.update` over hand-made sightings: each key is a pid with its start in clock ticks, each sighting a parent and the `write_bytes` and `cancelled_write_bytes` counters, `state` says which absent keys still exist, and the totals are what the ledger has credited."""

    PARENT = (200, 5)
    CHILD = (201, 9)

    @staticmethod
    def seen(ppid: int, written: int, cancelled: int = 0) -> write_meter.Sighting:
        return write_meter.Sighting(ppid, (written, cancelled))

    @staticmethod
    def update(ledger, live, absent=None, ignoring=()):
        absent = absent or {}
        ledger.update(live, lambda key: absent.get(key), lambda pid: pid in ignoring)
        return tuple(ledger.totals)

    def test_the_first_reading_credits_each_members_whole_counter_and_later_ones_its_rise(self):
        ledger = write_meter._Ledger(200, 7)
        assert self.update(ledger, {self.PARENT: self.seen(1, 300, 10)}) == (300, 10)
        assert self.update(ledger, {self.PARENT: self.seen(1, 350, 10)}) == (350, 10)
        assert ledger.writes(self.PARENT) == 340
        assert ledger.usage(1) == {"write_bytes": 350, "cancelled_write_bytes": 10, "processes": 1}

    def test_a_child_its_parent_reaps_counts_once_and_its_last_writes_count_through_the_parent(self):
        """The child was credited 100 B at its sighting; the parent's counter then rises by its own 20 B and the child's final 130 B, and 100 B of that rise are withheld."""
        ledger = write_meter._Ledger(200, 7)
        self.update(ledger, {self.PARENT: self.seen(1, 0), self.CHILD: self.seen(200, 100)})
        assert self.update(ledger, {self.PARENT: self.seen(1, 150)}) == (150, 0)
        assert ledger.writes(self.PARENT) == 50

    def test_a_zombie_keeps_its_credit_until_it_is_reaped_and_a_reap_the_scan_missed_is_owed_later(self):
        ledger = write_meter._Ledger(200, 7)
        self.update(ledger, {self.PARENT: self.seen(1, 0), self.CHILD: self.seen(200, 100)})
        assert self.update(ledger, {self.PARENT: self.seen(1, 0)}, {self.CHILD: ("Z", 200)}) == (100, 0)
        assert self.update(ledger, {self.PARENT: self.seen(1, 60)}) == (100, 0)
        assert ledger.withheld == {self.PARENT: [40, 0]}
        assert self.update(ledger, {self.PARENT: self.seen(1, 140)}) == (140, 0)
        assert ledger.withheld == {}

    def test_a_process_reaped_outside_the_group_keeps_what_it_was_credited_and_loses_its_tail(self):
        """An orphan, whose parent is no member, and a child of a parent that ignores SIGCHLD add nothing to any member's counter, so nothing is withheld."""
        ledger = write_meter._Ledger(200, 7)
        orphan = (300, 2)
        self.update(
            ledger, {self.PARENT: self.seen(1, 0), self.CHILD: self.seen(200, 100), orphan: self.seen(1, 40)}
        )
        assert self.update(ledger, {self.PARENT: self.seen(1, 5)}, ignoring={200}) == (145, 0)
        assert ledger.withheld == {}

    def test_what_a_gone_parent_still_owed_is_dropped_and_a_reused_pid_is_a_new_process(self):
        ledger = write_meter._Ledger(200, 7)
        self.update(ledger, {self.PARENT: self.seen(1, 0), self.CHILD: self.seen(200, 100)})
        self.update(ledger, {self.PARENT: self.seen(1, 0)})
        assert ledger.withheld == {self.PARENT: [100, 0]}
        assert self.update(ledger, {(200, 77): self.seen(1, 30)}) == (130, 0)
        assert ledger.withheld == {}

    def test_a_member_that_is_no_longer_listed_but_still_exists_withholds_nothing_until_it_is_gone(self):
        """A process that moved out of the group, or that this user may no longer read, is not a reaped child yet."""
        ledger = write_meter._Ledger(200, 7)
        self.update(ledger, {self.PARENT: self.seen(1, 0), self.CHILD: self.seen(200, 100)})
        assert self.update(ledger, {self.PARENT: self.seen(1, 10)}, {self.CHILD: ("S", 200)}) == (110, 0)
        assert ledger.withheld == {}
        assert self.update(ledger, {self.PARENT: self.seen(1, 10), self.CHILD: self.seen(200, 120)}) == (
            130,
            0,
        )


def test_the_proc_files_parse_with_a_command_that_holds_spaces_and_parentheses():
    line = "4242 (a (b) c) S 4000 4242 4000 0 -1 4194560 10 0 0 0 1 2 0 0 20 0 3 0 777 1000 50 18446744073709551615"
    assert write_meter.parse_stat(line) == ("S", 4000, 777)
    io = "rchar: 9\nwchar: 9\nsyscr: 1\nsyscw: 1\nread_bytes: 0\nwrite_bytes: 8192\ncancelled_write_bytes: 4096\n"
    assert write_meter.parse_io(io) == (8192, 4096)
    assert write_meter.parse_io("rchar: 9\n") is None


def test_a_linux_reading_figures_the_ledgers_written_less_cancelled_and_no_diskio():
    counters = {"write_bytes": 9_000, "cancelled_write_bytes": 1_000, "processes": 2}
    one = WriteReading(READER, 0.0, EARLIER_WALL, 7, counters, (), None, None, None, None)
    assert (one.logical, one.diskio) == (8_000, None)
    earlier = WriteReading(READER, 0.0, EARLIER_WALL, 7, counters, (DRIVER,), None, None, None, None)
    fallen = counters | {"cancelled_write_bytes": 900}
    later = WriteReading(READER, 1.0, EARLIER_WALL + 1, 7, fallen, (DRIVER,), None, None, None, None)
    window = write_meter.delta(earlier, later)
    assert window.basis == "device"
    assert window.warning is not None and "cancelled_write_bytes fell from 1000 to 900" in window.warning


def test_the_disks_under_a_filesystem_are_found_through_its_mapper_layers_and_partition(tmp_path):
    """A sysfs tree like this machine's: a volume on an encrypted mapping on a disk's third partition."""
    devices = tmp_path / "devices"
    disk = devices / "pci" / "nvme0n1"
    partition = disk / "nvme0n1p3"
    partition.mkdir(parents=True)
    (partition / "partition").write_text("3\n")
    crypt = devices / "virtual" / "dm-0"
    volume = devices / "virtual" / "dm-1"
    for mapped, under in ((crypt, partition), (volume, crypt)):
        (mapped / "slaves").mkdir(parents=True)
        (mapped / "slaves" / under.name).symlink_to(under)
    plain = devices / "virtual" / "loop0"
    plain.mkdir()
    assert write_meter.base_disks(volume) == {disk}
    assert write_meter.base_disks(partition) == {disk}
    assert write_meter.base_disks(plain) == {plain}
    assert write_meter.sectors_written("  100 2 300 4 500 6 7000 8 0 9 10 0 0 0 0 0 0\n") == 7000
    assert write_meter.swapped_out("pswpin 5\npswpout 12\npgfault 3\n") == 12
    assert write_meter.swapped_out("pswpin 5\n") is None


def test_on_a_platform_with_neither_source_a_reading_says_so(monkeypatch):
    monkeypatch.setattr(write_meter.sys, "platform", "freebsd14")
    found = write_meter.read(device=False)
    assert (
        found.usage is None
        and found.check == "freebsd14 has neither a resource coalition nor a cgroup v2 group"
    )


def _filesystem_type(path: Path) -> str | None:
    """The type of the filesystem `path` lies on, from the longest mount point over it in `/proc/self/mountinfo`."""
    best: tuple[int, str] | None = None
    for line in Path("/proc/self/mountinfo").read_text().splitlines():
        fields, _, rest = line.partition(" - ")
        point = fields.split()[4]
        if str(path).startswith(point.rstrip("/") + "/") or str(path) == point:
            if best is None or len(point) > best[0]:
                best = (len(point), rest.split()[0])
    return None if best is None else best[1]


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="the cgroup ledger is Linux's")
def test_a_childs_mebibyte_reads_back_from_the_cgroup(tmp_path):
    """A child writes 1 MiB and exits, and this process reaps it, so the ledger credits it through this process's counter. The figure lies between the bytes written less what outsiders wrote over the window and the bytes plus `slack`. The kernel counts no page of tmpfs as written, so the test skips where the test's own directory is on tmpfs."""
    if _filesystem_type(tmp_path) == "tmpfs":
        pytest.skip("tmp_path is on tmpfs, whose pages the kernel never counts as written")
    slack = 64_000_000
    writer = "import os, sys\nfd = os.open(sys.argv[1], os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)\nos.write(fd, os.urandom(1 << 20))\nos.close(fd)"
    before = write_meter.read(device=False)
    subprocess.run([sys.executable, "-c", writer, str(tmp_path / "mebibyte.bin")], check=True)
    after = write_meter.read(device=False)
    assert (before.check, after.check) == (None, None)
    window = write_meter.delta(before, after)
    assert window.basis in ("own", "shared"), window.warning
    floor = (1 << 20) - (window.outsiders_bytes or 0)
    assert window.bytes is not None and floor <= window.bytes < (1 << 20) + slack
    assert window.diskio_bytes is None


def test_a_linux_window_whose_deletes_outweigh_its_writes_reads_zero_and_not_below():
    """A member that deletes dirty pages another window wrote is charged their `cancelled_write_bytes`, so the ledger's written less cancelled can fall over a window; the window reads 0."""
    earlier = WriteReading(
        READER,
        0.0,
        EARLIER_WALL,
        7,
        {"write_bytes": 9_000, "cancelled_write_bytes": 0, "processes": 1},
        (DRIVER,),
        None,
        None,
        None,
        None,
    )
    later = WriteReading(
        READER,
        1.0,
        EARLIER_WALL + 1,
        7,
        {"write_bytes": 9_500, "cancelled_write_bytes": 8_000, "processes": 1},
        (DRIVER,),
        None,
        None,
        None,
        None,
    )
    window = write_meter.delta(earlier, later)
    assert (window.basis, window.bytes) == ("own", 0)


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="the cgroup ledger is Linux's")
def test_a_linux_scan_runs_under_the_ledgers_lock(monkeypatch):
    """Readings from two threads apply their scans to the ledger in the order they took them, so none credits again what a later one credited."""
    held: list[bool] = []
    sighting = write_meter._proc_sighting

    def watched(pid: int):
        held.append(write_meter._LEDGER_LOCK.locked())
        return sighting(pid)

    monkeypatch.setattr(write_meter, "_proc_sighting", watched)
    assert write_meter.read(device=False).check is None
    assert held and all(held)


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="the sysfs walk is Linux's")
def test_a_filesystem_with_no_block_device_entry_gives_no_device_and_says_why(monkeypatch):
    """btrfs, ZFS, overlayfs and tmpfs give a device number that /sys/dev/block does not list."""
    real = write_meter.os.stat

    def stat(path, *args, **kwargs):
        found = real(path, *args, **kwargs)
        if Path(path) == Path(write_meter.__file__):
            return SimpleNamespace(st_dev=os.makedev(0, 999_999))
        return found

    monkeypatch.setattr(write_meter.os, "stat", stat)
    device, _swap, note = write_meter._read_linux_device()
    assert device is None and note is not None and "0:999999" in note and "has no" in note
    blank = WriteReading(READER, 0.0, EARLIER_WALL, None, None, (), "x", None, None, None, note)
    assert write_meter.delta(blank, blank).device_note == note


# A child writes 10 MiB to a file and then starts its own child, which writes 5 MiB to another, each file removed once written. The kernel counts a page's `write_bytes` as it turns dirty, so a file removed before writeback still counts, and the test writes almost nothing to the disk.
_TREE_BYTES = 15 << 20
_INNER = "import os, sys\nfd = os.open(sys.argv[1], os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)\nos.write(fd, os.urandom(5 << 20))\nos.close(fd)\nos.unlink(sys.argv[1])"
_OUTER = f"import os, subprocess, sys\nfd = os.open(sys.argv[1], os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)\nos.write(fd, os.urandom(10 << 20))\nos.close(fd)\nos.unlink(sys.argv[1])\nsubprocess.run([sys.executable, '-c', {_INNER!r}, sys.argv[1] + '.inner'], check=True)"


def _skip_on_tmpfs(path: Path) -> None:
    if _filesystem_type(path) == "tmpfs":
        pytest.skip("tmp_path is on tmpfs, whose pages the kernel never counts as written")


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="ru_oublock counts bytes on Linux only")
def test_a_reaped_childs_writes_and_its_own_childs_read_back_from_the_reap(tmp_path):
    """The rusage `os.wait4` gives for a child holds its writes and those of the child it reaped, so `reaped_bytes` reads the 15 MiB the two wrote, with no scan, within `slack` for what the interpreters wrote besides."""
    _skip_on_tmpfs(tmp_path)
    slack = 4 << 20
    proc = subprocess.Popen([sys.executable, "-c", _OUTER, str(tmp_path / "tree.bin")])
    _, status, usage = os.wait4(proc.pid, 0)
    proc.returncode = os.waitstatus_to_exitcode(status)
    assert proc.returncode == 0
    written = write_meter.reaped_bytes(usage)
    assert written is not None and _TREE_BYTES <= written < _TREE_BYTES + slack


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="the tally's reaped basis is Linux's")
def test_a_linux_tally_reads_what_the_children_this_process_reaped_wrote(tmp_path):
    _skip_on_tmpfs(tmp_path)
    slack = 4 << 20
    tally = write_meter.Tally()
    subprocess.run([sys.executable, "-c", _OUTER, str(tmp_path / "tree.bin")], check=True)
    figure = tally.figure()
    assert (figure.basis, figure.warning, figure.outsiders_bytes, figure.outsiders_unread) == (
        "reaped",
        None,
        None,
        None,
    )
    assert figure.bytes is not None and _TREE_BYTES <= figure.bytes < _TREE_BYTES + slack


@pytest.mark.skipif(sys.platform != "darwin", reason="the tally reads the resource coalition on Darwin")
def test_a_darwin_tally_reads_the_childrens_writes_from_the_coalition(tmp_path):
    """The Darwin twin of the Linux tally's test, with a smaller tree, a mebibyte and its own child's half, and with files left in place, since the coalition's logical writes take off what a delete invalidates. Each attempt writes new files, so no attempt truncates the dirty pages of the one before. The figure lies between what the two children wrote less what outsiders wrote over the window and that plus `slack`, as in the coalition's mebibyte test, and the window is measured again up to `attempts` times until no outsider wrote in it. It runs only on a Mac, and no Mac has run it."""
    slack = 64_000_000
    attempts = 20
    tree_bytes = (1 << 20) + (512 << 10)
    keep = "import os, sys\nfd = os.open(sys.argv[1], os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)\nos.write(fd, os.urandom(512 << 10))\nos.close(fd)"
    outer = f"import os, subprocess, sys\nfd = os.open(sys.argv[1], os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)\nos.write(fd, os.urandom(1 << 20))\nos.close(fd)\nsubprocess.run([sys.executable, '-c', {keep!r}, sys.argv[1] + '.inner'], check=True)"

    def measure() -> write_meter.WriteFigure:
        tally = write_meter.Tally()
        path = tmp_path / f"tree-{len(figures)}.bin"
        subprocess.run([sys.executable, "-c", outer, str(path)], check=True)
        return tally.figure()

    figures: list[write_meter.WriteFigure] = []
    figures.append(measure())
    while len(figures) < attempts and (figures[-1].bytes is None or figures[-1].outsiders_bytes):
        figures.append(measure())
    measured = [figure for figure in figures if figure.bytes is not None]
    assert measured, [figure.warning for figure in figures]
    figure = measured[-1]
    assert figure.basis in ("own", "shared")
    floor = tree_bytes - (figure.outsiders_bytes or 0)
    assert figure.bytes is not None and floor <= figure.bytes < tree_bytes + slack


def test_reaped_bytes_counts_sectors_on_linux_and_nothing_elsewhere(monkeypatch):
    """Darwin's `ru_oublock` counts block operations, not bytes, so no platform but Linux gives a figure, a reap that gave no rusage gives none, and neither does a Linux kernel without task I/O accounting, whose `ru_oublock` is always 0."""
    usage = SimpleNamespace(ru_oublock=3)
    monkeypatch.setattr(write_meter.sys, "platform", "linux")
    monkeypatch.setattr(
        write_meter, "_proc_text", lambda pid, name: "write_bytes: 0\ncancelled_write_bytes: 0\n"
    )
    assert write_meter.reaped_bytes(usage) == 1_536  # pyright: ignore[reportArgumentType]
    assert write_meter.reaped_bytes(None) is None
    monkeypatch.setattr(write_meter, "_proc_text", lambda pid, name: "rchar: 9\n")
    assert write_meter.reaped_bytes(usage) is None  # pyright: ignore[reportArgumentType]
    monkeypatch.setattr(write_meter.sys, "platform", "darwin")
    assert write_meter.reaped_bytes(usage) is None  # pyright: ignore[reportArgumentType]


class TestTheTally:
    """`Tally` over stand-in counters and readings, so the Darwin path runs on any platform as the meter's other tests do."""

    def test_on_linux_the_figure_is_the_rise_of_the_trees_blocks(self, monkeypatch):
        blocks = iter([1_000, 1_000 + 30_720])
        monkeypatch.setattr(write_meter.sys, "platform", "linux")
        monkeypatch.setattr(
            write_meter, "_proc_text", lambda pid, name: "write_bytes: 0\ncancelled_write_bytes: 0\n"
        )
        monkeypatch.setattr(write_meter, "_tree_blocks", lambda: next(blocks))
        assert write_meter.Tally().figure() == write_meter.WriteFigure("reaped", 30_720 * 512)

    def test_a_linux_kernel_without_task_io_accounting_gives_no_figure(self, monkeypatch):
        monkeypatch.setattr(write_meter.sys, "platform", "linux")
        monkeypatch.setattr(write_meter, "_proc_text", lambda pid, name: "rchar: 9\n")
        figure = write_meter.Tally().figure()
        assert (figure.basis, figure.bytes) == (None, None)
        assert figure.warning is not None and "task I/O accounting" in figure.warning

    def test_on_darwin_the_figure_is_the_coalitions_delta_with_its_outsiders(self, monkeypatch):
        """A shared window keeps the delta's outsiders beside its bytes, and an own one has none."""
        tab = Member(200, 1, BEFORE, 1_000)
        readings = iter(
            [
                reading([SHELL, DRIVER, tab], 10_000),
                reading([SHELL, DRIVER, Member(200, 1, BEFORE, 1_400)], 12_000, later=True),
                reading([SHELL, DRIVER], 10_000),
                reading([SHELL, DRIVER], 10_500, later=True),
            ]
        )
        monkeypatch.setattr(write_meter.sys, "platform", "darwin")
        monkeypatch.setattr(write_meter, "read", lambda device=True, named=None: next(readings))
        assert write_meter.Tally().figure() == write_meter.WriteFigure("shared", 1_600, 400, 0)
        assert write_meter.Tally().figure() == write_meter.WriteFigure("own", 500)

    def test_a_darwin_window_that_falls_to_the_device_gives_no_figure_and_says_why(self, monkeypatch):
        readings = iter(
            [reading([SHELL, DRIVER], 10_000), reading([SHELL, DRIVER], 12_000, later=True, coalition=8)]
        )
        monkeypatch.setattr(write_meter.sys, "platform", "darwin")
        monkeypatch.setattr(write_meter, "read", lambda device=True, named=None: next(readings))
        figure = write_meter.Tally().figure()
        assert (figure.basis, figure.bytes) == (None, None)
        assert figure.warning is not None and "two coalitions" in figure.warning
        assert figure.warning.endswith(", so the check has no written figure")
        assert "machine-wide" not in figure.warning

    def test_a_reading_that_raises_gives_no_figure_and_never_raises(self, monkeypatch):
        def broken(device=True, named=None):
            raise OSError("no coalition")

        monkeypatch.setattr(write_meter.sys, "platform", "darwin")
        monkeypatch.setattr(write_meter, "read", broken)
        figure = write_meter.Tally().figure()
        assert figure.bytes is None and figure.warning is not None and "no coalition" in figure.warning

    def test_a_platform_with_neither_source_gives_no_figure(self, monkeypatch):
        monkeypatch.setattr(write_meter.sys, "platform", "freebsd14")
        figure = write_meter.Tally().figure()
        assert figure.bytes is None and figure.warning is not None and "freebsd14" in figure.warning
