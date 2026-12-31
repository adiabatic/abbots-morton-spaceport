"""Whole builds of the mini fixture in one process of the program (`ams run`, `engine/build-blood/run_build.blood`), as the tests ask for them (`engine/fixtures/whole_runs.py`): that a build makes what its parts make when each runs alone, that a second build of the same sources reuses the tables and leaves the files of one that makes them again, and what a red leaves. The build package's own tests run it over a stand-in for the kernel (`run_build_tests.blood`, `run_trial_tests.blood` and `run_whole_tests.blood` in `engine/build-blood/`), and engine/test_every_set_build.py over six letters of the rune files."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from engine.fixtures import chain_runs, table_runs, whole_runs
from engine.pipeline import defects, fixtures, table
from engine.test_glyph_chain_exec import kernable_spec

COMMIT = "0123abcd"
ALLOW = defects.read_allow(chain_runs.CONTACT_ALLOW_YAML)


def _files(directory: Path) -> dict[str, bytes]:
    return {path.name: path.read_bytes() for path in sorted(directory.iterdir()) if path.is_file()}


def _build(directory: Path, inputs: str, **options):
    """A build of the kernable mini fixture into `directory`: its request, its answer and the lines it printed."""
    request = whole_runs.request_document(
        kernable_spec(), directory, inputs, allow=ALLOW, commit=COMMIT, **options
    )
    return request, *whole_runs.run(request)


@pytest.fixture(scope="module")
def builds(tmp_path_factory):
    """A directory, a build into it from nothing with its answer, its lines and the files it left, and a second build over them under another stamp, once the first has its table-reuse record as a green build leaves it."""
    directory = tmp_path_factory.mktemp("run") / "build"
    directory.mkdir()
    request, first, said = _build(directory, "first")
    files = _files(directory)
    assert whole_runs.settle(request, first)
    _request, second, again = _build(directory, "second")
    return directory, (first, said, files), (second, again)


def test_a_build_makes_what_a_table_build_and_an_after_tables_run_make(builds, tmp_path):
    directory, (answer, said, files), _second = builds
    assert answer["red"] is None and answer["replaced"], answer["red"]
    apart = tmp_path / "apart"
    spec = kernable_spec()
    table_runs.build_tables(spec, apart, "first")
    after = chain_runs.after_tables(spec, apart, "first", apart, allow=ALLOW, commit=COMMIT)
    assert answer["summary"] == json.loads(
        json.dumps(after.summary).replace(json.dumps(str(apart))[1:-1], str(directory))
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


def test_a_second_build_of_the_same_sources_reuses_the_tables_and_walks_no_text(builds):
    directory, (first, _said, before), (second, said) = builds
    assert second["red"] is None and second["summary"] == first["summary"]
    (line,) = [line for line in second["lines"] if line.startswith("[t] kernel_build_tables")]
    assert "reused=true" in line and not any("enumerate[" in line for line in said)
    after = _files(directory)
    moved = {name for name in before if before[name] != after.get(name)}
    assert {name for name in moved if name.endswith((".otf", ".tsv"))} == set()
    assert table.read_windows_head(directory)[0] == "second"
    record = json.loads(after["replay_summary.json"])
    assert record["pass"] is True and record["walked"] is False


def test_a_build_over_reused_tables_leaves_the_files_of_one_that_makes_them_again(builds, tmp_path):
    """Two builds into one directory, the second under another stamp, whose tables the one reuses and the other's kernel makes again."""
    reused, _first, _second = builds
    made = tmp_path / "made"
    made.mkdir()
    for inputs in ("first", "second"):
        _request, answer, _said = _build(made, inputs, fresh_tables=True)
        assert answer["red"] is None
        (line,) = [line for line in answer["lines"] if line.startswith("[t] kernel_build_tables")]
        assert "reused=true" not in line
    ours, theirs = _files(reused), _files(made)
    # The record the first build was settled under, which no build writes before its caller's gates have passed.
    assert set(ours) - set(theirs) <= {"table-reuse.json"}
    assert set(theirs) <= set(ours)
    # The replay's says which texts it walked, and the build over reused tables walked none.
    differ = {name for name, data in theirs.items() if ours[name] != data}
    assert differ <= {"pipeline_summary.json", "readback_summary.json", "replay_summary.json"}
    for name in ("pipeline_summary.json", "readback_summary.json"):
        assert theirs[name].replace(str(made).encode(), str(reused).encode()) == ours[name], name


def test_a_red_answers_its_message_and_leaves_the_rest_of_its_build(tmp_path):
    """The mini fixture as it is, whose ·May keeps an exit no unjoined cell may keep, is a red of the glyph chain, by when the tables are in place and hold what they should."""
    directory = tmp_path / "build"
    directory.mkdir()
    request = whole_runs.request_document(fixtures.mini_spec(), directory, "stamp")
    answer, _said = whole_runs.run(request)
    red = answer["red"]
    assert (red["stage"], red["class"]) == ("glyph_chain", "KernInternalError")
    assert "qsMay" in red["message"] and answer["replaced"]
    checks = ("outgoing", "tables", "replay", "witnesses", "set_table")
    assert {name: answer["stages"][name] for name in checks} == dict.fromkeys(checks, "passed")
    assert not (directory / "Senior-Regular.otf").exists()
    assert table.read_windows_head(directory)[0] == "stamp"
