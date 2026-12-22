"""Tests that hold the build crate's windows writer (`engine/build-rs/src/windows_parts.rs`) and the Python one to each other, in both directions. Nothing in a build calls the crate's writer: it has no subcommand, and its only callers are the crate's own tests.

- The crate's tests run scripted passes whose expected results are the Python writer's, recorded by `engine/build-rs/tests/fixtures/make_windows_parts_fixtures.py`; the first test here holds those fixtures to what that writer records from the Python as it stands, so the crate is never held to a stale record.
- The second builds the mini fixture's tables four times with the Python writer, a first build, a build that writes a segment each, and two that each fold one configuration and write the others' heads alone, keeping every payload the kernel wrote. It then has the crate's writer replay those payloads: the crate's test `the_replay_the_environment_names` (in that file's `tests` module), run through `cargo test`, which compiles only under the test configuration and does nothing unless `AMS_WINDOWS_PARTS_REPLAY` names a script, so no build of the binary holds it and no build's command line reaches it. Over what the crate wrote, the Python readers give what they give over the Python writer's files (`row_delta.read_head`, `table.read_windows_head`, `table.materialized_windows`, `table.materialized_table_digest`), each part and head file unpacks to the same bytes under the same gzip header, the kernel's shipped-order walk merges its parts and answers every row (`replay-emitted`), and a further table build merges its rows against them (`build-tables`) and commits what it commits over the Python writer's. A fold's claim made by either writer is read by the other.

What may differ between the two writers' files is the packed bytes of a part and of a head file, and so the `size` and `sha256` a head records for each (`_logical` blanks exactly those).
"""

from __future__ import annotations

import dataclasses
import gzip
import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from engine.pipeline import conform, fixtures, row_delta, run_build, spec_load
from engine.pipeline import table as table_module
from engine.tools import cycle_paths

REPO_ROOT = Path(__file__).resolve().parents[1]
WRITER = REPO_ROOT / "engine" / "build-rs" / "tests" / "fixtures" / "make_windows_parts_fixtures.py"
MANIFEST = REPO_ROOT / "engine" / "build-rs" / "Cargo.toml"
REPLAY_ENV = "AMS_WINDOWS_PARTS_REPLAY"
REPLAY_TEST = "windows_parts::tests::the_replay_the_environment_names"
SPEC = fixtures.mini_spec()
NARROW = spec_load.narrowed(SPEC, ("qsTea", "qsMay", "qsIt"))
# Each pass the second test builds: its spec and its stamp. The second re-derives most rows, so every configuration's fold falls due, and the last two each fold one configuration.
PASSES = ((NARROW, "fp-narrow"), (SPEC, "fp-sources"), (SPEC, "fp-sources"), (SPEC, "fp-again"))


def _writer():
    spec = importlib.util.spec_from_file_location("make_windows_parts_fixtures", WRITER)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("make_windows_parts_fixtures", module)
    spec.loader.exec_module(module)
    return module


def test_the_crate_s_fixtures_are_what_the_python_writer_writes():
    """The writer, run over the Python as it stands, records every fixture the crate's tests read, byte for byte, and no fixture is on disk that it does not write."""
    assert _writer().check() == []


class _Tee:
    """A payload's stream that keeps a copy of what its reader takes."""

    def __init__(self, source: run_build.PayloadSource, sink) -> None:
        self._source = source
        self._sink = sink

    def readline(self) -> bytes:
        line = self._source.readline()
        self._sink.write(line)
        return line

    def read(self, size: int, /) -> bytes:
        chunk = self._source.read(size)
        self._sink.write(chunk)
        return chunk


def _logical(head: row_delta.Head | None) -> row_delta.Head:
    """`head` without what is of packed bytes: each part's size and sha256, and the head file's."""
    assert head is not None

    def unpacked(part: row_delta.Part) -> row_delta.Part:
        return dataclasses.replace(part, size=0, sha256="")

    stamps = dict(head.stamps)
    head_file = dict(stamps[table_module.HEAD_FILE_STAMP])
    head_file.update(size=0, sha256="")
    stamps[table_module.HEAD_FILE_STAMP] = head_file
    return dataclasses.replace(
        head, stamps=stamps, base=unpacked(head.base), segments=tuple(map(unpacked, head.segments))
    )


def _gzip_header(raw: bytes) -> bytes:
    """A gzip member's header through its name, when it has one."""
    assert raw[:3] == b"\x1f\x8b\x08" and raw[3] in (0, 8), raw[:10]
    return raw[:10] if raw[3] == 0 else raw[: raw.index(b"\x00", 10) + 1]


def _shipped(spec, directory: Path) -> tuple[run_build.ShippedOrder, dict]:
    tables = {
        config: (
            table_module.read_windows_head(directory, config)[1],
            table_module.read_join_tsv(directory / f"joins-{config}.tsv"),
        )
        for config in conform.SETTLEMENT_CONFIGS
    }
    order = run_build.ShippedOrder(
        fixtures.emitted_order_tsv(spec, tables).encode(),
        {config: fixtures.emitted_context_tsv(spec, config, tables[config][0]).encode() for config in tables},
    )
    return order, tables


def _with_tables(windows: Path, tables: Path, destination: Path) -> Path:
    """`windows`' windows files beside `tables`' settlement and join tables, as one build directory."""
    destination.mkdir(parents=True)
    for path in windows.glob("windows-*"):
        shutil.copyfile(path, destination / path.name)
    for path in (*tables.glob("settlement-*.tsv"), *tables.glob("joins-*.tsv")):
        shutil.copyfile(path, destination / path.name)
    return destination


def test_python_s_readers_and_the_kernel_read_what_the_crate_writes(tmp_path, monkeypatch):
    replay = tmp_path / "replay"
    (replay / "payloads").mkdir(parents=True)
    python = tmp_path / "python"
    routes: dict[str, tuple[str, str]] = {}
    received: dict[str, int] = {}
    plan, take = run_build._plan_windows, run_build._take_windows
    number = 0

    def recording_plan(tables_dir, configs):
        planned = plan(tables_dir, configs)
        routes.update({config: (route.route, route.reason) for config, route in planned.items()})
        return planned

    def keeping_take(stream, route):
        with (replay / "payloads" / f"{number}-{route.config}").open("wb") as sink:
            taken = take(_Tee(stream, sink), route)
        received[route.config] = taken.received
        return taken

    monkeypatch.setattr(run_build, "_plan_windows", recording_plan)
    monkeypatch.setattr(run_build, "_take_windows", keeping_take)
    passes = []
    for number, (spec, inputs) in enumerate(PASSES):
        # Each pass is a process of its own, which holds no fold from the one before.
        row_delta._process_claims.clear()
        _tables, digests = run_build.build_tables(spec, python, inputs=inputs)
        passes.append(
            {
                "run": None,
                "configs": [
                    {
                        "config": config,
                        "payload": f"payloads/{number}-{config}",
                        "inputs": inputs,
                        "digest": digests[config],
                        "route": routes[config][0],
                        "reason": routes[config][1],
                        "received": received[config],
                    }
                    for config in conform.SETTLEMENT_CONFIGS
                ],
            }
        )
        shutil.copytree(python, tmp_path / "python-passes" / str(number))
    monkeypatch.setattr(run_build, "_plan_windows", plan)
    monkeypatch.setattr(run_build, "_take_windows", take)
    wrote = [{(entry["route"], entry["reason"]) for entry in step["configs"]} for step in passes]
    assert wrote == [
        {("base", "first")},
        {("segment", "")},
        {("base", "fold"), ("segment", "")},
        {("base", "fold"), ("segment", "")},
    ], "the passes take every route but an unusable part's, which the crate's own fixtures cover"

    # A fold's claim the Python writer makes under a cycle's run, for the crate's writer to read.
    monkeypatch.setattr(cycle_paths, "CYCLE_VAR", replay / "cycle-python")
    monkeypatch.setenv(row_delta.CYCLE_RUN_ENV, "run-python")
    assert row_delta.claim_fold(table_module.windows_output("ss03"))
    monkeypatch.delenv(row_delta.CYCLE_RUN_ENV)
    claims = [
        {
            "cycle": "cycle-python",
            "run": "run-python",
            "output": table_module.windows_output("default"),
            "holds": False,
        },
        {
            "cycle": "cycle-python",
            "run": "run-python",
            "output": table_module.windows_output("ss03"),
            "holds": True,
        },
        {
            "cycle": "cycle-crate",
            "run": "run-crate",
            "output": table_module.windows_output("ss05"),
            "holds": True,
        },
    ]
    script = {
        "tables": "tables",
        "cycle": "cycle",
        "cap": row_delta.SEGMENT_CAP,
        "passes": passes,
        "claims": claims,
    }
    (replay / "script.json").write_text(json.dumps(script, indent=1) + "\n")
    ran = subprocess.run(
        [
            "cargo",
            "test",
            "--manifest-path",
            str(MANIFEST),
            "--bin",
            "ams-build",
            "--",
            "--exact",
            REPLAY_TEST,
        ],
        env={**os.environ, REPLAY_ENV: str(replay)},
        capture_output=True,
        text=True,
        timeout=1800,
    )
    assert ran.returncode == 0, ran.stdout + ran.stderr
    assert (replay / "done").exists(), "the crate's replay test did not run: " + ran.stdout

    # The claim the crate's writer made is the Python writer's to read, and the record the Python writer left is still its own.
    monkeypatch.setattr(cycle_paths, "CYCLE_VAR", replay / "cycle-crate")
    monkeypatch.setenv(row_delta.CYCLE_RUN_ENV, "run-crate")
    assert not row_delta.claim_fold(table_module.windows_output("default"))
    assert row_delta.claim_fold(table_module.windows_output("ss05"))
    monkeypatch.delenv(row_delta.CYCLE_RUN_ENV)
    assert json.loads((replay / "cycle-python" / cycle_paths.FOLD_CLAIM_NAME).read_text()) == {
        "run": "run-python",
        "output": table_module.windows_output("ss03"),
    }

    built = {}
    for number, (spec, inputs) in enumerate(PASSES):
        theirs, ours = tmp_path / "python-passes" / str(number), replay / "passes" / str(number)
        assert sorted(path.name for path in ours.iterdir()) == sorted(
            path.name for path in theirs.glob("windows-*")
        ), number
        for config in conform.SETTLEMENT_CONFIGS:
            label = f"pass {number}, {config}"
            output = table_module.windows_output(config)
            head = row_delta.read_head(theirs, output)
            assert head is not None
            assert _logical(row_delta.read_head(ours, output)) == _logical(head), label
            assert head.stamps[table_module.INPUTS_STAMP] == inputs, label
            assert table_module.read_windows_head(ours, config) == table_module.read_windows_head(
                theirs, config
            ), label
            assert (
                table_module.read_head_line(ours, config)[1] == table_module.read_head_line(theirs, config)[1]
            ), label
            for name in (
                table_module.windows_head_file(ours, config).name,
                *(part.name for part in head.parts),
            ):
                packed, expected = (ours / name).read_bytes(), (theirs / name).read_bytes()
                assert gzip.decompress(packed) == gzip.decompress(expected), f"{label}: {name}"
                assert _gzip_header(packed) == _gzip_header(expected), f"{label}: {name}"
            materialized = b"".join(table_module.materialized_windows(ours, config, sha256=True))
            assert materialized == b"".join(
                table_module.materialized_windows(theirs, config, sha256=True)
            ), label
            joins = table_module.read_join_tsv(theirs / f"joins-{config}.tsv")
            digest = table_module.materialized_table_digest(ours, config, joins)
            assert digest == table_module.materialized_table_digest(theirs, config, joins), label
            assert digest == head.stamps[table_module.TABLE_DIGEST_STAMP], label
        # The kernel's walk merges each configuration's base and segments by key and answers every row.
        built[number] = _with_tables(ours, theirs, tmp_path / "crate-builds" / str(number))
        order, tables = _shipped(spec, built[number])
        summary = run_build.run_emitted_order(order, built[number])
        assert summary["pass"], summary["error"]
        expected = run_build.run_emitted_order(_shipped(spec, theirs)[0], theirs)
        assert summary == expected, number
        assert all(summary["configs"][config]["rows"] > 0 for config in tables), summary

    # A table build over the crate's parts: the kernel merges its rows against them, and what it commits is what it commits over the Python writer's.
    last = len(PASSES) - 1
    after = {}
    for name, directory in (("crate", built[last]), ("python", tmp_path / "python-passes" / str(last))):
        row_delta._process_claims.clear()
        routes.clear()
        monkeypatch.setattr(run_build, "_plan_windows", recording_plan)
        _tables, digests = run_build.build_tables(SPEC, directory, inputs="fp-after")
        monkeypatch.setattr(run_build, "_plan_windows", plan)
        after[name] = (
            dict(routes),
            digests,
            {
                config: (
                    _logical(row_delta.read_head(directory, table_module.windows_output(config))),
                    b"".join(table_module.materialized_windows(directory, config, sha256=True)),
                )
                for config in conform.SETTLEMENT_CONFIGS
            },
        )
    assert after["crate"] == after["python"]
    assert set(after["crate"][0].values()) == {("base", "fold"), ("segment", "")}, after["crate"][0]
