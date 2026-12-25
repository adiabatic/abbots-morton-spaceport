"""How the pipeline runs the two subcommands of `ams-build` that start kernels and replace a build's files: `build_exec.follow`, which runs either to its end, `table_build_exec` over `build-tables` and `run_build_exec` over `run`. In most of these tests a shell script stands in for the binary, so what they hold is this side of the boundary: the lines handed on as they come, the message of a run that fails, a run that is stopped and one that has to be killed, the answers taken and the ones refused, and the widths the requests ask for. `TestTheRealBinaries` runs whole builds of the mini fixture. The rest of the binary's side is its own tests' (`engine/build-blood/run_build_tests.blood`, `run_trial_tests.blood` and `run_whole_tests.blood`, and `engine/build-blood/table_build_tests.blood` and `table_command_tests.blood`); `engine/test_run_build_green.py` holds what `run_build.full_run` does with an answer."""

from __future__ import annotations

import json
import os
import signal
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from engine.pipeline import (
    after_tables_exec,
    build_exec,
    conform,
    defects,
    every_set,
    fixtures,
    glyph_chain_exec,
    kernel_exec,
    run_build,
    run_build_exec,
    table,
    table_build_exec,
)
from engine.test_glyph_chain_exec import kernable_spec
from engine.tools import memory_budget, sweep_facts_exec

DIGEST = "a" * 64


@pytest.fixture
def stand_in(monkeypatch, tmp_path):
    """Puts a shell script in the binary's place, whose text each call replaces."""
    path = tmp_path / "ams-build"
    monkeypatch.setattr(build_exec, "BINARY", path)
    # Another worker's build of the binary itself holds the real one, for as long as the compiler takes.
    monkeypatch.setattr(build_exec, "LOCK_PATH", tmp_path / "relink.lock")

    def put(script: str) -> None:
        path.write_text(f"#!/bin/sh\n{script}\n")
        path.chmod(0o755)

    return put


def follow(say=lambda _line: None, *, timeout=30.0, grace=5.0, env=None):
    return build_exec.follow(["run", "request.json"], say=say, timeout=timeout, grace=grace, env=env)


def starts_first(monkeypatch, flag: Path) -> None:
    """Has a run's limit counted from when the stand-in has written `flag`, which it does once its trap is set, however long a loaded machine takes to start it."""
    started = build_exec.spawn

    def spawn(*args, **named):
        process = started(*args, **named)
        while not (flag.exists() and flag.read_text().endswith("\n")):
            time.sleep(0.02)
        return process

    monkeypatch.setattr(build_exec, "spawn", spawn)


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def test_follow_hands_each_line_on_as_it_comes_and_keeps_the_error_message(stand_in, tmp_path):
    """A line reaches `say` while the run is still going: the stand-in waits for the file the first line's `say` writes. The lines from the one that starts with the binary's name on are the message, whatever the status."""
    seen = tmp_path / "seen"
    stand_in(
        f"echo '[phase] one' >&2\nwhile [ ! -e {seen} ]; do sleep 0.02; done\n"
        "echo '[t] two 1.0s' >&2\necho \"$@\"\necho 'ams-build: it broke' >&2\necho '[t] of the message' >&2\nexit 101"
    )
    lines: list[str] = []

    def say(line: str) -> None:
        lines.append(line)
        seen.touch()

    ran = follow(say)
    assert lines == ["[phase] one", "[t] two 1.0s"]
    assert (ran.status, ran.stdout, ran.message) == (
        101,
        b"run request.json\n",
        "it broke\n[t] of the message",
    )
    stand_in("echo $GIVEN")
    assert follow(env={"GIVEN": "this"}).stdout == b"this\n"
    stand_in("kill -KILL $$")
    assert follow().status == -signal.SIGKILL


def test_follow_reads_more_than_a_pipe_holds_from_both_streams(stand_in):
    """Neither stream waits for the other to be read."""
    stand_in(
        "i=0; while [ $i -lt 3000 ]; do echo '[t] a line of some fifty characters, to fill the pipe' >&2; echo \"an answer's line of some fifty characters as well....\"; i=$((i+1)); done"
    )
    lines: list[str] = []
    ran = follow(lines.append)
    assert (len(lines), ran.stdout.count(b"\n"), ran.status) == (3000, 3000, 0)


def test_follow_stops_a_run_past_its_limit_and_kills_one_that_does_not_stop(stand_in, monkeypatch, tmp_path):
    """The stop is a SIGTERM, which a run answers in its own time within the grace; one that ignores it is killed. Either way nothing is left running."""
    pid, stopped = tmp_path / "pid", tmp_path / "stopped"
    stand_in(f"trap 'touch {stopped}; exit 143' TERM\necho $$ >{pid}\nwhile :; do sleep 0.05; done")
    starts_first(monkeypatch, pid)
    with pytest.raises(build_exec.RunError, match="gave no answer within 1 seconds on run"):
        follow(timeout=1.0, grace=60.0)
    assert stopped.exists() and not alive(int(pid.read_text()))
    pid.unlink()
    stand_in(f"trap '' TERM\necho $$ >{pid}\nwhile :; do sleep 0.05; done")
    began = time.monotonic()
    with pytest.raises(build_exec.RunError):
        follow(timeout=1.0, grace=0.5)
    assert time.monotonic() - began < 60 and not alive(int(pid.read_text()))


@pytest.mark.parametrize("why", ["past its limit", "a line that cannot be said"])
def test_a_stop_while_a_run_is_being_stopped_kills_one_that_does_not_stop(
    stand_in, stop_dispositions, monkeypatch, tmp_path, why
):
    """The stop lands in the wait a run is given to end in after its SIGTERM, which this one ignores."""
    pid = tmp_path / "pid"
    stand_in(f"trap '' TERM\necho '[phase] one' >&2\necho $$ >{pid}\nwhile :; do sleep 0.05; done")
    starts_first(monkeypatch, pid)
    waited = build_exec.exited_by

    def stopped_in_the_grace(process, deadline):
        if deadline - time.monotonic() > 100:
            os.kill(os.getpid(), signal.SIGTERM)
        return waited(process, deadline)

    monkeypatch.setattr(build_exec, "exited_by", stopped_in_the_grace)

    def say(_line: str) -> None:
        if why != "past its limit":
            raise ValueError("the terminal is gone")

    with pytest.raises(KeyboardInterrupt):
        follow(say, timeout=1.0, grace=600.0)
    assert not alive(int(pid.read_text()))


def test_a_line_that_is_long_in_the_saying_is_not_taken_for_a_pipe_held_open(stand_in, monkeypatch):
    """A paused terminal holds a line for as long as its user likes, after the run has ended too."""
    monkeypatch.setattr(build_exec, "DRAIN_SECONDS", 0.2)
    stand_in("echo '[phase] one' >&2\necho '[phase] two' >&2")
    lines: list[str] = []

    def say(line: str) -> None:
        time.sleep(1.0)
        lines.append(line)

    assert follow(say).status == 0
    assert lines == ["[phase] one", "[phase] two"]


def test_follow_stops_a_run_whose_lines_cannot_be_said(stand_in, tmp_path):
    """The exception `say` raises is the call's, and the run is stopped, not waited out."""
    pid = tmp_path / "pid"
    stand_in(f"echo $$ >{pid}\necho '[phase] one' >&2\nwhile :; do sleep 0.05; done")

    def say(_line: str) -> None:
        raise ValueError("the terminal is gone")

    with pytest.raises(ValueError, match="the terminal is gone"):
        follow(say)
    assert not alive(int(pid.read_text()))


@pytest.mark.parametrize("name", ["SIGINT", "SIGTERM", "SIGHUP"])
def test_follow_passes_a_stop_of_this_process_on(stand_in, stop_dispositions, tmp_path, name):
    """A stop that reaches this process alone stops the run too, and is a `KeyboardInterrupt` here."""
    pid, stopped = tmp_path / "pid", tmp_path / "stopped"
    stand_in(f"trap 'touch {stopped}; exit 143' TERM\necho $$ >{pid}\nwhile :; do sleep 0.05; done")

    def stop() -> None:
        while not pid.exists() or not pid.read_text().strip():
            time.sleep(0.02)
        os.kill(os.getpid(), getattr(signal, name))

    thread = threading.Thread(target=stop, daemon=True)
    thread.start()
    with pytest.raises(KeyboardInterrupt):
        follow()
    thread.join(5)
    assert stopped.exists() and not alive(int(pid.read_text()))


def table_answer(**changes) -> dict:
    entry = {
        "config": "default",
        "digest": DIGEST,
        "route": "base",
        "reason": "first",
        "wrote": "base",
        "windows_bytes": 3,
    }
    answer = {
        "format": table_build_exec.ANSWER_FORMAT,
        "reused": False,
        "why": "no record",
        "configs": [entry, {**entry, "config": "ss03"}],
        "lines": ["[t] kernel_build_tables 1.0s"],
        "kernel": None,
        "driver": None,
        "pending": {"any": "thing"},
    }
    return {**answer, **changes}


def answering(document: object) -> str:
    return f"cat <<'END'\n{json.dumps(document)}\nEND"


def test_a_table_build_decodes_its_answer_and_refuses_any_other(stand_in):
    """The digests by configuration, the check line's lines and the record to settle. An answer over other tables, one of another form and a run that exits 1 raise, the last with the binary's message."""
    request = {"configs": ["default", "ss03"], "seconds": {"kernel": 5.0}}
    stand_in(answering(table_answer()))
    answer = table_build_exec.build(request, say=lambda _line: None)
    assert answer == table_build_exec.Answer(
        False,
        {"default": DIGEST, "ss03": DIGEST},
        ("[t] kernel_build_tables 1.0s",),
        {"any": "thing"},
    )
    first = table_answer()["configs"][0]
    for other in (
        table_answer(configs=[first]),
        table_answer(configs=[first, {**first, "config": "ss03", "digest": "short"}]),
        table_answer(format="ams-table-build/2"),
        {**table_answer(), "more": 1},
        dict(reversed(table_answer().items())),
    ):
        stand_in(answering(other))
        with pytest.raises(table_build_exec.TableBuildError):
            table_build_exec.build(request, say=lambda _line: None)
    stand_in("echo 'ams-build: the kernel exited 1 on build-tables: it broke' >&2; exit 1")
    with pytest.raises(
        table_build_exec.TableBuildError, match="exited 1 on build-tables: the kernel exited 1"
    ):
        table_build_exec.build(request, say=lambda _line: None)


def test_a_settle_says_whether_it_recorded(stand_in, tmp_path):
    answer = {"format": table_build_exec.SETTLE_ANSWER_FORMAT, "recorded": True, "why": None}
    for recorded in (True, False):
        stand_in(answering({**answer, "recorded": recorded}))
        assert table_build_exec.settle(tmp_path, {"spec": "s"}, {}, say=lambda _line: None) is recorded
    stand_in(answering({"recorded": True}))
    with pytest.raises(table_build_exec.TableBuildError):
        table_build_exec.settle(tmp_path, {"spec": "s"}, {}, say=lambda _line: None)


# What a passing run into the directory `/build` answers of its fonts and of what its processes held.
SUMMARY: dict[str, Any] = {
    **dict.fromkeys(after_tables_exec.SUMMARY_KEYS, 3),
    "configs": list(conform.SETTLEMENT_CONFIGS),
    "rules_per_config": dict.fromkeys(conform.SETTLEMENT_CONFIGS, 3),
    **{key: [] for key in glyph_chain_exec.DEFECT_SUMMARY_KEYS},
    "variation_sequences": [],
    "font": "/build/Senior-Regular.otf",
    "bold_font": "/build/Senior-Bold.otf",
}
HELD = {"resident": 70, "footprint": None}
PEAKS = {
    "outgoing": HELD,
    "tables": None,
    "replay": {"walks": 2, **HELD},
    "witnesses": HELD,
    "walks": {"default": HELD},
    "driver": HELD,
}


def run_answer(red: dict | None = None, **changes) -> dict:
    stages = dict.fromkeys(run_build_exec.STAGES, "passed")
    if red is not None:
        stages[red["stage"]] = "failed" if red["class"] is None else "refused"
    answer = {
        "format": run_build_exec.ANSWER_FORMAT,
        "red": red,
        "stages": stages,
        "replaced": red is None or red["stage"] != "outgoing",
        "summary": SUMMARY if red is None else None,
        "outgoing": None,
        "tables": None,
        "lines": ["[t] kernel_build_tables 1.0s"],
        "phases": [],
        "peaks": PEAKS,
        "pending": {"any": "thing"} if red is None else None,
    }
    return {**answer, **changes}


def red_of(stage: str, name: str | None, **changes) -> dict:
    return {
        "stage": stage,
        "class": name,
        "bucket": None,
        "message": "it is wrong",
        "issues": None,
        **changes,
    }


def decoded(document: object) -> run_build_exec.Answer:
    return run_build_exec.decode_answer(f"{json.dumps(document)}\n".encode(), Path("/build"))


@pytest.fixture
def configurations_alone(monkeypatch):
    """A build that makes the settlement configurations' tables and not `every-set`, whatever `every_set.ASKED` is."""
    monkeypatch.setattr(every_set, "ASKED", False)


@pytest.mark.usefixtures("configurations_alone")
def test_a_runs_answer_is_taken_passed_or_red():
    """A pass has its summary and its record to settle. A red has its stage and message; it is a finding when it names a class, whose name goes before the message for the classes whose messages do not say what refused."""
    passed = decoded(run_answer())
    assert passed.red is None and passed.replaced and passed.summary == SUMMARY
    assert (passed.lines, passed.pending) == (("[t] kernel_build_tables 1.0s",), {"any": "thing"})
    outgoing = decoded(run_answer(red_of("outgoing", "SettlementError", bucket="b")))
    assert not outgoing.replaced and outgoing.red is not None
    assert (outgoing.red.finding, outgoing.red.bucket, outgoing.red.text) == (True, "b", "it is wrong")
    chain = decoded(run_answer(red_of("glyph_chain", "GlyphChainError"))).red
    assert chain is not None and chain.text == "GlyphChainError: it is wrong"
    kern = decoded(run_answer(red_of("glyph_chain", "KernError", issues=[["code", "text"]]))).red
    assert kern is not None and kern.issues == (("code", "text"),)
    failed = decoded(run_answer(red_of("replay", None))).red
    assert failed is not None and not failed.finding


@pytest.mark.parametrize(
    "answer",
    [
        run_answer(format="ams-run-build/2"),
        run_answer(replaced=False),
        run_answer(summary=None),
        run_answer(stages={"outgoing": "passed"}),
        run_answer(stages={**dict.fromkeys(run_build_exec.STAGES, "passed"), "replay": "failed"}),
        run_answer(red_of("outgoing", "SettlementError"), replaced=True),
        run_answer(red_of("tables", None), replaced=False),
        run_answer(red_of("tables", None), pending={"any": "thing"}),
        run_answer(red_of("tables", None), summary=SUMMARY),
        run_answer(red_of("tables", None), stages=dict.fromkeys(run_build_exec.STAGES, "passed")),
        run_answer(red_of("tables", None, message=None)),
        run_answer(red_of("glyph_chain", "KernError")),
        run_answer(red_of("glyph_chain", "EmitError", issues=[["code", "text"]])),
        *(
            run_answer(red_of("glyph_chain", "KernError", issues=issues))
            for issues in ([["a"]], [1], [["a", 1]], ["ab"], "ab")
        ),
        run_answer(
            red_of("tables", None),
            stages={**dict.fromkeys(run_build_exec.STAGES, "passed"), "tables": "failed", "replay": "fine"},
        ),
        run_answer(lines=[1]),
        *(
            run_answer(peaks={**PEAKS, **peaks})
            for peaks in (
                {"driver": None},
                {"driver": {"resident": "70", "footprint": None}},
                {"replay": HELD},
                {"replay": {"walks": 0, **HELD}},
                {"walks": None},
                {"more": HELD},
            )
        ),
        *(
            run_answer(summary={**SUMMARY, **summary})
            for summary in (
                {"defect_errors": None},
                {"configs": ["default"], "rules_per_config": {"default": 3}},
                {"kern_rules": True},
                {"font": "/elsewhere/Senior-Regular.otf"},
                {"more": 1},
            )
        ),
        run_answer(summary={key: value for key, value in SUMMARY.items() if key != "defect_errors"}),
        {**run_answer(), "more": 1},
        [],
    ],
)
@pytest.mark.usefixtures("configurations_alone")
def test_an_answer_of_another_form_is_refused(answer):
    with pytest.raises(run_build_exec.RunBuildError):
        decoded(answer)


@pytest.mark.parametrize(
    ("written", "instead"),
    [
        (b'"defect_errors": []', b'"defect_errors": ["qsAh"], "defect_errors": []'),
        (b"kernel_build_tables", b"kernel_build_\xff"),
        (b"\n", b""),
        (b"\n", b"\n\n"),
    ],
    ids=["a field twice", "not UTF-8", "no line", "two lines"],
)
@pytest.mark.usefixtures("configurations_alone")
def test_an_answer_that_is_not_one_line_of_plain_json_is_refused(written, instead):
    """A field given twice would hide its first value, and text that is not UTF-8 is not what the binary wrote."""
    text = f"{json.dumps(run_answer())}\n".encode()
    assert run_build_exec.decode_answer(text, Path("/build")).red is None
    assert text.count(written) == 1
    with pytest.raises(run_build_exec.RunBuildError):
        run_build_exec.decode_answer(text.replace(written, instead), Path("/build"))


@pytest.fixture
def request_over_the_mini(monkeypatch, tmp_path):
    """A run's request over the mini fixture, written with every width this machine's."""
    dump = tmp_path / "spec.json"
    dump.write_text("{}")

    def written(**changes) -> dict:
        given = {
            "record": {"structure": "s"},
            "reuse": table_build_exec.Reuse({"spec": "s"}),
            "structure": "s",
            "runes": {},
            "allow": (),
            "commit": None,
        }
        return run_build_exec.request_document(
            fixtures.mini_spec(), dump, tmp_path / "build", "stamp", **{**given, **changes}
        )

    return written


@pytest.mark.usefixtures("configurations_alone")
def test_a_run_with_no_answer_raises_and_says_how_it_ended(stand_in, request_over_the_mini, tmp_path):
    """An exit of 1, a panic's 101, a stop's 128 and its number, a kill, an exit of 0 with no answer, and one with an answer and an error message. A run that answers gets the allocator environment of the kernel's verbs."""
    request = request_over_the_mini()
    fonts = {key: str(tmp_path / "build" / Path(SUMMARY[key]).name) for key in ("font", "bold_font")}
    passed = run_answer(summary={**SUMMARY, **fonts})
    for script, said in (
        ("echo 'ams-build: no room' >&2; exit 1", "exited 1 on run: no room"),
        ("exit 101", "exited 101 on run"),
        ("echo 'ams-build: stopped by SIGTERM' >&2; exit 143", "exited 143 on run: stopped by SIGTERM"),
        ("kill -KILL $$", "was killed by signal 9 on run"),
        ("exit 0", "docs do not specify"),
        (f"{answering(passed)}\necho 'ams-build: it broke' >&2", "an error on a clean run exit: it broke"),
    ):
        stand_in(script)
        with pytest.raises(run_build_exec.RunBuildError, match=said):
            run_build_exec.run(request, say=lambda _line: None)
    stand_in(f"env | grep '^MallocLargeCache' >&2\n{answering(passed)}")
    lines: list[str] = []
    assert run_build_exec.run(request, say=lines.append).red is None
    assert lines == [
        f"{name}={value}"
        for name, value in (kernel_exec._allocator_environment() or {}).items()
        if name == "MallocLargeCache"
    ]


def test_the_parts_of_a_request_agree(request_over_the_mini):
    """Each part names the same kernel, dump, directory, configurations, stamp and modes, which the binary refuses to find otherwise."""
    request = request_over_the_mini()
    outgoing, tables, gates, after = (
        request[name] for name in ("outgoing", "tables", "gates", "after_tables")
    )
    for key in ("kernel", "relink_lock", "spec"):
        assert outgoing[key] == tables[key] == gates[key]
    assert tables["directory"] == gates["directory"]
    assert tables["configs"] == gates["configs"] == list(conform.SETTLEMENT_CONFIGS)
    assert outgoing["configs"] == list(conform.ACCEPTANCE_CONFIGS)
    assert tables["inputs"] == gates["inputs"] == after["chain"]["inputs"] == "stamp"
    assert after["ship"] is None and gates["shipped"] is None
    assert (
        after["chain"]["emit"]["answered"] == ["emitted_order", "plan"] and after["chain"]["emit"]["contexts"]
    )


class TestWidths:
    @pytest.fixture(autouse=True)
    def _machine(self, monkeypatch):
        """Forty cores, and none of the variables that state a width."""
        for module in (run_build_exec, table_build_exec):
            monkeypatch.setattr(module, "usable_cores", lambda: 40)
        for name in ("AMS_LIGATURE_OUTGOING_THREADS", "AMS_REPLAY_THREADS", "AMS_KERNEL_THREADS"):
            monkeypatch.delenv(name, raising=False)

    def test_the_outgoing_checks_width_is_memory_capped_at_the_cores(self, monkeypatch):
        worker = run_build_exec.LIGATURE_OUTGOING_WORKER_BYTES
        roomy = 1 << 45
        assert run_build_exec.outgoing_threads(total_bytes=roomy) == 40
        assert (
            run_build_exec.outgoing_threads(total_bytes=memory_budget.RESERVE_FLOOR_BYTES + 3 * worker) == 3
        )
        assert run_build_exec.outgoing_threads(total_bytes=1) == 1
        monkeypatch.setenv("AMS_LIGATURE_OUTGOING_THREADS", "50")
        assert run_build_exec.outgoing_threads(total_bytes=1) == 50
        monkeypatch.setenv("AMS_LIGATURE_OUTGOING_THREADS", "0")
        assert run_build_exec.outgoing_threads() == 1
        monkeypatch.setenv("AMS_LIGATURE_OUTGOING_THREADS", "many")
        with pytest.raises(RuntimeError, match="is not a width"):
            run_build_exec.outgoing_threads()

    def test_the_replays_width_is_its_own(self, monkeypatch):
        """With none stated it is `kernel_exec.replay_threads_default`'s, and `AMS_KERNEL_THREADS` does not move it. A stated one is capped at the configurations and the cores."""
        count = len(conform.SETTLEMENT_CONFIGS)
        monkeypatch.setenv("AMS_KERNEL_THREADS", "1")
        assert run_build_exec.replay_threads(None) == min(kernel_exec.replay_threads_default(), count)
        assert run_build_exec.replay_threads(99) == count
        monkeypatch.setattr(run_build_exec, "usable_cores", lambda: 2)
        assert run_build_exec.replay_threads(99) == 2
        assert run_build_exec.replay_threads(1) == 1

    def test_a_core_bound_stage_takes_a_thread_a_configuration(self, monkeypatch):
        monkeypatch.setenv("AMS_KERNEL_THREADS", "1")
        assert run_build_exec.core_bound_threads(6) == 6
        monkeypatch.setattr(run_build_exec, "usable_cores", lambda: 2)
        assert [run_build_exec.core_bound_threads(count) for count in (6, 1, 0)] == [2, 1, 1]

    def test_the_table_builds_width_is_the_kernels(self, monkeypatch):
        """A stated width is capped at the configurations and the cores; otherwise the kernel's memory-derived one is asked for the configurations built, and for whether each is enumerated from scratch."""
        asked = []

        def derived(**given):
            asked.append(given)
            return 3

        monkeypatch.setattr(kernel_exec, "kernel_threads_default", derived)
        count = len(conform.SETTLEMENT_CONFIGS)
        assert table_build_exec.table_build_threads(None) == 3
        assert table_build_exec.table_build_threads(None, 2, from_scratch=True) == 3
        assert asked == [{"configs": count, "from_scratch": False}, {"configs": 2, "from_scratch": True}]
        assert table_build_exec.table_build_threads(99) == count
        monkeypatch.setattr(table_build_exec, "usable_cores", lambda: 2)
        assert table_build_exec.table_build_threads(99) == 2

    def test_the_request_states_the_widths(self, request_over_the_mini):
        request = request_over_the_mini(kernel_threads=1, replay_width=2, scratch_beside_default=1)
        assert (request["tables"]["threads"], request["tables"]["scratch_beside_default"]) == (1, 1)
        tables = len(every_set.tables(conform.SETTLEMENT_CONFIGS))
        assert request["gates"]["threads"] == {"replay": 2, "witnesses": tables, "walks": tables}


def _files(directory: Path) -> dict[str, bytes]:
    return {path.name: path.read_bytes() for path in sorted(directory.iterdir()) if path.is_file()}


class TestTheRealBinaries:
    """Builds of the mini fixture by the real binaries, from the request a bare run writes (`run_build.run_request`), which the build package's own tests run over a stand-in for the kernel."""

    @pytest.fixture(scope="class")
    def builds(self, tmp_path_factory):
        """A build into an empty directory and its answer, that directory's files, and a second build over them under another stamp, once the first has its table-reuse record as a green run leaves it."""
        table_build_exec.ensure_built()
        spec = kernable_spec()
        directory = tmp_path_factory.mktemp("run") / "build"
        directory.mkdir()

        def build(inputs: str) -> tuple[dict, run_build_exec.Answer, list[str]]:
            request = run_build.run_request(spec, directory, inputs, commit="0123abcd")
            said: list[str] = []
            return request, run_build_exec.run(request, say=said.append), said

        request, first, said = build("first")
        files = _files(directory)
        assert table_build_exec.settle(
            directory, request["tables"]["reuse"]["lines"], first.pending, say=said.append
        )
        _request, second, again = build("second")
        return spec, directory, (first, said, files), (second, again)

    def test_a_build_makes_what_a_table_build_and_an_after_tables_run_make(self, builds, tmp_path):
        spec, _directory, (answer, said, files), _second = builds
        assert answer.red is None and answer.replaced, answer.red
        apart = tmp_path / "apart"
        table_build_exec.build_tables(spec, apart, "first")
        after = after_tables_exec.run(
            spec,
            apart,
            conform.SETTLEMENT_CONFIGS,
            "first",
            apart,
            namer_dots=glyph_chain_exec.namer_dot_glyphs(),
            allow=defects.read_allow(run_build.CONTACT_ALLOW_YAML),
            commit="0123abcd",
            inventory=True,
            say=lambda _line: None,
        )
        assert answer.summary == json.loads(
            json.dumps(after.summary).replace(json.dumps(str(apart))[1:-1], str(builds[1]))
        )
        gates = {"replay_summary.json", "witness_summary.json", "emitted_order_summary.json"}
        separate = _files(apart)
        assert set(files) == set(separate) | gates
        naming_the_directory = {"pipeline_summary.json", "readback_summary.json"}
        for name, data in separate.items():
            if name not in naming_the_directory:
                assert files[name] == data, name
        assert all(json.loads(files[name])["pass"] is True for name in gates)
        assert "[phase] readback" in said and any(line.startswith("[t] kernel_build_tables") for line in said)

    def test_a_second_build_of_the_same_sources_reuses_the_tables_and_walks_no_text(self, builds):
        _spec, directory, (first, _said, before), (second, said) = builds
        assert second.red is None and second.summary == first.summary
        (line,) = [line for line in second.lines if line.startswith("[t] kernel_build_tables")]
        assert "reused=true" in line and not any("enumerate[" in line for line in said)
        after = _files(directory)
        moved = {name for name in before if before[name] != after.get(name)}
        assert {name for name in moved if name.endswith((".otf", ".tsv", ".fea"))} == set()
        for config in conform.SETTLEMENT_CONFIGS:
            assert table.read_windows_head(directory, config)[0] == "second"
        record = json.loads(after["replay_summary.json"])
        assert record["pass"] is True and record["walked"] is False

    def test_a_build_over_reused_tables_leaves_the_files_of_one_that_makes_them_again(self, builds, tmp_path):
        """Two builds into one directory, the second under another stamp, whose tables the one reuses and the other's kernel makes again."""
        spec, reused, _first, (second, _said) = builds
        made = tmp_path / "made"
        made.mkdir()
        for inputs in ("first", "second"):
            request = run_build.run_request(spec, made, inputs, commit="0123abcd", fresh_tables=True)
            assert run_build_exec.run(request, say=lambda _line: None).red is None
        assert second.red is None and request["tables"]["reuse"]["force"]
        ours, theirs = _files(reused), _files(made)
        # The record the first build was settled under, which no build writes before its caller's gates have passed.
        assert set(ours) - set(theirs) <= {run_build.TABLE_REUSE_FILENAME}
        assert set(theirs) <= set(ours)
        # The replay's says which texts it walked, and the build over reused tables walked none.
        differ = {name for name, data in theirs.items() if ours[name] != data}
        assert differ <= {"pipeline_summary.json", "readback_summary.json", "replay_summary.json"}
        for name in ("pipeline_summary.json", "readback_summary.json"):
            assert theirs[name].replace(str(made).encode(), str(reused).encode()) == ours[name], name

    def test_a_red_answers_its_message_and_leaves_the_rest_of_its_build(self, tmp_path):
        """The mini fixture as it is, whose ·May keeps an exit no unjoined cell may keep, is a red of the glyph chain, by when the tables are in place and hold what they should."""
        directory = tmp_path / "build"
        directory.mkdir()
        spec = fixtures.mini_spec()
        request = run_build.run_request(spec, directory, "stamp", commit=None, fresh_tables=True)
        answer = run_build_exec.run(request, say=lambda _line: None)
        assert answer.red is not None and answer.red.stage == "glyph_chain" and answer.red.finding
        assert "qsMay" in answer.red.message and answer.replaced
        assert {name: answer.stages[name] for name in ("outgoing", "tables", "replay", "witnesses")} == (
            dict.fromkeys(("outgoing", "tables", "replay", "witnesses"), "passed")
        )
        assert not (directory / after_tables_exec.REGULAR_FONT).exists()
        assert table.read_windows_head(directory, "default")[0] == "stamp"


@pytest.mark.usefixtures("configurations_alone")
class TestTheTableThatIsNoConfiguration:
    """`every_set`: nothing of it is in a request or an answer until `every_set.ASKED` is on, and then all of it is, and an answer that does not say what was asked is refused either way."""

    def test_no_request_names_it_while_it_is_not_asked_for(self, request_over_the_mini):
        assert "every" not in json.dumps(request_over_the_mini())
        with pytest.raises(run_build_exec.RunBuildError, match="answered that it shipped 'every-set'"):
            decoded(run_answer(ships=every_set.TABLE))
        with pytest.raises(run_build_exec.RunBuildError, match="answered that it shipped None"):
            decoded(run_answer(ships=None))
        with pytest.raises(run_build_exec.RunBuildError, match="every_set_rules"):
            decoded(run_answer(summary={**SUMMARY, "every_set_rules": 4}))

    def test_a_request_that_asks_for_it_asks_for_all_of_it_and_its_answer_says_so(
        self, monkeypatch, request_over_the_mini
    ):
        monkeypatch.setattr(run_build_exec, "usable_cores", lambda: 1)
        monkeypatch.setenv("AMS_KERNEL_THREADS", "1")
        plain = request_over_the_mini()
        monkeypatch.setattr(every_set, "ASKED", True)
        request = request_over_the_mini()
        assert request["tables"].pop("every_set") is request["gates"].pop("every_set") is True
        chain = request["after_tables"]["chain"]
        assert chain["emit"].pop("ships") == every_set.TABLE
        named = chain["tables"].pop()
        assert named["config"] == every_set.TABLE
        assert {Path(named[key]).name for key in ("head", "head_file", "joins")} == {
            "windows-every-set.tsv.gz.head",
            "windows-every-set.head.json.gz",
            "joins-every-set.tsv",
        }
        assert request == plain
        summary = {**SUMMARY, "every_set_rules": 4}
        shipped = {"ships": every_set.TABLE, "summary": summary}
        passed = decoded(run_answer(**shipped))
        assert passed.red is None and passed.summary == summary
        for answer in (run_answer(summary=summary), run_answer(ships=every_set.TABLE)):
            with pytest.raises(run_build_exec.RunBuildError):
                decoded(answer)
        # A red run made no font, and says of none that it shipped.
        red = red_of("replay", "ReplayDisagreement")
        assert decoded(run_answer(red)).red is not None
        with pytest.raises(run_build_exec.RunBuildError, match="was asked to ship None"):
            decoded(run_answer(red, ships=every_set.TABLE))

    def test_the_second_replays_peaks_are_taken_from_a_run_that_was_asked(self, monkeypatch):
        """They stand after the first replay's, in its form, and a run that walked no text of a combination gives none."""

        def answered(**peaks: Any) -> run_build_exec.Answer:
            first, last = list(PEAKS.items())[:3], list(PEAKS.items())[3:]
            shipped = {"ships": every_set.TABLE, "summary": {**SUMMARY, "every_set_rules": 4}}
            return decoded(
                run_answer(
                    peaks=dict([*first, *peaks.items(), *last]), **(shipped if every_set.ASKED else {})
                )
            )

        walked = {"walks": 2, **HELD}
        with pytest.raises(run_build_exec.RunBuildError):
            answered(combinations=walked)
        monkeypatch.setattr(every_set, "ASKED", True)
        assert answered().peaks == PEAKS
        assert answered(combinations=walked).peaks["combinations"] == walked
        for wrong in (None, HELD, {"walks": 0, **HELD}):
            with pytest.raises(run_build_exec.RunBuildError):
                answered(combinations=wrong)
        misplaced = {**PEAKS, "combinations": walked}
        with pytest.raises(run_build_exec.RunBuildError):
            decoded(
                run_answer(peaks=misplaced, ships=every_set.TABLE, summary={**SUMMARY, "every_set_rules": 4})
            )

    def test_a_run_that_makes_it_has_a_thread_for_it_and_the_time_its_checks_take(
        self, monkeypatch, request_over_the_mini
    ):
        """The checks that take a table a thread have one more, and the limit of the whole run holds its walk and the second replay."""
        monkeypatch.setattr(run_build_exec, "usable_cores", lambda: 64)
        plain = request_over_the_mini()
        configs = len(conform.SETTLEMENT_CONFIGS)
        assert plain["gates"]["threads"]["witnesses"] == plain["gates"]["threads"]["walks"] == configs
        limit = run_build_exec._seconds(plain)
        monkeypatch.setattr(every_set, "ASKED", True)
        request = request_over_the_mini()
        threads, seconds = request["gates"]["threads"], request["gates"]["seconds"]
        assert threads["witnesses"] == threads["walks"] == configs + 1
        assert run_build_exec._seconds(request) == limit + seconds["walk"] + seconds["replay"]

    def test_the_facts_of_a_sweep_read_it(self, monkeypatch, tmp_path):
        """The font holds cells that only a combination of the stylistic sets reaches, which no configuration's table names."""

        def tables() -> list[str]:
            request = sweep_facts_exec.request_document(
                fixtures.mini_spec(),
                tmp_path,
                conform.SETTLEMENT_CONFIGS,
                "stamp",
                tmp_path / "font.otf",
                None,
                tmp_path / "facts.json",
            )
            return [entry["config"] for entry in request["tables"]]

        assert tables() == list(conform.SETTLEMENT_CONFIGS)
        monkeypatch.setattr(every_set, "ASKED", True)
        assert tables() == [*conform.SETTLEMENT_CONFIGS, every_set.TABLE]

    def test_a_run_over_fewer_tables_is_never_asked_for_it(self, monkeypatch):
        monkeypatch.setattr(every_set, "ASKED", True)
        assert every_set.tables(["default"]) == ["default"] and every_set.field(["default"]) == {}
        assert every_set.tables(conform.SETTLEMENT_CONFIGS) == [*conform.SETTLEMENT_CONFIGS, every_set.TABLE]
