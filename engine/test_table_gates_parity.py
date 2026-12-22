"""`ams-build table-gates` (`engine/build-rs/src/table_gates.rs`), the checks a build makes of its tables alone, and `ams-build ligature-outgoing` (`engine/build-rs/src/outgoing.rs`), held to the Python they stand beside, `run_build._run_table_gates` and `ligature_outgoing_check.validate_ligature_outgoing`, through `engine/tools/table_gates_parity.py`:

- over tables the kernel builds of the pipeline's mini fixture, every case the tool runs, the doctored tables, certificates, orders and records among them, ends the same on both sides: the three summaries byte for byte, the finding or the failure, the lines and the writes; and `--plan` picks the families, the imports digest and the rune closure the Python does for each rune moved alone;
- over a clone of a build directory whose own record narrows the replay, the same, and a record that would walk every text is refused;
- every call `engine/test_ligature_outgoing_check.py` makes of the outgoing check, those over edited copies of the real alphabet among them, answers the same on both sides, and the crate's fixtures of the synthetic ones are what the Python answers;
- the tool itself: a difference it prints fails it, an answer outside the specification is refused, the directories it reads may not overlap the one it writes, nor be reached through a link under it, and its watchdog reaches the gates.

The crate's own tests hold what the real kernel cannot be made to do (`engine/build-rs/tests/table_gates.rs`, over a stand-in for it), and the fault kit's alphabets are the tool's to run, not the suite's.

Every test that runs a binary takes `one_run`: an exclusive lock under the run's shared temporary directory, which every xdist worker sees, so one comparison of these tests runs at a time across the whole run.
"""

from __future__ import annotations

import functools
import json
import subprocess
import sys
from collections.abc import Iterator

import pytest

from engine.pipeline import build_exec, fixtures, kernel_exec, run_build
from engine.review import store_lock
from engine.tools import parity_harness as harness
from engine.tools import table_gates_parity as parity

FIXTURE_WRITER = run_build.REPO_ROOT / "engine/build-rs/tests/fixtures/make_outgoing_fixtures.py"


@pytest.fixture
def one_run(tmp_path_factory, request) -> Iterator[None]:
    """Hold the run-wide lock for the length of a test, as the module docstring says, both binaries built before it."""
    basetemp = tmp_path_factory.getbasetemp()
    root = basetemp.parent if hasattr(request.config, "workerinput") else basetemp
    build_exec.ensure_built()
    kernel_exec.ensure_built()
    with store_lock.hold_flock(root / "table-gates-parity-one.lock"):
        yield


def test_every_case_over_the_mini_fixture_ends_the_same_on_both_sides(one_run, tmp_path):
    compared = list(parity.run_alphabet("mini", fixtures.mini_spec(), tmp_path))
    assert {label: differences for label, differences in compared if differences} == {}
    labels = [label for label, _ in compared]
    assert labels[:3] == ["every text", "nothing moved", "one rune moved"]
    assert labels[-1] == "each rune moved alone, planned"
    assert len(labels) == len(set(labels)) == len(list(parity.alphabet_cases(fixtures.mini_spec()))) + 1


def test_a_build_directory_is_compared_as_its_record_narrows_it(one_run, monkeypatch, tmp_path):
    """The tool's run over a build directory, here the mini fixture's tables with the record of a passing replay, compares over clones of it with a rune moved, leaves the directory as it was, and refuses one whose record would walk every text."""
    spec = fixtures.mini_spec()
    build = tmp_path / "build"
    tables, _ = run_build.build_tables(spec, build, parity.STAMP, 2)
    first = parity.gates_python(spec, build, tmp_path / "first", parity.digests(spec), None)
    assert first.finding is None and first.failure is None
    monkeypatch.setattr(parity.spec_load, "load_default_spec", lambda: spec)
    monkeypatch.setattr(parity.fingerprint, "rune_digests", lambda _root: parity.digests(spec))

    def chain(_spec, _tables, _out, _commit, _stamp, *, tables_dir, ship):
        ship(parity.in_memory_order(spec, tables))

    monkeypatch.setattr(run_build, "_run_glyph_chain", chain)
    monkeypatch.setattr(parity, "LIVE_MOVED", "qsOy")
    before = {path.name: (path.read_bytes(), path.stat().st_mtime_ns) for path in build.iterdir()}
    compared = dict(parity.live(build, harness.emptied(tmp_path / "work")))
    assert compared == {
        "as its record narrows it, 0 families": [],
        "with one rune moved, 2 families": [],
    }
    after = {path.name: (path.read_bytes(), path.stat().st_mtime_ns) for path in build.iterdir()}
    assert after == before
    monkeypatch.setattr(parity, "MOST_LIVE_FAMILIES", 1)
    with pytest.raises(parity.ParityError, match="the replay would walk"):
        list(parity.live(build, harness.emptied(tmp_path / "work")))
    parity._record(build, **{"pass": False})
    with pytest.raises(parity.ParityError, match="would walk every text"):
        list(parity.live(build, harness.emptied(tmp_path / "work")))


def test_both_sides_are_the_build_directory_as_it_stood_once(monkeypatch, tmp_path):
    """A build that writes the directory while it is cloned leaves both sides one record and one set of stamps, for the second side is cloned from the first."""
    build = tmp_path / "build"
    build.mkdir()
    record = build / run_build.REPLAY_SUMMARY
    record.write_text(json.dumps({"pass": True, "structure": "the first", "runes": {}}))
    clone = parity.table_build_parity._clone_file

    def moving(source, target):
        clone(source, target)
        record.write_text(json.dumps({"pass": False}))

    monkeypatch.setattr(parity.table_build_parity, "_clone_file", moving)
    monkeypatch.setattr(parity.spec_load, "load_default_spec", fixtures.mini_spec)
    monkeypatch.setattr(parity.fingerprint, "rune_digests", lambda _root: {})

    def stopped(*_arguments):
        raise parity.ParityError("the sides are made")

    monkeypatch.setattr(parity.table_module, "windows_head", stopped)
    with pytest.raises(parity.ParityError, match="the sides are made"):
        list(parity.live(build, harness.emptied(tmp_path / "work")))
    held = [(tmp_path / "work" / side / record.name).read_text() for side in ("live-python", "live-crate")]
    assert held[0] == held[1] != record.read_text()


def test_every_call_of_the_outgoing_check_s_tests_answers_the_same_on_both_sides(one_run, tmp_path):
    cases = parity.outgoing_cases()
    assert len(cases) > len(parity.outgoing_cases(alphabet=False)) > 0
    assert len({case.label for case in cases}) == len(cases)
    differences = {case.label: parity.outgoing_differences(case, tmp_path) for case in cases}
    assert {label: found for label, found in differences.items() if found} == {}
    passed = [parity.outgoing_python(case, 1).refused is None for case in cases[:12]]
    assert any(passed) and not all(passed)


def test_the_crate_s_outgoing_fixtures_are_what_the_python_answers():
    checked = subprocess.run(
        [sys.executable, str(FIXTURE_WRITER), "--check"],
        cwd=run_build.REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert checked.returncode == 0, checked.stdout + checked.stderr


def _side(**changed) -> parity.Side:
    held = {
        "finding": None,
        "failure": None,
        "lines": ["[phase] emitted_order", "[t] emitted_order[default] 0.1s rows=8", "[t] replay 1.0s"],
        "counts": ["written"],
        "summaries": {name: b"{}" for name in parity.SUMMARIES},
        "stages": {"replay": "passed", "witnesses": "passed", "shipped_order": "passed"},
    }
    return parity.Side(**{**held, **changed})


def test_what_two_sides_may_differ_in_is_the_seconds_the_peaks_and_the_order_of_the_lines():
    ours = _side()
    lines = [line.replace("1.0s", "2.5s") for line in reversed(ours.lines)]
    assert parity.side_differences(ours, _side(lines=lines)) == []
    for changed in (
        {"finding": ("SystemExit", "it broke")},
        {"failure": "it broke"},
        {"lines": ours.lines[1:]},
        {"lines": [line.replace("rows=8", "rows=9") for line in ours.lines]},
        {"counts": ["kept"]},
        {"stages": {"replay": "passed", "witnesses": "passed", "shipped_order": "not run"}},
        {"stages": {"replay": "passed", "witnesses": "passed"}},
        {"stages": None},
        *({"summaries": {**ours.summaries, name: b"{ }"}} for name in parity.SUMMARIES),
        {"summaries": {}},
    ):
        expected = len(parity.SUMMARIES) if changed == {"summaries": {}} else 1
        assert len(parity.side_differences(ours, _side(**changed))) == expected, changed


def test_only_the_walks_after_the_one_that_stopped_may_be_missing():
    """Where a configuration's walk does not pass, the lines of the ones after it are the Python's alone, one total each; a line of a walk before it, or any other, may not be missing."""

    def walk(config: str) -> list[str]:
        return [
            f"[t] replay_emitted[{config}] 0.1s",
            "[t] replay_emitted_total 0.1s",
            f"[t] emitted_order[{config}] 0.1s rows=8",
        ]

    python = _side(lines=["[phase] emitted_order", *walk("default"), *walk("ss04"), *walk("ss07")])
    crate = _side(lines=["[phase] emitted_order", *walk("default")])
    assert parity.side_differences(python, crate, "ss03") == []
    assert parity.side_differences(python, crate) != []
    assert parity.side_differences(python, crate, "ss04") != []
    assert parity.side_differences(python, _side(lines=crate.lines[1:]), "ss03") != []
    assert parity.side_differences(python, _side(lines=crate.lines[:-1]), "ss03") != []


def test_a_case_that_does_not_reach_what_it_is_made_to_is_told():
    case = parity.Case("a finding", {}, ends="it broke")
    full = ["[t] replay_strings 0.1s scope=full rss_gb=0.1"]
    assert parity.case_differences(case, _side(finding=("SystemExit", "so it broke"), lines=full)) == []
    assert parity.case_differences(case, _side(failure="so it broke", lines=full)) == []
    assert len(parity.case_differences(case, _side(lines=full))) == 1
    assert len(parity.case_differences(case, _side(finding=("SystemExit", "other")))) == 2
    passing = parity.Case("passes", {})
    assert parity.case_differences(passing, _side(lines=full)) == []
    assert len(parity.case_differences(passing, _side(failure="it broke", lines=full))) == 1


def test_line_ends_are_part_of_a_summary(tmp_path):
    (tmp_path / parity.SUMMARIES[0]).write_bytes(b"{}\n")
    unix = parity._summaries(tmp_path)
    (tmp_path / parity.SUMMARIES[0]).write_bytes(b"{}\r\n")
    assert parity._summaries(tmp_path) != unix


def test_a_case_only_the_crate_refuses_is_held_on_both_sides():
    case = parity.Case("stricter", {}, ends="it broke", strict="not its head line's")
    python = _side(failure="so it broke", lines=["[t] replay_strings 0.1s scope=full rss_gb=0.1"])
    crate = _side(failure="this is not its head line's", summaries={})
    assert parity.strict_differences(case, python, crate) == []
    assert len(parity.strict_differences(case, _side(lines=python.lines), crate)) == 1
    for passed in (_side(summaries={}), _side(failure="other", summaries={}), _side(failure=crate.failure)):
        assert len(parity.strict_differences(case, python, passed)) == 1


def test_a_printed_difference_fails_the_tool(monkeypatch, tmp_path, capsys):
    """The tool exits 1 when a case of an alphabet, of a build directory or of the outgoing check differs, printing each, and 0 when none does."""
    monkeypatch.setattr(build_exec, "ensure_built", lambda: None)
    told: dict[str, list[str]] = {"alphabet": [], "live": [], "outgoing": [], "call": []}
    monkeypatch.setattr(parity, "run_alphabet", lambda name, spec, work: [("a case", told["alphabet"])])
    monkeypatch.setattr(parity, "live", lambda build, work: [("a case", told["live"])])
    monkeypatch.setattr(parity, "alphabets", lambda: ["qsPea"])
    monkeypatch.setattr(parity, "alphabet_spec", lambda name: fixtures.mini_spec())
    monkeypatch.setattr(parity, "_real_alphabet", lambda: (fixtures.mini_spec(), {}))
    call = parity.OutgoingCase("a call", fixtures.mini_spec(), {})
    monkeypatch.setattr(parity, "outgoing_cases", lambda: [call])
    monkeypatch.setattr(
        parity,
        "outgoing_differences",
        lambda case, work, runes=None: told["call" if case is call else "outgoing"],
    )
    whole = ["--out", str(tmp_path / "out")]
    live = [*whole, "--build", str(tmp_path / "build")]
    assert parity.main(whole) == parity.main(live) == 0
    for kind, argv in (("alphabet", whole), ("outgoing", whole), ("call", whole), ("live", live)):
        told[kind] = [f"{kind} differs"]
        capsys.readouterr()
        assert parity.main(argv) == 1
        assert f"  {kind} differs" in capsys.readouterr().out
        told[kind] = []


def test_the_directories_it_reads_may_not_overlap_the_one_it_writes(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(build_exec, "ensure_built", lambda: pytest.fail("the overlap is refused first"))
    build = tmp_path / "scratch" / "build"
    build.mkdir(parents=True)
    linked = tmp_path / "linked"
    linked.symlink_to(tmp_path / "scratch", target_is_directory=True)
    for out in (tmp_path / "scratch", build, build / "deeper", linked):
        with pytest.raises(SystemExit) as stopped:
            parity.main(["--build", str(build), "--out", str(out)])
        assert stopped.value.code == 2
        assert "--out overlap" in capsys.readouterr().err
    # A name under --out that links into the build directory, or anywhere else, is not followed.
    monkeypatch.setattr(build_exec, "ensure_built", lambda: None)
    (build / "live-python").mkdir()
    (build / "live-python" / "kept").write_text("held")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    for number, (target, said) in enumerate(((build, "only read"), (elsewhere, "is a symbolic link"))):
        out = tmp_path / f"out-{number}"
        out.mkdir()
        (out / "live").symlink_to(target, target_is_directory=True)
        with pytest.raises(SystemExit) as stopped:
            parity.main(["--build", str(build), "--out", str(out)])
        assert stopped.value.code == 2
        assert said in capsys.readouterr().err
        assert (build / "live-python" / "kept").read_text() == "held"
        assert (out / "live").is_symlink() and list(elsewhere.iterdir()) == []
    with pytest.raises(SystemExit):
        parity.main(["--out", str(parity.spec_load.DEFAULT_RUNES_DIR / "deeper")])
    assert "--out overlap" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        parity.main(["--out", str(tmp_path / "out"), "--alphabet", "qsPea"])
    assert "no such alphabet: qsPea" in capsys.readouterr().err


def test_an_answer_outside_the_specification_is_refused():
    keys = ("format", "imports")
    whole = {"format": parity.PLAN_ANSWER, "imports": "0"}

    def decoded(answer, end="\n"):
        return parity._answer((json.dumps(answer) + end).encode(), parity.PLAN_ANSWER, keys)

    assert decoded(whole) == whole
    for changed in ({**whole, "format": "other"}, {**whole, "more": 1}, {"format": parity.PLAN_ANSWER}, []):
        with pytest.raises(parity.ParityError):
            decoded(changed)
    for end in ("", "\n\n"):
        with pytest.raises(parity.ParityError):
            decoded(whole, end)


def test_the_python_s_stages_are_named_as_the_crate_names_them():
    """A replay's finding leaves the witnesses not run, each stage that finds something is refused, a walk that did not run to its end failed, and a run with no shipped order says so."""

    def stages(chain, emitted, *, walks=True):
        state = run_build._TableGateState(chain_red=chain, emitted_red=emitted)
        return tuple(parity.stages_of(state, walks=walks).values())

    finding, witnesses = SystemExit("a finding"), parity.conform.WitnessError("a rule")
    assert stages(None, None) == ("passed", "passed", "passed")
    assert stages(None, None, walks=False) == ("passed", "passed", "not run")
    assert stages(None, finding) == ("passed", "passed", "refused")
    assert stages(finding, None) == ("refused", "not run", "passed")
    assert stages(finding, RuntimeError("it broke")) == ("refused", "not run", "failed")
    assert stages(witnesses, finding) == ("passed", "refused", "refused")


def test_the_watchdog_reaches_the_gates(one_run, tmp_path):
    """A run of the gates past its seconds or its memory is killed, and told as such rather than as a difference."""
    spec = fixtures.mini_spec()
    tables, _ = run_build.build_tables(spec, tmp_path / "tables", parity.STAMP, 2)
    shipped = parity.in_memory_order(spec, tables)
    run = functools.partial(
        parity.gates_crate, spec, tmp_path / "tables", tmp_path / "work", parity.digests(spec), shipped
    )
    with pytest.raises(harness.Watched):
        run(seconds=0.01)
    with pytest.raises(harness.Watched):
        run(most_bytes=1000)
