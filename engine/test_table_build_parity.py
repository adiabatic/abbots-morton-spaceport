"""`ams-build build-tables` (`engine/build-rs/src/table_build.rs`), which drives one table build in the build crate, held to the Python it stands beside, `run_build.build_tables` and `run_build.settle_table_reuse`, through `engine/tools/table_build_parity.py`, over kernel builds of the pipeline's mini fixture:

- the scripted sequence, first build to last, is the same on both sides at every step: the files, the lines but for seconds and packed sizes, the digests, the counts and the reason the kernel ran or did not;
- a SIGTERM while the kernel runs and a payload reader that cannot write each leave the previous build's windows files, no record and no kernel, and the next build runs;
- the reuse path alone, over a clone of a build directory, runs no kernel and leaves the directory it was cloned from as it was;
- the tool itself: a difference it prints fails it, a file that contradicts its head or its record is refused, and so is a head laid out another way, an answer outside the specification is refused, and so is one its own lines and files contradict, the build directory is copied where it cannot be cloned, the directory it reads may not overlap the one it writes, and its watchdog keeps its time limit when no resident set reads.

The crate's own tests hold what the real kernel cannot be made to do (`engine/build-rs/tests/table_build.rs`, over a stand-in for it), and the fault kit's alphabets are the tool's to run, not the suite's.

Every test that runs a binary takes `one_run`: an exclusive lock under the run's shared temporary directory, which every xdist worker sees, so one comparison of these tests runs at a time across the whole run.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

from engine.pipeline import build_exec, conform, fixtures, kernel_exec, run_build
from engine.pipeline import table as table_module
from engine.review import store_lock
from engine.tools import parity_harness as harness
from engine.tools import table_build_parity as parity


@pytest.fixture
def one_run(tmp_path_factory, request) -> Iterator[None]:
    """Hold the run-wide lock for the length of a test, as the module docstring says, both binaries built before it."""
    basetemp = tmp_path_factory.getbasetemp()
    root = basetemp.parent if hasattr(request.config, "workerinput") else basetemp
    build_exec.ensure_built()
    kernel_exec.ensure_built()
    with store_lock.hold_flock(root / "table-build-parity-one.lock"):
        yield


@pytest.fixture
def built(one_run, tmp_path) -> tuple[Path, parity.Side]:
    """The mini fixture's tables as the binary builds them, with their record."""
    directory = tmp_path / "built"
    side = parity.crate_side(
        parity.Step("first", fixtures.mini_spec(), "fp-1"),
        directory,
        tmp_path / "built-work",
    )
    assert side.refusal is None
    return directory, side


def test_every_step_of_the_sequence_is_the_same_on_both_sides(one_run, tmp_path):
    compared = list(parity.run_sequence("mini", fixtures.mini_spec(), tmp_path))
    assert {step.label: step.differences for step in compared if step.differences} == {}
    labels = [step.label for step in compared]
    assert labels[:4] == ["first", "unchanged", "reused", "a rune edit"]
    assert sum(label.endswith(", the fold") for label in labels) == 1
    assert labels[-6:] == [
        "each over the other's directory",
        "no key",
        "no stamp",
        "a narrowed set",
        "the narrowed set reused",
        "a narrowed set without default",
    ]
    assert compared[-4].crate.digests.keys() == set(conform.SETTLEMENT_CONFIGS)
    assert compared[-1].crate.digests.keys() == {conform.SETTLEMENT_CONFIGS[1]}
    assert {label.removeprefix("a miss for the key's ") for label in labels if "a miss" in label} == set(
        run_build.table_reuse_lines("0" * 64, conform.SETTLEMENT_CONFIGS, "0" * 64)
    )
    written = [line for step in compared for line in step.lines if line.startswith("[t] pack_windows[")]
    for told in (
        "reason=first",
        "wrote=head",
        "wrote=segment",
        "reason=fold",
        "reason=unusable",
    ):
        assert any(told in line for line in written), told


def test_a_build_that_does_not_end_leaves_the_previous_heads(one_run, tmp_path):
    spec = fixtures.mini_spec()
    assert parity.stopped(spec, tmp_path / "stopped") == []
    assert parity.unwritable(spec, tmp_path / "unwritable") == []


def test_the_reuse_path_runs_over_a_clone_of_a_build_directory(built, tmp_path):
    directory, _ = built
    before = {path.name: (path.read_bytes(), path.stat().st_mtime_ns) for path in directory.iterdir()}
    compared = parity.reused(directory, tmp_path / "live", fixtures.mini_spec())
    assert compared.differences == [] and compared.crate.reused
    after = {path.name: (path.read_bytes(), path.stat().st_mtime_ns) for path in directory.iterdir()}
    assert after == before


def test_a_printed_size_that_is_not_the_file_s_is_told(built):
    directory, side = built
    parity.printed_sizes(directory, side.lines)
    line = next(line for line in side.lines if line.startswith("[t] pack_windows[ss03] "))
    for token in ("packed_bytes=", "head_file_bytes="):
        with pytest.raises(parity.ParityError, match="ss03's files are of"):
            parity.printed_sizes(directory, [line.replace(token, f"{token}1")])
    with pytest.raises(parity.ParityError, match="prints no head file's size"):
        parity.printed_sizes(directory, [line.replace("head_file_bytes=", "")])


def test_an_answer_its_lines_or_files_contradict_is_told(built, monkeypatch):
    """Over a build that wrote bases, one that wrote segments, one that wrote heads alone, a reuse and a build with no stamp: the answer each gave holds, and holds no longer with any one of the values changed that only the answer has."""
    directory, _ = built
    held = parity.held_answer
    seen = []

    def kept(directory, answer, lines, *, stamped):
        held(directory, answer, lines, stamped=stamped)
        entry = answer["configs"][1]
        seen.append((entry["route"], entry["reason"], entry["wrote"]))
        others: list[dict] = [{"why": "another reason"}, {"why": None if answer["why"] else "a reason"}]
        for name, values in (
            ("route", ("segment", "base", None)),
            ("reason", ("first", "fold", None)),
            ("wrote", ("head", "segment", "base", None)),
            ("windows_bytes", (0, (entry["windows_bytes"] or 0) + 1) if stamped else (0,)),
        ):
            others += [
                {"configs": [answer["configs"][0], {**entry, name: value}, *answer["configs"][2:]]}
                for value in values
                if value != entry[name]
            ]
        for changed in others:
            with pytest.raises(parity.ParityError):
                held(directory, {**answer, **changed}, lines, stamped=stamped)

    monkeypatch.setattr(parity, "held_answer", kept)
    spec = fixtures.mini_spec()
    for step in (
        parity.Step("bases", spec, "fp-1"),
        parity.Step("heads", spec, "fp-2", force=True),
        parity.Step("a reuse", spec, "fp-3"),
        parity.Step("segments", parity.edited(spec), "fp-4"),
        parity.Step("no stamp", spec, None, keyed=False),
    ):
        into = directory.with_name("bases") if step.label == "bases" else directory
        assert parity.crate_side(step, into, directory.with_name("held-work")).refusal is None
    assert seen == [
        ("base", "first", "base"),
        ("segment", None, "head"),
        ("segment", None, "head"),
        ("segment", None, "segment"),
        (None, None, None),
    ]


def test_a_head_laid_out_another_way_is_told(built):
    """A space or a line ending the masking would hide, in a head whose record carries the head's own hash."""
    directory, _ = built
    head = directory / "windows-ss03.tsv.gz.head"
    data = head.read_bytes()
    record_path = directory / run_build.TABLE_REUSE_FILENAME
    for changed in (data.replace(b'": ', b'":  ', 1), data.replace(b"\n", b"\r\n"), data + b"\n"):
        head.write_bytes(changed)
        record = json.loads(record_path.read_text())
        record["files"][head.name] = hashlib.sha256(changed).hexdigest()
        record_path.write_text(json.dumps(record, indent=1) + "\n")
        with pytest.raises(parity.ParityError, match="ss03.tsv.gz.head is not laid out"):
            parity.contents(directory)


@pytest.mark.parametrize("platform", ["linux", "darwin"])
def test_a_file_that_cannot_be_cloned_is_copied(platform, monkeypatch, tmp_path):
    def refused(arguments, **_):
        assert platform == "darwin"
        return subprocess.CompletedProcess(arguments, 1)

    monkeypatch.setattr(parity.sys, "platform", platform)
    monkeypatch.setattr(parity.subprocess, "run", refused)
    source = tmp_path / "source"
    source.write_bytes(b"held")
    parity._clone_file(source, tmp_path / "target")
    assert (tmp_path / "target").read_bytes() == b"held"


def test_a_file_that_differs_or_contradicts_its_record_is_told(built):
    directory, _ = built
    held = parity.contents(directory)
    assert parity.content_differences(held, held) == []
    joins = directory / "joins-ss03.tsv"
    text = joins.read_bytes()
    joins.write_bytes(text + b"\n")
    with pytest.raises(parity.ParityError, match="records another joins-ss03.tsv"):
        parity.contents(directory)
    (directory / run_build.TABLE_REUSE_FILENAME).unlink()
    told = parity.content_differences(held, parity.contents(directory))
    assert [line.partition(":")[0] for line in told] == [
        "joins-ss03.tsv",
        run_build.TABLE_REUSE_FILENAME,
    ]
    head_file = table_module.windows_head_file(directory, "ss03")
    head_file.write_bytes(gzip.compress(gzip.decompress(head_file.read_bytes()), 1))
    with pytest.raises(parity.ParityError, match="records another windows-ss03.head.json.gz"):
        parity.contents(directory)


def _side(**changed) -> parity.Side:
    held = {
        "refusal": None,
        "reused": False,
        "digests": {"default": "0"},
        "lines": [
            "[t] windows_plan 0.1s segment_routes=0 base_routes=1",
            "[t] kernel_build_tables 1.0s rss_gb=1.00",
        ],
        "phase_lines": [
            "[t] spec_parse 0.0s",
            "[t] kernel_build_tables 1.0s rss_gb=1.00",
        ],
        "counts": ["written"],
    }
    return parity.Side(**{**held, **changed})


def test_what_two_sides_may_differ_in_is_the_seconds_the_peaks_and_the_packed_sizes():
    packed = "[t] pack_windows[ss03] 0.1s wrote=base reason=first rows_written=3 rows_bytes=9 packed_bytes={} head_file_bytes={} segments=0"
    ours = _side()
    lines = [*ours.lines, "[progress] 1/1 configurations", packed.format(4, 5)]
    theirs = [line.replace("1.0s", "2.5s").replace("1.00", "3.00") for line in ours.lines]
    theirs += [packed.format(6, 7), "[progress] 1/1 configurations"]
    assert parity.side_differences(_side(lines=lines), _side(lines=theirs)) == []
    for changed in (
        {"refusal": "it broke"},
        {"reused": True},
        {"digests": {"default": "1"}},
        {
            "lines": [
                ours.lines[0].replace("base_routes=1", "base_routes=2"),
                ours.lines[1],
            ]
        },
        {"lines": list(reversed(ours.lines))},
        {
            "lines": [
                *ours.lines,
                packed.format(4, 5).replace("rows_bytes=9", "rows_bytes=8"),
            ]
        },
        {"phase_lines": ["[t] kernel_build_tables 1.0s rss_gb=1.00"]},
        {"phase_lines": [ours.phase_lines[0], "[t] kernel_build_tables 1.0s"]},
        {"counts": ["changed"]},
    ):
        assert len(parity.side_differences(ours, _side(**changed))) == 1, changed


def test_a_printed_difference_fails_the_tool(monkeypatch, tmp_path, capsys):
    """The tool exits 1 when a step differs, when a run that does not end is wrong and when the reuse path differs, printing each, and 0 when none does."""
    monkeypatch.setattr(build_exec, "ensure_built", lambda: None)
    told: dict[str, list[str]] = {"step": [], "stop": [], "live": []}
    monkeypatch.setattr(
        parity,
        "run_sequence",
        lambda name, spec, work: [parity.Compared("first", told["step"], _side())],
    )

    def stopped(spec, work):
        return told["stop"]

    monkeypatch.setattr(parity, "stopped", stopped)
    monkeypatch.setattr(parity, "unwritable", stopped)
    monkeypatch.setattr(
        parity,
        "reused",
        lambda build, work: parity.Compared("reuse", told["live"], _side()),
    )
    argv = [
        "--out",
        str(tmp_path / "out"),
        "--alphabet",
        "mini",
        "--build",
        str(tmp_path / "build"),
    ]
    assert parity.main(argv) == 0
    for kind in told:
        told[kind] = [f"a {kind} differs"]
        capsys.readouterr()
        assert parity.main(argv) == 1
        assert f"  a {kind} differs" in capsys.readouterr().out
        told[kind] = []


def test_the_directory_it_reads_may_not_overlap_the_one_it_writes(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(build_exec, "ensure_built", lambda: pytest.fail("the overlap is refused first"))
    build = tmp_path / "scratch" / "build"
    build.mkdir(parents=True)
    linked = tmp_path / "linked"
    linked.symlink_to(tmp_path / "scratch", target_is_directory=True)
    for out in (tmp_path / "scratch", build, build / "deeper", linked):
        with pytest.raises(SystemExit) as stopped:
            parity.main(["--build", str(build), "--out", str(out)])
        assert stopped.value.code == 2
        assert "--build and --out overlap" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        parity.main(["--out", str(tmp_path / "out"), "--alphabet", "qsPea"])
    assert "no such alphabet: qsPea" in capsys.readouterr().err


def test_an_answer_outside_the_specification_is_refused():
    entry = {
        "config": "ss03",
        "digest": "0" * 64,
        "route": "base",
        "reason": "first",
        "wrote": "base",
        "windows_bytes": 3,
    }
    whole = {
        "format": parity.ANSWER_FORMAT,
        "reused": False,
        "why": "--fresh-tables asks for it",
        "configs": [entry],
        "lines": [],
        "kernel": {"resident": 1, "footprint": None},
        "driver": {"resident": 1, "footprint": None},
        "pending": None,
    }

    def decoded(answer, configs=("ss03",), end="\n"):
        return parity.decode_answer((json.dumps(answer) + end).encode(), configs)

    assert decoded(whole) == whole
    for changed in (
        {**whole, "format": "ams-table-build/2"},
        {**whole, "more": 1},
        {key: value for key, value in whole.items() if key != "pending"},
        {**whole, "configs": []},
        {**whole, "configs": [{**entry, "digest": "0"}]},
        {**whole, "configs": [{**entry, "windows_bytes": None}]},
        {**whole, "reused": True},
        {**whole, "kernel": None},
        {**whole, "why": None},
        [],
    ):
        with pytest.raises(parity.ParityError):
            decoded(changed)
    for end in ("", "\n\n"):
        with pytest.raises(parity.ParityError):
            decoded(whole, end=end)
    with pytest.raises(parity.ParityError):
        decoded(whole, configs=("default",))
    line = (json.dumps({**whole, "why": None}) + "\n").encode()
    assert parity.decode_answer(line, ("ss03",), keyed=False)["why"] is None
    with pytest.raises(parity.ParityError):
        parity.decode_answer((json.dumps(whole) + "\n").encode(), ("ss03",), keyed=False)


def test_the_watchdog_kills_a_binary_that_runs_too_long_though_no_resident_set_reads(
    monkeypatch,
):
    """`finish` kills the process it was handed once it runs past its seconds or holds more than its bytes, and a resident set that does not read leaves the time limit standing."""

    def waiting() -> subprocess.Popen:
        return subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(60)"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )

    with pytest.raises(harness.Watched, match="bytes resident, past 1000"):
        parity.finish(waiting(), most_bytes=1000)
    monkeypatch.setattr(harness.peak_rss, "resident_bytes", lambda pid: None)
    process = waiting()
    with pytest.raises(harness.Watched, match="ran past 0.2 seconds"):
        parity.finish(process, seconds=0.2)
    assert process.returncode == -9
