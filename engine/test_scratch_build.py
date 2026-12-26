"""Tests for `engine/tools/scratch_build.py`: the out dir it refuses before the spec is loaded, what both stages are given and what the JSON line reports, and one build of the mini fixture into the files a build leaves."""

import json
import re
from types import SimpleNamespace

import pytest

from engine.pipeline import after_tables_exec, run_build, table, table_build_exec
from engine.review import snapshot
from engine.test_glyph_chain_exec import kernable_spec
from engine.tools import scratch_build


class Reached(Exception):
    """Raised by a stubbed stage that a rejected invocation must not reach."""


def test_every_build_is_refused_under_the_live_table_directory(monkeypatch, tmp_path):
    """A build into engine/out/build or anywhere under it exits with an error naming that directory, before the spec is loaded. Any other path is returned resolved."""

    def never(*args, **rest):
        raise Reached

    with pytest.raises(SystemExit, match="engine/out/build"):
        scratch_build.scratch_out_dir(str(scratch_build.BUILD_OUT / "candidate"))
    with pytest.raises(SystemExit, match="engine/out/build"):
        scratch_build.scratch_out_dir(str(scratch_build.BUILD_OUT))
    assert scratch_build.scratch_out_dir(str(tmp_path)) == tmp_path.resolve()
    monkeypatch.setattr(scratch_build, "load_spec", never)
    monkeypatch.setattr(scratch_build, "build_font", never)
    with pytest.raises(SystemExit, match="engine/out/build"):
        scratch_build.main(["glyph_data/runes", str(scratch_build.BUILD_OUT)])


def test_both_stages_take_one_directory_and_one_stamp_and_the_line_reports_the_defects(
    monkeypatch, tmp_path, capsys
):
    """Both stages are given the out dir and the stamp no fingerprint gives, and the last line printed reports the defect gate's errors."""
    out = (tmp_path / "out").resolve()
    seen = []
    monkeypatch.setattr(scratch_build, "BUILD_OUT", tmp_path / "build")
    monkeypatch.setattr(scratch_build, "load_spec", lambda *args: "the spec")
    monkeypatch.setattr(
        table_build_exec,
        "write_tables",
        lambda spec, directory, inputs: seen.append((spec, directory, inputs)),
    )

    def after_tables(spec, tables_dir, inputs, out_dir, **rest):
        assert out_dir == tables_dir
        seen.append((spec, tables_dir, inputs))
        return SimpleNamespace(summary={"defect_errors": ["E-CONTACT qsAh~qsBay: ink"]})

    monkeypatch.setattr(after_tables_exec, "run", after_tables)
    scratch_build.main(["glyph_data/runes", str(out)])
    assert seen == [("the spec", out, table_build_exec.UNNAMED_INPUTS)] * 2
    line = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert line == {"defect_errors": ["E-CONTACT qsAh~qsBay: ink"]}


def test_a_scratch_build_leaves_what_a_build_leaves(tmp_path):
    """A scratch build of the mini fixture leaves the table, both fonts and passing summaries, and no table-reuse record, and its stamp is one no fingerprint gives, so no reader of the live build takes its table for current."""
    summary = scratch_build.build_font(kernable_spec(), tmp_path / "out")
    out = tmp_path / "out"
    assert summary == json.loads((out / after_tables_exec.PIPELINE_SUMMARY).read_text())
    assert sorted(path.name for path in out.glob("settlement-*.tsv")) == [table.settlement_path(out).name]
    for name in (after_tables_exec.REGULAR_FONT, after_tables_exec.BOLD_FONT):
        assert (out / name).stat().st_size > 0
    assert json.loads((out / after_tables_exec.READBACK_SUMMARY).read_text())["pass"] is True
    assert not (out / run_build.TABLE_REUSE_FILENAME).exists()
    assert re.match(r"[0-9a-f]{64}\b", run_build.tables_inputs())
    assert not re.match(r"[0-9a-f]{64}", table_build_exec.UNNAMED_INPUTS)
    assert run_build.serialized_tables(out, run_build.tables_inputs()) is None
    assert snapshot.tables_stamp(out) is None
