"""Tests for how `engine/tools/scratch_build.py` handles `--configs` and the out dir: which configurations reach the build and what the JSON line reports, the two errors raised before the spec is loaded, and one build of the mini fixture whole and one narrowed, into the files a build leaves. `engine/test_kernel_exec.py` tests a narrowed table build against the kernel."""

import json
import re
from types import SimpleNamespace

import pytest

from engine.pipeline import after_tables_exec, conform, every_set, run_build, table_build_exec
from engine.review import snapshot
from engine.test_glyph_chain_exec import kernable_spec
from engine.tools import scratch_build


class Reached(Exception):
    """Raised by a stubbed stage that a rejected invocation must not reach."""


def test_the_unnarrowed_request_is_the_settlement_set_and_a_named_set_keeps_its_order():
    assert scratch_build.request_configs("") == list(conform.SETTLEMENT_CONFIGS)
    assert scratch_build.request_configs("ss03,default") == ["ss03", "default"]
    assert scratch_build.request_configs("ss07") == ["ss07"]


def test_an_unknown_configuration_is_refused_before_anything_is_resolved(monkeypatch, tmp_path):
    """An unknown token exits with an error that lists the valid tokens, before the spec is loaded, before a table is built, and before anything is written under the out dir."""

    def never(*args, **rest):
        raise Reached

    monkeypatch.setattr(scratch_build, "load_spec", never)
    monkeypatch.setattr(scratch_build, "build_font", never)
    with pytest.raises(SystemExit) as refused:
        scratch_build.main(["glyph_data/runes", str(tmp_path), "--configs", "ss99"])
    assert "ss99" in str(refused.value)
    assert all(config in str(refused.value) for config in conform.SETTLEMENT_CONFIGS)
    assert not sorted(tmp_path.iterdir())


def test_every_build_is_refused_under_the_live_table_directory(monkeypatch, tmp_path):
    """A build into engine/out/build or anywhere under it exits with an error naming that directory, with or without `--configs`, before the spec is loaded. Any other path is returned resolved."""

    def never(*args, **rest):
        raise Reached

    with pytest.raises(SystemExit, match="engine/out/build"):
        scratch_build.scratch_out_dir(str(scratch_build.BUILD_OUT / "candidate"))
    with pytest.raises(SystemExit, match="engine/out/build"):
        scratch_build.scratch_out_dir(str(scratch_build.BUILD_OUT))
    assert scratch_build.scratch_out_dir(str(tmp_path)) == tmp_path.resolve()
    monkeypatch.setattr(scratch_build, "load_spec", never)
    monkeypatch.setattr(scratch_build, "build_font", never)
    for narrowing in ([], ["--configs", "default"]):
        with pytest.raises(SystemExit, match="engine/out/build"):
            scratch_build.main(["glyph_data/runes", str(scratch_build.BUILD_OUT), *narrowing])


@pytest.mark.parametrize(
    "narrowing, build",
    [
        ([], list(conform.SETTLEMENT_CONFIGS)),
        (["--configs", "default"], ["default"]),
        (["--configs", "default,ss07"], ["default", "ss07"]),
    ],
)
def test_the_build_takes_the_configurations_the_request_names_and_the_line_reports_them(
    monkeypatch, tmp_path, capsys, narrowing, build
):
    """The list `request_configs` returns is the one both stages are given, over one directory and one stamp, and the last line printed reports it beside the defect gate's errors."""
    out = (tmp_path / "out").resolve()
    seen = []
    monkeypatch.setattr(scratch_build, "BUILD_OUT", tmp_path / "build")
    monkeypatch.setattr(scratch_build, "load_spec", lambda *args: "the spec")
    monkeypatch.setattr(
        table_build_exec,
        "write_tables",
        lambda spec, directory, inputs, *, configs: seen.append((spec, directory, inputs, configs)),
    )

    def after_tables(spec, tables_dir, configs, inputs, out_dir, **rest):
        assert out_dir == tables_dir
        seen.append((spec, tables_dir, inputs, configs))
        return SimpleNamespace(summary={"defect_errors": ["E-CONTACT qsAh~qsBay: ink"]})

    monkeypatch.setattr(after_tables_exec, "run", after_tables)
    scratch_build.main(["glyph_data/runes", str(out), *narrowing])
    assert seen == [("the spec", out, table_build_exec.UNNAMED_INPUTS, build)] * 2
    line = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert line == {"configs": build, "defect_errors": ["E-CONTACT qsAh~qsBay: ink"]}


@pytest.mark.parametrize("configs", [list(conform.SETTLEMENT_CONFIGS), ["default"], ["ss03"]])
def test_a_scratch_build_leaves_what_a_build_leaves(tmp_path, configs):
    """A scratch build of the mini fixture, whole or narrowed, leaves its configurations' tables, both fonts, the feature text and passing summaries, and no table-reuse record, and its stamp is one no fingerprint gives, so no reader of the live build takes its tables for current."""
    summary = scratch_build.build_font(kernable_spec(), tmp_path / "out", configs)
    out = tmp_path / "out"
    assert summary == json.loads((out / after_tables_exec.PIPELINE_SUMMARY).read_text())
    assert summary["configs"] == configs
    assert sorted(path.name for path in out.glob("settlement-*.tsv")) == sorted(
        f"settlement-{name}.tsv" for name in every_set.tables(configs)
    )
    for name in (after_tables_exec.REGULAR_FONT, after_tables_exec.BOLD_FONT, after_tables_exec.FEA_FILE):
        assert (out / name).stat().st_size > 0
    assert json.loads((out / after_tables_exec.READBACK_SUMMARY).read_text())["pass"] is True
    assert not (out / run_build.TABLE_REUSE_FILENAME).exists()
    assert re.match(r"[0-9a-f]{64}\b", run_build.tables_inputs())
    assert not re.match(r"[0-9a-f]{64}", table_build_exec.UNNAMED_INPUTS)
    assert run_build.serialized_tables(out, run_build.tables_inputs()) is None
    assert snapshot.tables_stamp(out, configs) is None
