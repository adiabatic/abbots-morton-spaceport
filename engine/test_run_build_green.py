"""Tests for what surrounds the program in a run of `engine.pipeline.run_build`: the green record it marks, takes the mark back from, records and clears, so a fix verified by hand is not verified again by the next cycle; the check line it leaves in the timings journal, or prints for the cycle; the build directory's lock; what it exits with; and the verdicts the cycle reads from a build's and a sweep's summaries (`evaluate_run_build_gate`, `evaluate_conform_gate`). In most of them a stand-in for `run_build.build` answers as `ams build` does, and in the ones over the process itself a script stands in for the program. What the program does is its own tests' (`engine/build-blood`)."""

import dataclasses
import fcntl
import io
import json
import os
import select
import sys
import threading
from collections.abc import Callable, Sequence
from pathlib import Path

import pytest

from engine.pipeline import build_exec, build_lock, fingerprint, run_build
from engine.tools import ams_program, console, cycle_paths, green_record, skip_keys
from engine.tools import artifact_cycle as ac
from engine.tools import cycle_timings as ct
from engine.tools.peak_rss import ReapedPeaks

RUNE = "glyph_data/runes/qsNo.yaml"
KERN = "glyph_data/runes/qsNo.yaml#kern"
ALLOW = "engine/contact-allow.yaml"
KERN_ONLY = ["--kern-only"]
CONFORM_ONLY = ["--conform-only"]
CYCLE_RUN_ID = "cafef00d1234"
BUILD = run_build.build

both_builds = pytest.mark.parametrize("argv", [[], KERN_ONLY], ids=["full", "kern-only"])


@pytest.fixture(params=[False, True], ids=["by hand", "in a cycle"])
def cycle(request, monkeypatch) -> bool:
    """Whether the run is a cycle's child."""
    if request.param:
        monkeypatch.setenv(ct.CYCLE_RUN_ENV, CYCLE_RUN_ID)
    return request.param


def _checks() -> list[dict]:
    """The check lines this test recorded. `ct.JOURNAL` is read at call time because engine/conftest.py's autouse fixture redirects it under tmp_path. The same fixture removes the cycle's run id from the environment."""
    return ct.load_checks(ct.JOURNAL)


def _filed_red(cycle: bool, printed: str, check: str = "build") -> tuple[str, list[str]]:
    """The status and the failures of the one red a run filed: in the journal by hand, and in a cycle on the line the cycle reads back (`artifact_cycle._reported_red`), with nothing in the journal."""
    reported = ac._reported_red(printed, check)
    checks = _checks()
    if cycle:
        assert reported is not None and checks == []
        return reported.status, reported.failures
    assert reported is None
    (filed,) = checks
    assert (filed["check"], filed["outcome"], filed["failed_ids"]) == (check, "red", [])
    return filed["status"], filed["failures"]


def _red(kind: str = "found", stage: str = "replay", message: str = "why") -> run_build.Red:
    return run_build.Red(kind, stage, message)


def _answer(red: run_build.Red | None = None, **fields) -> run_build.Answer:
    """The answer of a build that passed, or went red at `red`, with `fields` in place of its own."""
    summary = {"defect_errors": [], "notes": []}
    answer = run_build.Answer(red, replaced=True, settled=red is None, lines=(), summary=summary, peaks=None)
    return dataclasses.replace(answer, **fields)


def _raises(error: BaseException) -> Callable[[], object]:
    def raising() -> object:
        raise error

    return raising


def _marked(record: dict) -> dict:
    return {**record, "fingerprint": "", green_record.REPLACED_KEY: record["fingerprint"]}


def _lock_held(build_out: Path) -> bool:
    """Whether some run holds the lock on `build_out`, to write or to read."""
    with build_lock.lock_path(build_out).open("a") as other:
        try:
            fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
    return False


class _Checkout:
    """A checkout over which `run_build.main` runs with a stand-in for the program: `lines`, what the run_build key is taken over, which a test edits while a run is going; `compiling` and `building`, what happens while the program is compiled and while it builds; and `answer`, what the build answers. `done` is what the run did, in order, each with whether the build directory's lock was held."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, out: Path) -> None:
        self.out = out
        self.lines = {RUNE: "r1", KERN: "k1", ALLOW: "a1"}
        self.compiling: Callable[[], object] = lambda: None
        self.building: Callable[[], object] = lambda: None
        self.answer = _answer()
        self.stands = True
        self.options: list[str] = []
        self.done: list[tuple[str, bool]] = []
        monkeypatch.setattr(run_build, "OUT_DIR", out)
        monkeypatch.setattr(run_build, "head_commit", lambda: "abc1234")
        monkeypatch.setattr(run_build, "build", self._build)
        monkeypatch.setattr(ams_program, "ensure_current", self._compile)
        monkeypatch.setattr(skip_keys, "stage_a_current", lambda root: self.stands)
        monkeypatch.setattr(skip_keys, "run_build_skip_files", lambda root: dict(self.lines))
        monkeypatch.setattr(skip_keys, "run_build_skip_fingerprint", lambda root: self._taken())

    def did(self, what: str) -> None:
        self.done.append((what, _lock_held(self.out)))

    def _taken(self) -> str:
        self.did("key")
        return self.key()

    def _compile(self) -> None:
        self.did("compiled")
        self.compiling()

    def _build(self, options: Sequence[str], *, lock: int, timeout: float | None) -> run_build.Answer:
        # A kern-only pass holds the lock from its start, and nothing in the program ends one that hangs.
        assert (timeout is not None) is ("--kern-only" in options)
        assert os.path.samestat(os.fstat(lock), os.stat(build_lock.lock_path(self.out)))
        self.did("built")
        self.options = list(options)
        self.building()
        return self.answer

    def key(self) -> str:
        return json.dumps(self.lines, sort_keys=True)

    def edit(self, **lines: str) -> None:
        """Edit the rune's line (`rune`), its kern line (`kern`) or the allow-list's (`allow`)."""
        labels = {"rune": RUNE, "kern": KERN, "allow": ALLOW}
        self.lines.update({labels[name]: value for name, value in lines.items()})

    def record(self) -> dict:
        """Record a green over the sources as they are, and return it."""
        green_record.record_green(cycle_paths.BUILD_GREEN, self.key(), files=dict(self.lines))
        return self.green()

    def green(self) -> dict:
        record = green_record.read_green_record(cycle_paths.BUILD_GREEN)
        assert record is not None
        return record


@pytest.fixture
def checkout(monkeypatch, tmp_path) -> _Checkout:
    return _Checkout(monkeypatch, tmp_path / "build")


@both_builds
def test_a_run_that_passes_records_a_green_over_its_sources_and_its_fonts(checkout, argv):
    """After a kern edit either kind of run answers for it. The green vouches for the fonts as they stand when it is recorded, and the check line is filed under no cycle's run."""
    checkout.record()
    checkout.edit(kern="k2")
    checkout.building = lambda: [font.write_bytes(b"built") for font in cycle_paths.BUILD_FONTS]
    run_build.main(argv)
    record = checkout.green()
    assert (record["fingerprint"], record["files"]) == (checkout.key(), checkout.lines)
    assert not green_record.artifacts_replaced(record)
    for font in cycle_paths.BUILD_FONTS:
        font.write_bytes(b"edited")
        assert green_record.artifacts_replaced(record)
        font.write_bytes(b"built")
    (check,) = _checks()
    assert (check["check"], check["outcome"], check["status"]) == ("build", "green", "green")
    assert "run" not in check and "inner" not in check


@both_builds
def test_a_run_takes_its_key_then_compiles_the_program_and_holds_the_lock_throughout(
    checkout, monkeypatch, argv
):
    """An edit saved before the key is in the program, and one saved after it moves the key. Nothing the run looks at or leaves is outside the lock, whose descriptor the program is handed (`_Checkout._build`)."""
    record_check = run_build.record_check
    monkeypatch.setattr(
        run_build,
        "record_check",
        lambda *args, **named: checkout.did("filed") or record_check(*args, **named),
    )
    checkout.record()
    checkout.edit(kern="k2")
    run_build.main(argv)
    assert checkout.done == [(what, True) for what in ("key", "compiled", "built", "key", "filed")]
    assert not _lock_held(checkout.out)


@both_builds
@pytest.mark.parametrize("when", ["compiling", "building"])
@pytest.mark.parametrize("then", ["k3", "k1"], ids=["edited again", "put back"])
def test_an_edit_saved_while_a_run_goes_leaves_no_green_that_matches(checkout, capsys, argv, when, then):
    """The font may lack the edit, or may have it when it is put back, which gives the older green its key again. The mark keeps the plain skip from standing on that green, and the next pass makes the font again."""
    prior = checkout.record()
    checkout.edit(kern="k2")
    setattr(checkout, when, lambda: checkout.edit(kern=then))
    run_build.main(argv)
    assert checkout.green() == _marked(prior)
    assert skip_keys.kern_only_rebuild(checkout.green(), checkout.lines) == ([KERN] if then == "k3" else [])
    assert (
        "its inputs changed while it ran, or its program was built again — green not recorded"
        in capsys.readouterr().out
    )
    assert [check["status"] for check in _checks()] == ["green"]


@both_builds
def test_a_build_whose_stage_a_record_is_not_the_sources_records_no_green(checkout, argv):
    """An edit that was compiled, or read, and then undone leaves the key as it was, over the files of other sources."""
    prior = checkout.record()
    checkout.edit(kern="k2")
    checkout.stands = False
    run_build.main(argv)
    assert checkout.green() == _marked(prior)


@both_builds
@pytest.mark.parametrize("answered", [False, None], ids=["no answer", "interrupted"])
def test_the_green_is_marked_before_the_program_starts_and_stays_so_when_it_gives_no_answer(
    checkout, capsys, argv, cycle, answered
):
    """A run may be killed outright once it has begun to replace files, and nothing else then says so. A run without an answer is filed red with its message and no traceback, and an interrupted one files nothing."""
    prior = checkout.record()
    checkout.edit(allow="a2")
    error = (
        KeyboardInterrupt() if answered is None else ams_program.RunError("the program exited -9 on build")
    )

    def building() -> None:
        assert checkout.green() == _marked(prior)
        raise error

    checkout.building = building
    with pytest.raises(KeyboardInterrupt if answered is None else SystemExit) as stopped:
        run_build.main(argv)
    assert checkout.green() == _marked(prior)
    printed = capsys.readouterr().out
    if answered is None:
        assert _checks() == [] and console.CHECK not in printed
    else:
        assert stopped.value.args == (str(error),)
        assert _filed_red(cycle, printed) == ("FAILED", [str(error)])


@both_builds
@pytest.mark.parametrize("marked", [False, True])
def test_a_run_that_changed_nothing_leaves_the_green_as_it_was(checkout, argv, cycle, marked):
    """A mark an earlier run left is that run's, and stays."""
    checkout.record()
    if marked:
        green_record.mark_artifacts_replaced(cycle_paths.BUILD_GREEN)
    prior = checkout.green()
    checkout.edit(allow="a2")
    checkout.answer = _answer(_red(stage="outgoing"), replaced=False)
    with pytest.raises(SystemExit):
        run_build.main(argv)
    assert checkout.green() == prior


def test_a_mark_that_cannot_be_taken_back_hides_no_finding(checkout, monkeypatch, capsys):
    prior = checkout.record()
    checkout.edit(allow="a2")
    checkout.answer = _answer(_red(message="it is dropped"), replaced=False)
    full = OSError(28, "No space left on device")
    monkeypatch.setattr(green_record, "restore_artifacts", lambda path: _raises(full)())
    with pytest.raises(SystemExit, match="it is dropped"):
        run_build.main([])
    printed = capsys.readouterr().out
    assert "[warn] run_build: the green record stays marked" in printed
    assert _filed_red(False, printed) == ("FAILED", ["it is dropped"])
    assert checkout.green() == _marked(prior)


@pytest.mark.parametrize(
    ("stage", "before", "meanwhile", "stands"),
    [
        ("defects", {"allow": "a2"}, {}, True),
        ("pins", {"allow": "a2"}, {}, True),
        ("inventory", {"allow": "a2"}, {}, True),
        ("glyph_chain", {"allow": "a2"}, {}, False),
        ("pins", {"kern": "k2"}, {}, False),
        ("pins", {"allow": "a2"}, {"kern": "k2"}, False),
    ],
)
def test_a_red_build_leaves_the_green_usable_only_at_a_gate_over_the_green_s_own_build(
    checkout, cycle, stage, before, meanwhile, stands
):
    """A build is deterministic, so one that goes red at a gate with only gate-side inputs moved since the green made that green's files again. A red of the run's own may have removed files, and one over a moved kern block, or over an edit saved while it ran, may have left another font."""
    prior = checkout.record()
    checkout.edit(**before)
    checkout.building = lambda: checkout.edit(**meanwhile)
    checkout.answer = _answer(_red(stage=stage))
    with pytest.raises(SystemExit):
        run_build.main([])
    assert checkout.green() == (prior if stands else _marked(prior))
    checkout.edit(allow="fixed", kern="k1")
    assert skip_keys.only_gate_side_moved(checkout.green(), checkout.lines) is stands


@both_builds
@pytest.mark.parametrize(
    ("kind", "status"),
    [
        ("found", "FAILED"),
        ("failed", "FAILED"),
        ("refused", ct.REFUSED_STATUS),
        ("overtaken", ct.OVERTAKEN_STATUS),
    ],
)
def test_a_red_is_filed_under_its_kind_and_takes_back_a_green_over_the_same_sources(
    checkout, capsys, argv, cycle, kind, status
):
    """The run exits with the message. A cycle settles its child's green itself. A pass that was overtaken says nothing against any content, so the green it was putting back stays, marked as it was."""
    checkout.record()
    green_record.mark_artifacts_replaced(cycle_paths.BUILD_GREEN)
    prior = checkout.green()
    checkout.answer = _answer(_red(kind, message="what it found"), replaced=False)
    with pytest.raises(SystemExit) as stopped:
        run_build.main(argv)
    assert stopped.value.code == "what it found"
    assert _filed_red(cycle, capsys.readouterr().out) == (status, ["what it found"])
    if cycle or kind == "overtaken":
        assert checkout.green() == prior
    else:
        assert not cycle_paths.BUILD_GREEN.exists()


@both_builds
@pytest.mark.parametrize("raised", [False, True])
@pytest.mark.parametrize(
    ("began", "ended", "stands"),
    [("k1", "k1", False), ("k2", "k2", True), ("k1", "k2", True), ("k2", "k1", True)],
    ids=["the green's own sources", "an edit", "edited meanwhile", "an edit put back meanwhile"],
)
def test_a_red_takes_back_a_green_only_over_the_sources_it_began_and_ended_with(
    checkout, argv, raised, began, ended, stands
):
    """What the run failed on may be the edit. An error that is not the program's goes on with its traceback once it is filed by its type and message."""
    prior = checkout.record()
    checkout.edit(kern=began)
    checkout.answer = _answer(_red())

    def edited() -> None:
        checkout.edit(kern=ended)
        if raised:
            raise ValueError("half a file")

    setattr(checkout, "compiling" if raised else "building", edited)
    with pytest.raises(ValueError if raised else SystemExit):
        run_build.main(argv)
    if stands:
        assert checkout.green() == (prior if raised else _marked(prior))
    else:
        assert not cycle_paths.BUILD_GREEN.exists()
    assert _filed_red(False, "") == ("FAILED", ["ValueError: half a file" if raised else "why"])


@both_builds
@pytest.mark.parametrize("when", ["before the key", "after the key"])
def test_a_program_that_does_not_build_is_a_red_with_the_compiler_s_words(
    checkout, monkeypatch, capsys, argv, cycle, when
):
    """The program itself reads the data files' digests for the key, so a source that does not compile can stop a run before it has one. The program has touched nothing, and the green stands."""
    prior = checkout.record()
    error = ams_program.BuildError("the program did not build (blood exited 1):\nerror: a name")
    if when == "before the key":
        monkeypatch.setattr(skip_keys, "run_build_skip_fingerprint", lambda root: _raises(error)())
    else:
        checkout.edit(rune="r2")
        checkout.compiling = _raises(error)
    with pytest.raises(SystemExit) as stopped:
        run_build.main(argv)
    assert stopped.value.code == str(error)
    assert _filed_red(cycle, capsys.readouterr().out) == ("FAILED", [str(error)])
    assert "built" not in dict(checkout.done) and checkout.green() == prior


@both_builds
@pytest.mark.parametrize("prior", [None, "the sources'", "another's"])
def test_a_cycle_s_child_that_passes_leaves_the_green_and_the_check_to_the_cycle(
    checkout, monkeypatch, capsys, argv, prior
):
    """All it does to the record is mark it as one whose files it replaced. An empty run id is a cycle's too."""
    before = None if prior is None else _marked(checkout.record())
    if prior == "another's":
        checkout.edit(kern="k2")
    monkeypatch.setenv(ct.CYCLE_RUN_ENV, "")
    run_build.main(argv)
    assert green_record.read_green_record(cycle_paths.BUILD_GREEN) == before
    assert _checks() == []
    (line,) = [line for line in capsys.readouterr().out.splitlines() if line.startswith(console.CHECK)]
    reported = {"check": "build", "outcome": "green", "status": "green", "failures": []}
    assert json.loads(line.removeprefix(console.CHECK)) == reported


@both_builds
@pytest.mark.parametrize("red", [None, _red()], ids=["green", "red"])
def test_the_check_line_of_a_run_by_hand_carries_its_build_s_phases(checkout, argv, red):
    """The build answers the lines to keep, so a run by hand can be paired with another as a cycle's can."""
    lines = ("[t] enumerate[default] 0.1s", "[t] kernel_build_tables 1.5s structure=5 runes=12")
    checkout.answer = _answer(red, lines=lines)
    if red is None:
        run_build.main(argv)
    else:
        with pytest.raises(SystemExit):
            run_build.main(argv)
    (check,) = _checks()
    assert [phase["label"] for phase in check["inner"]] == ["enumerate[default]", "kernel_build_tables"]
    assert check["inner"][-1]["runes"] == 12


@pytest.mark.parametrize(
    ("prior", "moved", "replaced", "why"),
    [
        ("whole", {}, False, "nothing has moved since the last green build, so that green already stands"),
        ("whole", {"rune": "r2", "kern": "k2"}, True, f"can record a green over them: {RUNE}"),
        (None, {"kern": "k2"}, True, "there is no prior green build for this pass to stand on"),
        (
            "without its files",
            {"kern": "k2"},
            True,
            "the last green build's record names no files to compare",
        ),
    ],
)
def test_a_kern_only_pass_that_can_record_no_green_says_why(checkout, capsys, prior, moved, replaced, why):
    """It answers for the font alone, so it stands on a green over every other input. One that changed nothing over a green's own sources leaves that green as it is."""
    if prior is not None:
        files = dict(checkout.lines) if prior == "whole" else None
        green_record.record_green(cycle_paths.BUILD_GREEN, checkout.key(), files=files)
    before = green_record.read_green_record(cycle_paths.BUILD_GREEN)
    checkout.edit(**moved)
    checkout.answer = _answer(replaced=replaced)
    run_build.main(KERN_ONLY)
    (said,) = [line for line in capsys.readouterr().out.splitlines() if "recorded no green" in line]
    assert said.startswith("[warn] run_build: green, but this pass") and said.endswith(why)
    after = _marked(before) if before is not None and replaced else before
    assert green_record.read_green_record(cycle_paths.BUILD_GREEN) == after
    assert [check["status"] for check in _checks()] == ["green"]


def test_a_kern_edit_a_gate_rejects_leaves_the_green_for_the_pass_that_puts_its_font_back(
    checkout, monkeypatch, cycle
):
    """The rejected font is on disk to look at, so the last passing build's green does not match once the edit is put back: the next pass makes that build's font again, over the same sources, and records its green."""
    checkout.record()
    checkout.edit(kern="k2")
    checkout.answer = _answer(_red(stage="defects", message="1 defect-gate error(s): E-CONTACT"))
    with pytest.raises(SystemExit, match="E-CONTACT"):
        run_build.main(KERN_ONLY)
    assert skip_keys.kern_only_rebuild(checkout.green(), checkout.lines) == [KERN]
    checkout.edit(kern="k1")
    assert checkout.green()["fingerprint"] != checkout.key()
    assert skip_keys.kern_only_rebuild(checkout.green(), checkout.lines) == []
    monkeypatch.delenv(ct.CYCLE_RUN_ENV, raising=False)
    checkout.answer = _answer()
    run_build.main(KERN_ONLY)
    assert checkout.green()["fingerprint"] == checkout.key()


@both_builds
def test_the_printed_summary_counts_the_unmatched_signatures_and_does_not_list_them(checkout, capsys, argv):
    signature = "contact:qsAh:qsBay:y1"
    notes = ["1 of 1 allow-list signatures match no finding"]
    checkout.answer = _answer(summary={"unmatched_allows": [signature], "notes": notes})
    run_build.main(argv)
    printed = capsys.readouterr().out
    assert notes[0] in printed and signature not in printed


@pytest.mark.parametrize(
    ("argv", "stated"),
    [
        ([], []),
        (["--kernel-threads", "3"], ["--kernel-threads=3"]),
        (["--kernel-threads", "0"], ["--kernel-threads=1"]),
        (["--replay-threads", "2"], ["--replay-threads=2"]),
        (["--fresh-tables"], ["--fresh-tables"]),
        (KERN_ONLY, ["--kern-only"]),
    ],
)
def test_each_flag_reaches_the_program_as_its_own_option(checkout, argv, stated):
    """If one arrived as another, every later test would still pass while the cycle sized the wrong stage. A width left out is the program's to choose."""
    run_build.main(argv)
    assert checkout.options == [f"--directory={checkout.out}", "--commit=abc1234", *stated]


def test_a_command_line_that_asks_for_two_kinds_of_run_touches_nothing(checkout, capsys):
    """The program refuses the two together too, but by then the green is marked, and the refusal is a red that takes it back."""
    prior = checkout.record()
    with pytest.raises(SystemExit) as stopped:
        run_build.main([*KERN_ONLY, "--fresh-tables"])
    assert stopped.value.code == 2 and "not allowed with argument" in capsys.readouterr().err
    assert (checkout.done, checkout.green(), _checks()) == ([], prior, [])


class _Killed(BaseException):
    """What ends a run here as a kill would: none of its handlers runs."""


class _Runs:
    """Full builds that overlap, each on a thread of its own, over a `_Checkout`: the program writes the run's name into a table and then into the font, and does between the two what `between` holds for it. `log` is what each wrote, in order. The lock is held through an open file of each run's own, so threads exclude each other as processes do."""

    FILES = ("settlement-every-set.tsv", "Senior-Regular.otf")

    def __init__(self, checkout: _Checkout, monkeypatch: pytest.MonkeyPatch) -> None:
        self.out = checkout.out
        self.out.mkdir()
        self.log: list[tuple[str, str]] = []
        self.between: dict[str, Callable[[], object]] = {}
        self.ended: dict[str, BaseException | None] = {}
        self.said: list[str] = []
        self.waits = threading.Event()
        self.threads: list[threading.Thread] = []
        checkout.building = self._building
        warn = build_lock.console.warn

        def warned(text: str) -> None:
            warn(text)
            if text.startswith("waiting for "):
                self.said.append(text)
                self.waits.set()

        monkeypatch.setattr(build_lock.console, "warn", warned)

    def _building(self) -> None:
        name = threading.current_thread().name
        for nth, file in enumerate(self.FILES):
            if nth:
                self.between.get(name, lambda: None)()
            (self.out / file).write_text(name)
            self.log.append((name, file))

    def start(self, name: str) -> None:
        def body() -> None:
            try:
                run_build.main([])
                self.ended[name] = None
            except BaseException as error:
                self.ended[name] = error

        self.threads.append(threading.Thread(target=body, name=name, daemon=True))
        self.threads[-1].start()

    def start_beside(self, name: str) -> None:
        """Start a run while another holds the lock, and wait until it has said that it waits."""
        self.start(name)
        assert self.waits.wait(60)

    def join(self) -> None:
        """Wait for every run, which a deadlock would leave running."""
        for thread in self.threads:
            thread.join(60)
            assert not thread.is_alive(), f"{thread.name} did not end"


@pytest.mark.parametrize("first", ["the green one", "the killed one"])
def test_a_build_killed_partway_beside_another_leaves_no_green_over_its_files(checkout, monkeypatch, first):
    """Two builds of the same sources overlap, and one is killed once it has replaced a table and before it writes a font. The one that comes second waits. When that is the killed one, the green it found is marked before it writes; when it is the other, its build is whole and its green is over its own files."""
    runs = _Runs(checkout, monkeypatch)
    second = "the killed one" if first == "the green one" else "the green one"
    acts = {"the green one": lambda: None, "the killed one": _raises(_Killed())}
    runs.between[second] = acts[second]
    runs.between[first] = lambda: (runs.start_beside(second), acts[first]())
    runs.start(first)
    runs.join()
    assert isinstance(runs.ended["the killed one"], _Killed) and runs.ended["the green one"] is None
    assert [(runs.out / file).read_text() for file in runs.FILES] == [second, "the green one"]
    assert green_record.artifacts_replaced(checkout.green()) is (second == "the killed one")
    assert (checkout.green()["fingerprint"] == checkout.key()) is (second == "the green one")


@pytest.mark.parametrize("stage", ["replay", "pins"])
def test_a_red_takes_back_what_another_run_vouched_for_beside_it(checkout, stage):
    """Two runs can be there at once when someone deletes the lock's file. The one that finishes first has its green and its Stage A record over files the other then wrote over."""
    vouched = run_build.OUT_DIR / fingerprint.STAGE_A_FILENAME

    def another_passes() -> None:
        vouched.parent.mkdir(exist_ok=True)
        vouched.write_text("the other's\n")
        checkout.record()

    checkout.record()
    checkout.building = another_passes
    checkout.answer = _answer(_red(stage=stage))
    checkout.edit(allow="blessed")
    with pytest.raises(SystemExit):
        run_build.main([])
    assert not vouched.exists()
    record = green_record.read_green_record(cycle_paths.BUILD_GREEN)
    assert record is None or green_record.REPLACED_KEY in record


def test_two_builds_whose_writes_would_interleave_run_one_after_the_other(checkout, monkeypatch):
    """The second waits, says once for what, and takes its key once it holds the lock, so an edit saved while it waited is in its build and its green."""
    runs = _Runs(checkout, monkeypatch)
    runs.between["first"] = lambda: (runs.start_beside("second"), checkout.edit(rune="r2"))
    runs.start("first")
    runs.join()
    assert runs.ended == {"first": None, "second": None}
    assert runs.log == [(name, file) for name in ("first", "second") for file in runs.FILES]
    assert checkout.green()["fingerprint"] == checkout.key() and checkout.green()["files"][RUNE] == "r2"
    (said,) = runs.said
    assert said.startswith(f"waiting for a full build (process {os.getpid()}, started at ")


class _Sweep:
    """What the program answers a `--conform-only` run with: `summary`, or why it `refused` the build, or the `message` it failed with. `key` is gate:conform's, less the maximum length, or None where a build left nothing to key it on. `asked` is each command line the program was started with, and whether the build directory's lock was held."""

    def __init__(self, checkout: _Checkout, monkeypatch: pytest.MonkeyPatch) -> None:
        self.out = checkout.out
        self.summary: dict = {"pass": True, "divergences": 0}
        self.refused: str | None = None
        self.message: str | None = None
        self.key: str | None = "conform"
        self.asked: list[tuple[list[str], bool]] = []
        monkeypatch.setattr(skip_keys, "conform_skip_fingerprint", lambda root, length: self.key_at(length))
        monkeypatch.setattr(skip_keys, "conform_skip_files", lambda root, length: {"class:a": "present"})
        monkeypatch.setattr(build_exec, "follow", self._follow)

    def key_at(self, length: int) -> str | None:
        return None if self.key is None else f"{self.key} at {length}"

    def _follow(self, arguments: Sequence[str], *, pass_fds: Sequence[int], **_named) -> build_exec.Followed:
        *asked, lifeline = arguments
        assert lifeline == f"--lifeline=/dev/fd/{pass_fds[0]}"
        # The other end is this process's alone, and open while the sweep runs.
        assert select.select(pass_fds, [], [], 0) == ([], [], [])
        self.asked.append((asked, _lock_held(self.out)))
        # A corpus build reads beside it.
        with build_lock.reading(self.out):
            pass
        if self.message is not None:
            return build_exec.Followed(1, b"", self.message, ReapedPeaks(None, None))
        summary = None if self.refused is not None else self.summary
        answer = {"format": run_build.CONFORM_FORMAT, "refused": self.refused, "summary": summary}
        return build_exec.Followed(0, json.dumps(answer).encode(), "", ReapedPeaks(None, None))


@pytest.fixture
def sweep(checkout, monkeypatch) -> _Sweep:
    return _Sweep(checkout, monkeypatch)


@pytest.mark.parametrize(
    ("argv", "length", "jobs"),
    [
        ([], skip_keys.CONFORM_MAX_LENGTH_DEFAULT, ac.conform_job_budget(skip_gates=True, skip_corpus=True)),
        (["--jobs", "1", "--conform-max-length", "3"], 3, 1),
        (["--jobs", "0"], skip_keys.CONFORM_MAX_LENGTH_DEFAULT, 1),
    ],
)
def test_a_sweep_records_a_green_of_its_own_for_the_length_it_swept(checkout, sweep, argv, length, jobs):
    """The length is part of the key, so a default other than the cycle's would record a green no cycle matches. A sweep by hand shares the machine with nothing, so its default width is the one the cycle gives an idle machine. It reads one build's files, as one of the readers, and leaves the build's green alone."""
    build = checkout.record()
    run_build.main([*CONFORM_ONLY, *argv])
    where = [f"--root={run_build.REPO_ROOT}", f"--directory={checkout.out}"]
    assert sweep.asked == [(["conform", *where, f"--max-length={length}", f"--jobs={jobs}"], True)]
    assert not _lock_held(checkout.out)
    record = green_record.read_green_record(cycle_paths.CONFORM_GREEN)
    assert record is not None and record["fingerprint"] == sweep.key_at(length)
    assert record["files"] == {"class:a": "present"} and checkout.green() == build
    assert [(check["check"], check["status"]) for check in _checks()] == [("conform", "green")]


@pytest.mark.parametrize(
    ("ends", "status", "said", "stopped"),
    [
        (
            {"summary": {"pass": False, "divergences": 3}},
            "FAILED",
            "conform gate: 3 font-vs-settle divergence(s)",
            "font conformance failed; see conform_summary.json",
        ),
        (
            {"summary": {"pass": False, "divergences": 0}},
            "FAILED",
            "conform gate: pass is false",
            "font conformance failed; see conform_summary.json",
        ),
        (
            {"refused": "the tables are stamped for others"},
            ct.REFUSED_STATUS,
            "the tables are stamped for others",
            None,
        ),
        ({"message": "unit 3 of 75: boom"}, "FAILED", "unit 3 of 75: boom", None),
    ],
    ids=["diverged", "did not pass", "refused", "failed"],
)
def test_a_red_sweep_is_filed_with_why_and_takes_back_a_green_over_the_same_font(
    sweep, capsys, cycle, ends, status, said, stopped
):
    """The program ends a sweep that diverged as it ends a clean one, so the summary says whether the font passed. A run exits with what it filed, less a sweep's own, whose summary the message names. A cycle settles its child's green itself."""
    vars(sweep).update(ends)
    key = sweep.key_at(skip_keys.CONFORM_MAX_LENGTH_DEFAULT)
    green_record.record_green(cycle_paths.CONFORM_GREEN, key)
    with pytest.raises(SystemExit) as exited:
        run_build.main(CONFORM_ONLY)
    assert exited.value.code == (stopped or said)
    assert _filed_red(cycle, capsys.readouterr().out, "conform") == (status, [said])
    assert cycle_paths.CONFORM_GREEN.exists() is cycle


@pytest.mark.parametrize("passed", [True, False])
def test_a_sweep_with_nothing_to_key_it_on_records_no_green_and_clears_any_it_finds_when_it_is_red(
    sweep, capsys, passed
):
    """A build whose behavior classes do not read gives no key (`skip_keys.conform_skip_fingerprint`), so what is on disk may be what the green names."""
    sweep.key = None
    sweep.summary = {"pass": passed, "divergences": 0 if passed else 3}
    green_record.record_green(cycle_paths.CONFORM_GREEN, "another")
    if passed:
        run_build.main(CONFORM_ONLY)
        assert "behavior_classes.json is missing or does not read" in capsys.readouterr().out
    else:
        with pytest.raises(SystemExit):
            run_build.main(CONFORM_ONLY)
    assert cycle_paths.CONFORM_GREEN.exists() is passed
    assert [check["status"] for check in _checks()] == ["green" if passed else "FAILED"]


def test_a_sweep_whose_result_cannot_be_printed_is_a_red(sweep, monkeypatch):
    """The result is printed, evaluated and settled inside the recording scope, so an output pipe closed once the sweep has run leaves a red and no green, whatever the sweep found."""
    green_record.record_green(cycle_paths.CONFORM_GREEN, sweep.key_at(skip_keys.CONFORM_MAX_LENGTH_DEFAULT))

    class Closed(io.StringIO):
        def write(self, _text: str) -> int:
            raise BrokenPipeError(32, "Broken pipe")

    monkeypatch.setattr(sys, "stdout", Closed())
    with pytest.raises(BrokenPipeError):
        run_build.main(CONFORM_ONLY)
    assert _filed_red(False, "", "conform") == ("FAILED", ["BrokenPipeError: [Errno 32] Broken pipe"])
    assert not cycle_paths.CONFORM_GREEN.exists()


@pytest.fixture
def stand_in(checkout, monkeypatch, tmp_path) -> Callable[[str], None]:
    """Puts a Python script in the program's place, whose text each call gives, and runs it as the program is run."""
    path = tmp_path / "ams"
    monkeypatch.setattr(run_build, "build", BUILD)
    monkeypatch.setattr(build_exec, "COMMAND", (str(path),))
    monkeypatch.setattr(skip_keys, "conform_skip_fingerprint", lambda root, length: "conform")
    # Another worker's build of the program itself holds the real one, for as long as the compiler takes.
    monkeypatch.setattr(ams_program, "LOCK_PATH", tmp_path / "relink.lock")

    def put(script: str) -> None:
        path.write_text(f"#!{sys.executable}\nimport json, os, signal, sys, time\n{script}")
        path.chmod(0o755)

    return put


def test_the_program_inherits_the_lock_over_a_marked_green_and_its_lines_are_told(checkout, stand_in, capsys):
    """The build directory's lock then lasts as long as anything that may write there (engine/test_build_lock.py)."""
    checkout.record()
    stand_in(f"""
def is_lock(descriptor):
    try:
        return os.path.samestat(os.fstat(descriptor), os.stat({str(build_lock.lock_path(checkout.out))!r}))
    except OSError:
        return False

print("[phase] held", any(map(is_lock, range(3, 256))), file=sys.stderr)
print("[phase] green", repr(json.load(open({str(cycle_paths.BUILD_GREEN)!r}))["fingerprint"]), file=sys.stderr)
print("[phase]", *sys.argv[1:], file=sys.stderr)
print(json.dumps({{"format": "ams-build/1", "red": None, "replaced": True, "settled": True, "lines": ["[t] readback 0.5s commit=abc1234"], "summary": {{"notes": ["one"]}}, "peaks": None}}))
""")
    run_build.main([])
    told = [line for line in capsys.readouterr().out.splitlines() if line.startswith("[phase]")]
    asked = f"build --root={run_build.REPO_ROOT} --directory={checkout.out} --commit=abc1234"
    assert told == ["[phase] held True", "[phase] green ''", f"[phase] {asked}"]
    assert checkout.green()["fingerprint"] == checkout.key()
    assert [(phase["label"], phase["commit"]) for phase in _checks()[0]["inner"]] == [("readback", "abc1234")]


@both_builds
def test_a_stop_of_the_run_stops_the_program_and_leaves_the_green_marked(
    checkout, stand_in, stop_dispositions, tmp_path, argv
):
    """The program ends itself on the stop it is passed, and the run then files nothing and lets the lock go."""
    prior = checkout.record()
    stopped = tmp_path / "stopped"
    stand_in(f"""
def stop(*_):
    open({str(stopped)!r}, "w").close()
    os._exit(143)

signal.signal(signal.SIGTERM, stop)
os.kill(os.getppid(), signal.SIGTERM)
time.sleep(60)
""")
    with pytest.raises(KeyboardInterrupt):
        run_build.main(argv)
    assert stopped.exists() and not _lock_held(checkout.out)
    assert checkout.green() == _marked(prior) and _checks() == []


@pytest.mark.parametrize(("argv", "command"), [([], "build"), (CONFORM_ONLY, "conform")])
@pytest.mark.parametrize(
    ("script", "said"),
    [
        ("sys.exit('[t] load 0.1s\\nams: no such directory\\nand more')", "no such directory\nand more"),
        ("sys.exit(101)", "the program exited 101 on {command}"),
        ("os.kill(os.getpid(), signal.SIGKILL)", "the program exited -9 on {command}"),
        ("print('{')", "the program's answer to {command} is not one of the form ams-{command}/1"),
        ("print('[]')", "the program's answer to {command} is not one of the form ams-{command}/1"),
        (
            "print(json.dumps({'format': 'ams-build/0'}))",
            "the program's answer to {command} is not one of the form ams-{command}/1",
        ),
    ],
    ids=["an error", "a panic", "killed", "not JSON", "no object", "another form"],
)
def test_a_run_that_gives_no_answer_is_a_red_with_what_ended_it(
    checkout, stand_in, argv, command, script, said
):
    stand_in(script)
    with pytest.raises(SystemExit) as stopped:
        run_build.main(argv)
    said = said.replace("{command}", command)
    assert stopped.value.code == said
    assert _filed_red(False, "", command) == ("FAILED", [said])


def test_a_red_build_of_candidates_is_an_answer_though_it_exits_1(stand_in, tmp_path):
    """`ams build --rune-files` ends by its red, for the person who runs it by hand, with the answer written as any build's."""
    stand_in("""
red = {"kind": "found", "stage": "defects", "message": "1 defect-gate error(s)"}
print(json.dumps({"format": "ams-build/1", "red": red, "replaced": True, "settled": False, "lines": [], "summary": {"defect_errors": ["E-CONTACT"]}, "peaks": None}))
sys.exit("ams: 1 defect-gate error(s)")
""")
    answer = run_build.build_candidates(tmp_path / "runes", tmp_path / "out")
    assert answer.red == run_build.Red("found", "defects", "1 defect-gate error(s)")
    assert answer.summary == {"defect_errors": ["E-CONTACT"]}


def _pass_summaries() -> dict[str, dict]:
    return {
        "pipeline": {"defect_errors": []},
        "manual_pins": {"pass": True, "disagreements": [], "pins_in_scope": 143, "replayed": 143},
    }


@pytest.mark.parametrize(
    ("summary", "fields", "failures"),
    [
        ("pipeline", {}, []),
        (
            "pipeline",
            {"defect_errors": ["E-ANCHOR convention:foo: bad", "E-CONTACT"]},
            ["2 defect-gate error(s): E-ANCHOR convention:foo: bad"],
        ),
        (
            "manual_pins",
            {"pass": False, "disagreements": ["one", "two"]},
            ["Manual-pin gate failed (2 disagreements)"],
        ),
        (
            "manual_pins",
            {"pins_in_scope": 0, "replayed": 0},
            ["Manual-pin gate passed with no pins in scope, which proves nothing about the font"],
        ),
        ("manual_pins", {"replayed": 142}, ["Manual-pin gate replayed 142 of 143 pins in scope"]),
    ],
)
def test_the_build_s_gate_reads_its_two_summaries(summary, fields, failures):
    """The Manual-pin summary's `pass` says only that nothing disagreed, which a gate that replayed nothing satisfies too."""
    summaries = _pass_summaries()
    summaries[summary].update(fields)
    gate = run_build.evaluate_run_build_gate(summaries["pipeline"], summaries["manual_pins"])
    outcome = ("red", "FAILED") if failures else ("green", "green")
    assert (gate.check, gate.outcome, gate.status, gate.failures) == ("build", *outcome, failures)
    assert gate.failed_ids == [] and gate.ok is not bool(failures)


@pytest.mark.parametrize(
    ("summary", "status", "failures"),
    [
        ({"pass": True, "divergences": 0}, "green", []),
        ({"pass": False, "divergences": 3}, "FAILED", ["conform gate: 3 font-vs-settle divergence(s)"]),
        ({"pass": True, "divergences": 3}, "FAILED", ["conform gate: 3 font-vs-settle divergence(s)"]),
        ({"pass": False}, "FAILED", ["conform gate: pass is false"]),
        ({"pass": 1, "divergences": 0}, "FAILED", ["conform gate: pass is false"]),
        ({"pass": True}, "FAILED", ["conform gate: the summary counts no divergences"]),
        ({"pass": True, "divergences": None}, "FAILED", ["conform gate: the summary counts no divergences"]),
        ({"pass": True, "divergences": False}, "FAILED", ["conform gate: the summary counts no divergences"]),
        (
            None,
            "FAILED (no conform_summary.json)",
            ["conform gate: run_build --conform-only wrote no summary"],
        ),
    ],
)
def test_the_sweep_s_gate_passes_only_a_summary_that_says_so_and_counts_no_divergence(
    summary, status, failures
):
    """A divergence names a window and not a test, so there are no failed ids."""
    gate = run_build.evaluate_conform_gate(summary)
    assert (gate.check, gate.status, gate.failures, gate.failed_ids) == ("conform", status, failures, [])
    assert gate.outcome == ("red" if failures else "green")
