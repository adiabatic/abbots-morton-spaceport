"""Tests for the Python side of the review corpus build (`engine/review/review_corpus.py`) at its boundary with the sweep binary (`ams-sweep review-corpus`), whose own tests (`engine/sweep-rs/tests/review_corpus.rs` and the unit tests under `engine/sweep-rs/src/`) cover what the build writes. Here: the request the caller writes, held through the crate's golden inputs to the golden corpus; the manifest's paths for a checkout named in another case than the disk's; when the spec goes on the request; what reaches the cycle's log and counts file; how each failure ends the build; the caller's strict reading of the answer; and the candidate scan's width, which the corpus build and the accept's sweep share (`review_corpus.scan_threads`). The units an edit makes, built through the binary, are `engine/test_review_diff_units.py`'s.

The mini builds are made once a run (`build_once`): the accepted mini build, the edit that removes ·Tea's x-height entry extension, and a snapshot of the accepted build. Each case copies what it edits.
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import time
import warnings
from pathlib import Path

import pytest

from engine.pipeline import output_sink, spec_load
from engine.review import build, review_corpus, snapshot
from engine.test_glyph_chain_exec import kernable_spec
from engine.test_review_diff_units import _mini_build, _without_tea_extension
from engine.tools import memory_budget, sweep_binary
from engine.tools.peak_rss import ReapedPeaks

GOLDEN = Path(__file__).resolve().parent / "sweep-rs" / "tests" / "fixtures" / "review-corpus"
# The fingerprint components the crate's golden request names in place of the ones the caller computes from a checkout (`engine/sweep-rs/tests/review_corpus.rs`).
GOLDEN_COMPONENTS = {"font_inputs": "font-inputs", "review_code": "review-code", "static": "static"}


@pytest.fixture(scope="module")
def builds(build_once):
    def make(directory: Path) -> None:
        accepted = _mini_build(kernable_spec(), directory / "accepted", "fp-accepted")
        _mini_build(_without_tea_extension(kernable_spec()), directory / "edited", "fp-edited")
        snapshot.take(accepted, directory / "home", spec=kernable_spec())

    root = build_once("review-corpus-mini", make)
    taken = snapshot.current(root / "home")
    assert taken is not None
    return root / "accepted", root / "edited", taken


def _copy(source: Path, target: Path) -> Path:
    shutil.copytree(source, target)
    return target


def _golden_inputs(root: Path) -> Path:
    """The crate's golden inputs copied under `root`, each modification time set to the start of 2026, so the manifest's `generated_at` is the golden's."""
    for part in ("snapshot", "new", "static"):
        shutil.copytree(GOLDEN / part, root / part)
    when = 1_767_225_600
    for name in (
        "snapshot/snapshot.json",
        "new/Senior-Regular.otf",
        "new/kern.tsv",
        "new/kern-inventory.json",
    ):
        os.utime(root / name, (when, when))
    return root


def test_the_build_writes_the_crates_golden_corpus(tmp_path):
    """The corpus `build.build_table_diff` writes of the crate's golden inputs is the golden corpus its command-line test holds the binary to, given the request's fingerprint components and the digest of them its stamp ends in: so the request the caller writes (its paths, resolved and as given, its alphabet, its head and its commit, both of which a directory outside git leaves unknown and null) is the one that test writes by hand. The contract checker passes over it, so a golden corpus rewritten from the binary's is held to the contract as well as to the diff that rewrite shows."""
    root = _golden_inputs(tmp_path.resolve())
    out = root / "out"
    build.build_table_diff(out, root / "snapshot", root / "new", repo_root=root, static_dir=root / "static")
    manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    manifest["inputs_fingerprint"].update(GOLDEN_COMPONENTS)
    golden = (GOLDEN / "golden" / "manifest.json").read_text(encoding="utf-8")
    # The stamp's digest covers the request's components, so it is the golden's own here.
    time, _digest = manifest["generated_at"].split("Z-")
    manifest["generated_at"] = f"{time}Z-{json.loads(golden)['generated_at'].split('Z-')[1]}"
    assert json.dumps(manifest, indent=1, ensure_ascii=True) + "\n" == golden
    shards = sorted(path.name for path in (out / "units").iterdir())
    assert shards == sorted(path.name for path in (GOLDEN / "golden" / "units").iterdir())
    for name in shards:
        assert (out / "units" / name).read_bytes() == (GOLDEN / "golden" / "units" / name).read_bytes(), name
    assert build.check_output_dir(out) == []


def test_the_badges_gloss_every_stylistic_set_readme_lists(tmp_path):
    """The manifest's `feature_descriptions`, which the app shows beside a badge's clause, gloss exactly the stylistic sets README lists under "Stylistic sets", each with some text: README's wording is longer, so only the sets are compared, and a set added to README or taken from it fails here until the build's glosses (`FEATURE_DESCRIPTIONS` in `engine/sweep-rs/src/review_corpus.rs`) follow. It reads a built manifest, so a README edit owes the engine suite and no crate gate."""
    import re

    root = _golden_inputs(tmp_path.resolve())
    manifest = build.build_table_diff(
        root / "out", root / "snapshot", root / "new", repo_root=root, static_dir=root / "static"
    )
    readme = (review_corpus.REPO_ROOT / "README.md").read_text(encoding="utf-8")
    section = readme.split("## Stylistic sets", 1)[1].split("\n## ", 1)[0]
    listed = set(re.findall(r"^- `(ss\d+)`:", section, re.MULTILINE))
    assert listed, "no `ssNN` bullets under README's Stylistic sets heading"
    assert set(manifest["feature_descriptions"]) == listed
    assert all(isinstance(text, str) and text for text in manifest["feature_descriptions"].values())


def test_a_checkout_named_in_another_case_names_its_paths_as_python_resolves_them(tmp_path):
    """On a file system that folds case, a checkout named in another case than the disk's: the manifest names its paths relative to it as `Path.resolve()` keeps their spelling, which the caller hands the binary, since the binary resolves no path."""
    real = _golden_inputs(tmp_path.resolve() / "CaseRepo")
    typed = real.with_name("caserepo")
    if not typed.exists():
        pytest.skip("this file system tells names apart by case")
    manifest = build.build_table_diff(
        tmp_path / "out", typed / "snapshot", typed / "new", repo_root=typed, static_dir=typed / "static"
    )
    assert manifest["source"] == {"snapshot": "snapshot", "new": "new"}
    assert [manifest["fonts"][side]["source"] for side in ("before", "after")] == [
        "snapshot/Senior-Regular.otf",
        "new/Senior-Regular.otf",
    ]


def test_the_spec_goes_on_the_first_request_when_it_is_at_hand(builds, tmp_path, monkeypatch):
    """The spec's dump goes on the first request of a build with a snapshot when the caller holds the spec, so the table diff runs once. For another checkout's store the first request names none, and the caller loads the spec and asks again only when the binary answers that a configuration changed; an empty diff asks once and loads nothing. A build with no snapshot names no spec."""
    accepted, edited, taken = builds
    asked: list[bool] = []
    loaded: list[Path] = []
    ask = review_corpus._ask

    def recording(document, width):
        asked.append(document["spec"] is not None)
        return ask(document, width)

    def load(root):
        loaded.append(Path(root))
        return _without_tea_extension(kernable_spec())

    monkeypatch.setattr(review_corpus, "_ask", recording)
    monkeypatch.setattr(review_corpus, "quiet_spec", load)
    held = build.build_table_diff(
        tmp_path / "held", taken, edited, spec=_without_tea_extension(kernable_spec())
    )
    assert asked == [True] and loaded == []
    asked.clear()
    elsewhere = build.build_table_diff(tmp_path / "elsewhere", taken, edited, repo_root=tmp_path)
    assert asked == [False, True] and loaded == [tmp_path]
    assert held["totals"] == elsewhere["totals"] and held["totals"]["units"] > 0
    asked.clear()
    build.build_table_diff(tmp_path / "empty", taken, accepted, repo_root=tmp_path)
    assert asked == [False] and loaded == [tmp_path]
    asked.clear()
    build.build_table_diff(tmp_path / "none", None, edited)
    assert asked == [False]


def test_this_checkouts_store_goes_on_the_first_request_as_the_loader_dumps_it(builds, tmp_path, monkeypatch):
    """With no spec given and this checkout's own store, the first request names the loader's dump of it (`spec_load.default_dump`), with no spec rebuilt from it."""
    _accepted, edited, taken = builds
    seen: list[bytes] = []

    def answered(document, width):
        seen.append(Path(document["spec"]).read_bytes())
        return review_corpus.CorpusAnswer(
            0, 0, 0, None, 0, 0, width, width, 0, (), (), ReapedPeaks(None, None)
        )

    monkeypatch.setattr(review_corpus, "_ask", answered)
    review_corpus.build_corpus(
        tmp_path / "out",
        taken,
        edited,
        after_font=None,
        spec=None,
        repo_root=review_corpus.REPO_ROOT,
        batch_size=300,
        static_dir=build.STATIC_DIR,
        sweep_path=None,
        context=2,
        accept_method="window-diff/2",
        threads=1,
    )
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        dump = spec_load.default_dump(switch=False)
    assert seen == [dump]


def test_the_log_shows_the_pruned_shards_and_the_summary_and_the_counts_file_each_copy(
    tmp_path, monkeypatch, capsys
):
    """What reaches the cycle's log and its counts file: the orphan shards the build deleted, the summary line, with the units, the snapshot, the scan's texts and the binary's width and peak, and one line in the counts file `output_sink.OUTPUT_COUNTS_ENV` names for each font and static copy, which the binary appends as `output_sink` appends its own."""
    root = _golden_inputs(tmp_path.resolve())
    out = root / "out"
    (out / "units").mkdir(parents=True)
    (out / "units" / "joins.json").write_text("[]\n", encoding="utf-8")
    counts = root / "counts.tsv"
    counts.write_bytes(b"")
    monkeypatch.setenv(output_sink.OUTPUT_COUNTS_ENV, str(counts))
    build.build_table_diff(
        out, root / "snapshot", root / "new", repo_root=root, static_dir=root / "static", scan_threads=2
    )
    log = capsys.readouterr().err
    assert "Pruned 1 orphan shard(s): joins.json" in log
    assert "review.build table-diff: 7 units against the snapshot " in log
    assert ", by one review-corpus process asked for 2 threads, peaking at " in log
    lines = counts.read_text(encoding="utf-8").splitlines()
    assert [line.split("\t")[0] for line in lines] == [output_sink.CHANGED] * 5
    monkeypatch.setenv(output_sink.OUTPUT_COUNTS_ENV, str(root / "gone.tsv"))
    build.build_table_diff(out, root / "snapshot", root / "new", repo_root=root, static_dir=root / "static")
    assert not (root / "gone.tsv").exists()


def test_a_refused_input_ends_the_build_with_the_message_that_mends_it(builds, tmp_path):
    """A build table the binary's table diff refuses ends the build with its message and what mends it, and a snapshot whose record does not match its files ends it before the binary runs, with `snapshot.load`'s message. Either way the output directory is made, and no manifest is written."""
    _accepted, edited, taken = builds
    new = _copy(edited, tmp_path / "new")
    with open(new / "joins-ss07.tsv", "a", encoding="utf-8") as handle:
        handle.write("\n")
    with pytest.raises(SystemExit, match=r"joins-ss07\.tsv.*rebuild it with"):
        build.build_table_diff(tmp_path / "blank", taken, new, spec=kernable_spec())
    assert (tmp_path / "blank").is_dir() and not (tmp_path / "blank" / "manifest.json").exists()
    broken = _copy(taken, tmp_path / "snapshot")
    (broken / "kern.tsv.gz").write_bytes(b"")
    with pytest.raises(SystemExit, match="kern.tsv.gz"):
        build.build_table_diff(tmp_path / "broken", broken, edited, spec=kernable_spec())
    assert (tmp_path / "broken").is_dir() and not (tmp_path / "broken" / "manifest.json").exists()


def test_a_store_that_does_not_load_ends_the_build_on_one_line(builds, tmp_path, monkeypatch):
    """The spec goes on the first request of a build with a snapshot, so a rune store the loader refuses ends that build: with one line, `review.build:` and the loader's message, its issues joined, rather than a traceback, before the binary runs."""
    _accepted, edited, taken = builds

    def refused(*, switch):
        raise spec_load.SpecError.from_issues(
            [
                spec_load.SpecIssue("qsPea.yaml", "records[0]", "a bad record"),
                spec_load.SpecIssue("qsTea.yaml", "records[1]", "a worse one"),
            ]
        )

    monkeypatch.setattr(review_corpus.spec_load, "default_dump", refused)
    with pytest.raises(SystemExit) as ended:
        build.build_table_diff(tmp_path / "out", taken, edited)
    assert (
        str(ended.value)
        == "review.build: the spec does not load: qsPea.yaml at records[0]: a bad record; qsTea.yaml at records[1]: a worse one"
    )


def test_a_file_the_binary_cannot_write_ends_the_build_with_its_message(tmp_path):
    """A shard the binary cannot write, here because `units` is a file, ends the build with the binary's message naming it, exit 1 like a refusal, and leaves no manifest."""
    root = _golden_inputs(tmp_path.resolve())
    out = root / "out"
    out.mkdir()
    (out / "units").write_text("not a directory\n", encoding="utf-8")
    with pytest.raises(SystemExit, match="units"):
        build.build_table_diff(
            out, root / "snapshot", root / "new", repo_root=root, static_dir=root / "static"
        )
    assert not (out / "manifest.json").exists()


class _ScriptedBinary:
    """Stands in for the binary in `review_corpus._ask`: each spawn reads the request, then writes the next of `runs`, its stdout, its stderr and its exit status."""

    SCRIPT = "import sys, json; run = json.loads(sys.argv[1]); sys.stdin.read(); sys.stdout.write(run[0]); sys.stderr.write(run[1]); sys.exit(run[2])"

    def __init__(self, monkeypatch, runs):
        self.runs = list(runs)
        monkeypatch.setattr(review_corpus.sweep_binary, "ensure_built", lambda: None)
        monkeypatch.setattr(review_corpus.sweep_binary, "spawn", self.spawn)

    def spawn(self, arguments, *, stdin, pass_fds=()):
        return subprocess.Popen(
            [sys.executable, "-c", self.SCRIPT, json.dumps(self.runs.pop(0))],
            stdin=stdin,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            pass_fds=pass_fds,
        )


def test_each_way_the_binary_ends_is_read_as_its_failure(monkeypatch):
    """An exit of 1 is a refusal or a build the binary could not finish, whose whole message, a contract check's several lines among them, is the refusal's; any other exit, and anything on stderr after a clean exit, is an answer error, which the command line reports as the binary's failure."""
    document = {"format": review_corpus.REQUEST_FORMAT}
    _ScriptedBinary(
        monkeypatch,
        [
            ("", "ams-sweep: contract check failed:\nunit u-1: a\nunit u-2: b\n", 1),
            ("", "thread 'main' panicked\n", 101),
            ('{"format": "ams-review-corpus-answer/1", "state": "unspelled"}\n', "a warning\n", 0),
        ],
    )
    with pytest.raises(review_corpus.CorpusRefusal) as refused:
        review_corpus._ask(document, 1)
    assert str(refused.value) == "contract check failed:\nunit u-1: a\nunit u-2: b"
    with pytest.raises(review_corpus.CorpusAnswerError, match="exited 101"):
        review_corpus._ask(document, 1)
    with pytest.raises(review_corpus.CorpusAnswerError, match="wrote to stderr"):
        review_corpus._ask(document, 1)


# A caller of the build as the cycle's corpus-build step runs one, a process of its own over the golden inputs under the directory its argument names. It starts from the dispositions a run started from a terminal inherits, because a suite run inside a detached pass inherits SIGHUP ignored from its `nohup`, and a caller that ignored the test's SIGHUP would never die.
_CALLER = """
import signal
import sys
from pathlib import Path
from engine.review import build
signal.signal(signal.SIGTERM, signal.SIG_DFL)
signal.signal(signal.SIGHUP, signal.SIG_DFL)
root = Path(sys.argv[1])
build.build_table_diff(root / "out", root / "snapshot", root / "new", repo_root=root, static_dir=root / "static")
"""


def _running(pid: int) -> bool:
    """Whether the process `pid` is running: neither gone nor a zombie its new parent has not reaped yet."""
    state = subprocess.run(
        ["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True
    ).stdout.strip()
    return bool(state) and not state.startswith("Z")


@pytest.mark.parametrize(
    "stop", [signal.SIGTERM, signal.SIGHUP, signal.SIGKILL], ids=["sigterm", "sighup", "sigkill"]
)
def test_a_caller_that_dies_stops_the_binary_before_the_manifest(tmp_path, stop):
    """A caller stopped by SIGTERM, SIGHUP or SIGKILL, as a stopped pass stops it, takes the binary down with it: the binary's lifeline closes with the caller (`review_corpus._ask`), and it exits within seconds with no manifest written, so no orphan finishes a corpus for a pass that is gone. The binary is held in the middle of its build for the kill: the counts file it opens for its first font copy, after the shards and before the manifest, is a FIFO no one reads."""
    root = _golden_inputs(tmp_path.resolve())
    fifo = root / "counts"
    os.mkfifo(fifo)
    environment = {
        **os.environ,
        output_sink.OUTPUT_COUNTS_ENV: str(fifo),
        "PYTHONPATH": str(review_corpus.REPO_ROOT),
    }
    caller = subprocess.Popen(
        [sys.executable, "-c", _CALLER, str(root)],
        cwd=review_corpus.REPO_ROOT,
        env=environment,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    binary: int | None = None
    try:
        deadline = time.monotonic() + 120
        while binary is None or not (root / "out" / "units" / "glyphs.json").exists():
            assert caller.poll() is None, "the caller ended before the binary held"
            assert time.monotonic() < deadline, "the binary never reached its shards"
            found = subprocess.run(
                ["pgrep", "-P", str(caller.pid), "-f", "ams-sweep review-corpus"],
                capture_output=True,
                text=True,
            ).stdout.split()
            binary = int(found[0]) if found else None
            time.sleep(0.05)
        time.sleep(0.3)
        assert _running(binary) and not (root / "out" / "manifest.json").exists()
        os.kill(caller.pid, stop)
        try:
            caller.wait(timeout=10)
        except subprocess.TimeoutExpired:
            pytest.fail("the caller outlived its stop signal")
        deadline = time.monotonic() + 10
        while _running(binary):
            assert time.monotonic() < deadline, "the binary outlived its caller"
            time.sleep(0.05)
        assert not (root / "out" / "manifest.json").exists()
    finally:
        if caller.poll() is None:
            caller.kill()
            caller.wait()
        if binary is not None and _running(binary):
            os.kill(binary, signal.SIGKILL)


def test_a_binary_that_does_not_build_ends_the_command_line_with_its_failure(monkeypatch, tmp_path):
    def failing():
        raise sweep_binary.SweepBuildError("cargo build failed")

    monkeypatch.setattr(review_corpus.sweep_binary, "ensure_built", failing)
    monkeypatch.setattr(build.snapshot, "read_current", lambda: build.snapshot.Current(None, None))
    with pytest.raises(SystemExit, match="review.build: the sweep binary failed: cargo build failed"):
        build.main(["--out", str(tmp_path / "out"), "--new", str(GOLDEN / "new")])


_PEAKS = ReapedPeaks(None, None)


def _line(record: dict) -> bytes:
    return (json.dumps(record) + "\n").encode()


def test_the_answer_is_read_strictly():
    built = {
        "format": review_corpus.ANSWER_FORMAT,
        "state": "built",
        "units": 3,
        "rows": 9,
        "batches": 1,
        "snapshot": None,
        "texts": 40,
        "scan_ms": 12,
        "threads": 2,
        "sweep_texts": 0,
        "pruned": ["a.json", "b.json"],
        "unshown": ["the gasp table is gone"],
    }
    answer = review_corpus.read_answer(_line(built), _PEAKS, 4)
    assert answer is not None and (answer.units, answer.threads, answer.threads_asked) == (3, 2, 4)
    unspelled = {"format": review_corpus.ANSWER_FORMAT, "state": "unspelled"}
    assert review_corpus.read_answer(_line(unspelled), _PEAKS, 1) is None
    for wrong in (
        _line({**built, "units": -1}),
        _line({**built, "pruned": ["b.json", "a.json"]}),
        _line({**built, "unshown": "the gasp table is gone"}),
        _line({**built, "unshown": [""]}),
        _line({key: value for key, value in built.items() if key != "unshown"}),
        _line({**built, "extra": 1}),
        _line({**unspelled, "units": 0}),
        _line({**built, "format": "ams-review-corpus-answer/0"}),
        _line(built) * 2,
        json.dumps(built).encode(),
    ):
        with pytest.raises(review_corpus.CorpusAnswerError):
            review_corpus.read_answer(wrong, _PEAKS, 1)


def test_the_width_is_the_cores_the_memory_allows_or_the_stated_one(monkeypatch):
    """Unstated, the width is as many workers as the memory left after the reserve books at `REVIEW_SCAN_WORKER_BYTES`, capped at the cores; stated, it is the stated count floored at one, and a value that is not a count raises."""
    monkeypatch.delenv("AMS_REVIEW_SCAN_THREADS", raising=False)
    monkeypatch.setattr(memory_budget, "usable_cores", lambda: 8)
    worker = review_corpus.REVIEW_SCAN_WORKER_BYTES
    floor = memory_budget.RESERVE_FLOOR_BYTES
    assert review_corpus.scan_threads(total_bytes=64_000_000_000) == 8
    three_and_a_half = floor + 3 * worker + worker // 2
    assert memory_budget.os_reserve_bytes(total_bytes=three_and_a_half) == floor
    assert review_corpus.scan_threads(total_bytes=three_and_a_half) == 3
    assert review_corpus.scan_threads(total_bytes=floor) == 1
    monkeypatch.setenv("AMS_REVIEW_SCAN_THREADS", "40")
    assert review_corpus.scan_threads() == 40
    monkeypatch.setenv("AMS_REVIEW_SCAN_THREADS", "0")
    assert review_corpus.scan_threads() == 1
    monkeypatch.setenv("AMS_REVIEW_SCAN_THREADS", "4 GB")
    with pytest.raises(RuntimeError, match="AMS_REVIEW_SCAN_THREADS"):
        review_corpus.scan_threads()
