"""Tests for the memory series (`engine/tools/memory_series.py`). The steps build the mini fixture narrowed to ·Tea, ·May and ·It, a build of a fraction of a second, so they run the real kernel. The meter, the machine reading and the waits are replaced where a test reads their arithmetic."""

import io
import json
import os
import subprocess
from dataclasses import asdict

import pytest

from engine.pipeline import conform, fixtures, kernel_exec, kernel_io, spec_load
from engine.review import store_lock
from engine.tools import memory_series as ms
from engine.tools import write_meter
from engine.tools.write_meter import Member, WriteReading

CONFIGS = list(conform.SETTLEMENT_CONFIGS)
FLAGS = ms.Flags(threads=2, scratch_beside_default=1)
STAMP = "memory-series-test"
QUIET = ms.Machine(swap_used=None, compressor=None, swapouts=None, device=None)


def _spec_path(tmp_path):
    path = tmp_path / "spec.json"
    kernel_io.write_spec(spec_load.narrowed(fixtures.mini_spec(), ("qsTea", "qsMay", "qsIt")), path)
    kernel_exec.ensure_built()
    return path


def _reading(at, device, logical=0):
    usage = dict.fromkeys(write_meter._COALITION_FIELDS, 0) | {
        "tasks_started": 1,
        "logical_deferred_writes": logical,
    }
    return WriteReading(
        pid=100,
        at=at,
        wall=1000.0 + at,
        coalition=7,
        usage=usage,
        members=(Member(100, 1, 990.0, 0),),
        check=None,
        named=None,
        device=device,
        swap=0,
    )


def _listing(directory):
    return {
        path.name: "fifo" if path.is_fifo() else os.readlink(path) if path.is_symlink() else "file"
        for path in directory.iterdir()
    }


def test_a_step_reads_through_pipes_what_a_build_on_files_writes_and_leaves_only_null_links(
    monkeypatch, tmp_path
):
    """A step's windows counts and digests are what the same build writes as files, counted and hashed after it exits, and each payload's byte count the kernel answers is its file's size. The step's kernel takes each payload's pipe as `--windows=<config>=/dev/fd/<number>`, inheriting its write end, and its directory holds the settlement and joins links to the null device and nothing else at the spawn and while the kernel writes the payloads, so the build writes no file and no payload stands at a path. The directory is gone once the step returns."""
    spec_path = _spec_path(tmp_path)
    files = tmp_path / "files"
    arguments = ms.step_arguments(kernel_exec.BINARY, spec_path, files, CONFIGS, STAMP, FLAGS)
    done = subprocess.run(arguments, capture_output=True, check=True)
    answers = {answer["config"]: answer for answer in map(json.loads, done.stdout.splitlines())}
    digests = {config: answer["digest"] for config, answer in answers.items()}
    windows = {}
    for config in CONFIGS:
        payload = kernel_exec.windows_payload(files, config)
        assert answers[config]["windows_bytes"] == payload.stat().st_size
        with payload.open("rb") as source:
            scanned = ms.scan(source)
        windows[config] = list(ms.counts(scanned, payload, answers[config]["windows_bytes"]))

    step_dir = tmp_path / "step"
    seen = {}
    run_child, scan = ms.run_child, ms.scan

    def looking(arguments, **rest):
        seen["spawn"] = _listing(step_dir)
        seen["windows"] = [argument for argument in arguments if argument.startswith("--windows=")]
        seen["pass_fds"] = rest["payloads"].pass_fds
        return run_child(arguments, **rest)

    def scanning(source):
        source.peek(1)
        seen.setdefault("writing", _listing(step_dir))
        return scan(source)

    monkeypatch.setattr(ms, "run_child", looking)
    monkeypatch.setattr(ms, "scan", scanning)
    measured = ms.measure_step(
        kernel_exec.BINARY,
        spec_path,
        step_dir,
        CONFIGS,
        FLAGS,
        STAMP,
        idle_s=0,
        after_s=0,
        interval_s=0.01,
        meter=lambda: write_meter.read(device=False),
        machine=lambda: QUIET,
    )
    assert measured["windows"] == windows
    assert measured["digests"] == digests
    assert all(counts[0] > 0 for counts in windows.values())
    expected = {}
    for config in CONFIGS:
        expected |= {f"settlement-{config}.tsv": os.devnull, f"joins-{config}.tsv": os.devnull}
    assert seen["spawn"] == expected
    assert seen["writing"] == expected
    assert [flag.split("=")[1] for flag in seen["windows"]] == CONFIGS
    assert {int(flag.rpartition("/dev/fd/")[2]) for flag in seen["windows"]} == set(seen["pass_fds"])
    assert not step_dir.exists()


def test_a_step_whose_payload_lost_bytes_stops_the_run(monkeypatch, tmp_path):
    """A payload whose reader receives fewer bytes than the kernel answers it wrote, here one row another reader took, stops the run naming both counts instead of recording a short count, and the step's directory is still removed."""
    scan = ms.scan

    def losing(source):
        head, columns, _taken, rest = source.readline(), source.readline(), source.readline(), source.read()
        return scan(io.BytesIO(head + columns + rest))

    monkeypatch.setattr(ms, "scan", losing)
    step_dir = tmp_path / "step"
    with pytest.raises(SystemExit, match=r"received \d+ bytes where the kernel wrote \d+"):
        ms.measure_step(
            kernel_exec.BINARY,
            _spec_path(tmp_path),
            step_dir,
            CONFIGS,
            FLAGS,
            STAMP,
            idle_s=0,
            after_s=0,
            interval_s=0.01,
            meter=lambda: write_meter.read(device=False),
            machine=lambda: QUIET,
        )
    assert not step_dir.exists()


@pytest.mark.parametrize(
    "stdout",
    [
        b'{"config":"default","digest":"ab"}\n',
        b'{"config":"default","digest":"ab","windows_bytes":"12"}\n',
        b'{"config":"ss03","digest":"ab","windows_bytes":12}\n',
        b"not json\n",
    ],
    ids=["no byte count", "a byte count that is not a number", "another configuration", "not JSON"],
)
def test_an_answer_that_is_not_the_table_builds_stops_the_run(stdout):
    """Each `build-tables` answer line must be a `{config, digest, windows_bytes}` object with an integer byte count, for the configurations named and no others."""
    with pytest.raises(SystemExit, match="build-tables"):
        ms.table_answers(stdout, ["default"])
    good = b'{"config":"default","digest":"ab","windows_bytes":12}\n'
    assert ms.table_answers(good, ["default"]) == [{"config": "default", "digest": "ab", "windows_bytes": 12}]


def test_the_meter_reads_idle_then_before_the_spawn_the_end_and_after_the_wait_with_the_device_netted(
    tmp_path,
):
    """The meter is read once before the idle wait, once just before the step's child is spawned, once the build is done, and once more after the after-wait. Each block reads from the reading before the spawn, and its `device_net` is its device delta less the idle rate over that block's own seconds: 1 MB/s idle over 10 s, a 50 MB device delta over the step's 20 s and 80 MB over the 320 s to the later reading."""
    readings = iter(
        [
            _reading(0.0, 1_000_000_000),
            _reading(10.0, 1_010_000_000, logical=4096),
            _reading(30.0, 1_060_000_000, logical=4096),
            _reading(330.0, 1_090_000_000, logical=8192),
        ]
    )
    waits = []
    measured = ms.measure_step(
        kernel_exec.BINARY,
        _spec_path(tmp_path),
        tmp_path / "step",
        CONFIGS,
        FLAGS,
        STAMP,
        idle_s=10,
        after_s=300,
        interval_s=0.01,
        meter=lambda: next(readings),
        machine=lambda: QUIET,
        sleep=waits.append,
    )
    assert waits == [10, 300]
    written = measured["written"]
    assert written["idle_rate"] == 1_000_000
    assert written["end"] == {
        "basis": "own",
        "written": 0,
        "diskio": 0,
        "device": 50_000_000,
        "device_net": 30_000_000,
        "swap": 0,
        "swapouts": None,
        "seconds": 20.0,
    }
    assert written["after"]["written"] == 4096
    assert written["after"]["device_net"] == 80_000_000 - 320_000_000


def test_the_cache_lines_go_to_tables_resident_and_stats_by_configuration():
    """A length-and-capacity line is a table with its load, a `kb` line a resident size in bytes, and any other line its fields under a name that keeps its qualifiers, so two `shared_memo_hits` lines stay apart."""
    stderr = "\n".join(
        [
            "[t] spec_parse 0.0s",
            "[c] default trace_cache len=1767 cap=2688",
            "[c] default trace_rankings len=0 cap=0",
            "[c] default resident_before_release kb=5424",
            "[c] ss03 shared_memo_hits count=130",
            "[c] ss03 shared_memo_hits id=0 count=130",
            "[c] ss03 shared_verdicts hits=6 diverged=0 refused=210 misses=3",
        ]
    )
    assert ms.cache_lines(stderr) == {
        "tables": {"default": {"trace_cache": [1767, 2688, 0.657], "trace_rankings": [0, 0, None]}},
        "resident": {"default": {"resident_before_release": 5424 * 1024}},
        "stats": {
            "ss03": {
                "shared_memo_hits": {"count": 130},
                "shared_memo_hits id=0": {"count": 130},
                "shared_verdicts": {"hits": 6, "diverged": 0, "refused": 210, "misses": 3},
            }
        },
    }


def test_the_peak_moment_is_the_sample_with_the_highest_footprint():
    """`start` is the machine before the spawn with no child figures, `peak` the sample whose footprint is highest though another's resident set is higher, and `end` the machine after the reap beside the last sample's child figures. The maxima cover every reading."""

    def machine(compressor, swap):
        return ms.Machine(swap_used=swap, compressor=compressor, swapouts=7, device=None)

    child = ms.ChildRun(
        returncode=0,
        stdout=b"",
        stderr="",
        wall=3.0,
        cpu=5.0,
        peak_resident=9,
        peak_footprint=12,
        begin=machine(100, 1),
        samples=(
            ms.Sample(0.5, 9, 6, machine(400, 1)),
            ms.Sample(1.5, 7, 11, machine(300, 2)),
            ms.Sample(2.5, 2, 3, machine(200, 1)),
        ),
        end=machine(150, 1),
    )
    found = ms.moments(child)
    assert found["start"] == {"at_s": 0.0, "resident": None, "footprint": None, **asdict(machine(100, 1))}
    assert found["peak"] == {"at_s": 1.5, "resident": 7, "footprint": 11, **asdict(machine(300, 2))}
    assert found["end"] == {"at_s": 3.0, "resident": 2, "footprint": 3, **asdict(machine(150, 1))}
    assert (found["compressor_max"], found["swap_used_max"]) == (400, 2)


def test_the_rendezvous_reads_the_samples_from_the_moment_the_binary_names():
    """The kernel names the rendezvous in wall-clock milliseconds on one configuration's line, and the child's spawn time places it among the samples: the figures are the highest resident set and footprint from that moment on, whatever the samples before it read. A child whose lines name no rendezvous has none."""
    child = ms.ChildRun(
        returncode=0,
        stdout=b"",
        stderr="",
        wall=3.0,
        cpu=5.0,
        peak_resident=90,
        peak_footprint=80,
        begin=QUIET,
        samples=(
            ms.Sample(0.5, 90, 80, QUIET),
            ms.Sample(1.5, 7, 11, QUIET),
            ms.Sample(2.0, 9, None, QUIET),
            ms.Sample(2.5, 2, 13, QUIET),
        ),
        end=QUIET,
        spawned_at=1_000.0,
    )
    stats = {"default": {"parked": {"bytes": 1}, "rendezvous": {"unix_ms": 1_001_250}}, "ss03": {}}
    assert ms.rendezvous(child, stats) == {"at_s": 1.25, "resident": 9, "footprint": 13}
    assert ms.rendezvous(child, {"default": {"parked": {"bytes": 1}}}) is None


def test_the_series_refuses_while_the_alphabet_switch_is_set(monkeypatch):
    """A run measures the whole alphabet, which the switch narrows, so a switch left set refuses the run before anything is read or built."""
    monkeypatch.setenv(spec_load.RUNES_ENV, "qsTea,qsMay")
    monkeypatch.setattr(ms.kernel_exec, "build_binary", lambda: pytest.fail("the kernel was built"))
    with pytest.raises(SystemExit, match="measures the whole alphabet"):
        ms.main([])


def test_a_second_series_refuses_the_tree_another_holds(monkeypatch, tmp_path):
    """Two series would share the tree and each other's memory, so a run refuses while another holds the tree's lock."""
    monkeypatch.delenv(spec_load.RUNES_ENV, raising=False)
    monkeypatch.setattr(ms, "ROOT", tmp_path)
    monkeypatch.setattr(ms.kernel_exec, "build_binary", lambda: pytest.fail("the kernel was built"))
    lock = store_lock.lock_path_for(tmp_path / ms.TREE_PATH)
    with store_lock.hold_flock(lock, blocking=False):
        with pytest.raises(SystemExit, match="another memory series holds"):
            ms.main(["--out", str(tmp_path / "series.txt")])


def test_a_table_run_settles_its_setups_writes_before_the_idle_reading_and_records_the_whole_alphabet(
    monkeypatch, tmp_path
):
    """The kernel's build, the tree, the spec dump and the head's index refresh all write before the step, so the run flushes them and waits for them to reach the device before the step's idle reading, which would otherwise count them as the device's idle rate. The step builds the whole alphabet's one spec dump in the tree's one step directory, and the run records its line, making the record's directory."""
    events: list[object] = []

    def prepare_tree(tree, binary):
        tree.mkdir(parents=True)
        events.append("tree")
        return tree / ms.BINARY_NAME

    def measure_step(binary, spec_path, step_dir, configs, flags, stamp, **rest):
        events.append(("step", spec_path.name, step_dir.name, stamp))
        return {"written": {"end": None, "after": None}}

    monkeypatch.delenv(spec_load.RUNES_ENV, raising=False)
    monkeypatch.setattr(ms, "ROOT", tmp_path)
    monkeypatch.setattr(ms.spec_load, "load_default_spec", fixtures.mini_spec)
    monkeypatch.setattr(ms.kernel_exec, "build_binary", lambda: events.append("kernel"))
    monkeypatch.setattr(ms, "prepare_tree", prepare_tree)
    monkeypatch.setattr(ms.kernel_io, "write_spec", lambda spec, path: events.append("spec"))
    monkeypatch.setattr(ms, "_head", lambda: events.append("head"))
    monkeypatch.setattr(ms.os, "sync", lambda: events.append("sync"))
    monkeypatch.setattr(ms.time, "sleep", lambda seconds: events.append(("sleep", seconds)))
    monkeypatch.setattr(ms, "measure_step", measure_step)
    out = tmp_path / "keep" / "series.txt"
    assert ms.main(["--configs", "default", "--out", str(out)]) == 0
    spec = fixtures.mini_spec()
    step = ("step", ms.SPEC_DUMP, ms.TABLES, f"{ms.STAMP_PREFIX}{len(spec.runes)}")
    assert events == ["kernel", "tree", "spec", "head", "sync", ("sleep", ms.SETTLE_S), step]
    (line,) = [json.loads(text) for text in out.read_text(encoding="utf-8").splitlines()]
    assert (line["step"], line["runes"], line["configs"]) == ("tables", len(spec.runes), ["default"])
    assert (
        line["ligs"]
        == sum(1 for rune in spec.runes.values() if rune.sequence)
        == line["runes"] - line["letters"]
    )
    assert line["alphabet"] == sorted(spec.runes)


def test_the_tree_is_emptied_and_holds_its_own_copy_of_the_binary_run_once(tmp_path):
    """Preparing the tree removes what an earlier run left, files and the step's directory alike, and copies the binary in, so a kernel rebuilt elsewhere during the run changes nothing it measures; the copy has already run once."""
    tree = tmp_path / "series"
    (tree / ms.TABLES).mkdir(parents=True)
    (tree / ms.SPEC_DUMP).write_text("{}")
    ran = tmp_path / "ran"
    binary = tmp_path / "kernel"
    binary.write_text(f"#!/bin/sh\necho ran >> {ran}\nexit 2\n")
    binary.chmod(0o755)
    copy = ms.prepare_tree(tree, binary)
    assert sorted(path.name for path in tree.iterdir()) == [ms.BINARY_NAME]
    assert copy.read_bytes() == binary.read_bytes()
    assert ran.read_text() == "ran\n"


def test_a_run_empties_the_record_before_it_measures_and_writes_its_line_once_measured(tmp_path):
    """Making the record empties whatever the file held, and the run's line is then the record's one line."""
    path = tmp_path / "series.txt"
    path.write_text(json.dumps({"step": "tables", "head": "a"}) + "\n", encoding="utf-8")
    record = ms.Record(path)
    assert path.read_text(encoding="utf-8") == ""
    line = json.dumps({"step": "tables", "head": "b"})
    record.add(line)
    assert path.read_text(encoding="utf-8").splitlines() == [line]


def test_the_series_takes_its_flags_and_refuses_figures_out_of_range():
    """The flags reach the run as stated. A positional argument, a table width below one, a negative count of deltas from scratch, a negative wait and an interval of zero are refused."""
    args = ms.parse_arguments(
        ["--configs", "default", "--kernel-threads", "1", "--scratch-beside-default", "0"]
    )
    assert (args.configs, args.kernel_threads, args.scratch_beside_default) == ("default", 1, 0)
    for refused in (
        ["56"],
        ["--kernel-threads", "0"],
        ["--scratch-beside-default", "-1"],
        ["--idle-seconds", "-1"],
        ["--interval", "0"],
    ):
        with pytest.raises(SystemExit):
            ms.parse_arguments(refused)
