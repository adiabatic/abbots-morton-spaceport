"""The checked-in fixtures are what their writers in `engine/fixtures/` write: the review corpus build's inputs, the sweep package's float reprs, and the build package's emission inputs and read-back cases. The other writers there are held where their fixtures are read: `engine/test_compile_readings.py`, `engine/test_review_snapshot.py`, `engine/test_review_accept_sweep.py` and `engine/test_sweep_boundary.py`."""

from __future__ import annotations

import dataclasses
import gzip
import hashlib
import json
import shutil
from pathlib import Path

import pytest

from engine.fixtures import (
    make_emit_fixtures,
    make_float_reprs,
    make_readback_fixtures,
    make_review_corpus,
)


def _files(root: Path) -> dict[str, bytes]:
    """Every file under `root` by its path there, a gzipped one unpacked, since its packed bytes follow the zlib Python links."""
    return {
        path.relative_to(root).as_posix(): (
            gzip.decompress(path.read_bytes()) if path.suffix == ".gz" else path.read_bytes()
        )
        for path in root.rglob("*")
        if path.is_file()
    }


def test_the_review_corpus_inputs_are_what_their_writer_writes(tmp_path, monkeypatch):
    """Everything under `review-corpus/` but `golden/`, which `engine/test_review_corpus.py` holds to the build."""
    held = _files(make_review_corpus.OUT)
    monkeypatch.setattr(make_review_corpus, "OUT", tmp_path)
    make_review_corpus.write_inputs()
    assert _files(tmp_path) == {name: data for name, data in held.items() if not name.startswith("golden/")}


def test_the_float_reprs_are_what_their_writer_writes(tmp_path, monkeypatch):
    held = make_float_reprs.OUT.read_bytes()
    monkeypatch.setattr(make_float_reprs, "OUT", tmp_path / "reprs.txt")
    make_float_reprs.main()
    assert (tmp_path / "reprs.txt").read_bytes() == held


@pytest.mark.parametrize("name", [fixture.name for fixture in make_emit_fixtures.FIXTURES])
def test_the_emission_tables_are_what_their_writer_writes(name, tmp_path):
    """The head and join table the build binary builds from each fixture's checked-in dump, and `letters`' extras. The dumps and the other extras are left out, as the writer's module docstring says."""
    fixture = next(fixture for fixture in make_emit_fixtures.FIXTURES if fixture.name == name)
    tables = tmp_path / "tables"
    tables.mkdir()
    moved = dataclasses.replace(fixture, tables=tables)
    held = _files(fixture.tables)
    if name == "letters":
        (tables / "extras.json").write_text(make_emit_fixtures.letters_extras())
    else:
        del held["spec.json"], held["extras.json"]
    make_emit_fixtures.build_tables(moved, tmp_path)
    assert _files(tables) == held


def test_the_read_back_cases_are_what_their_writer_writes(tmp_path, monkeypatch):
    """Every case: the built cases' entries as `BUILT_CASES` states them, with their `expect`, and the captured cases as they are; and the store holds the files the captured cases name and no other, each under its content's hash."""
    text = make_readback_fixtures.CASES.read_bytes()
    held = json.loads(text)
    store = _files(make_readback_fixtures.STORE)
    assert set(store) == make_readback_fixtures._named_files(held)
    assert {name.split(".")[0] for name in store} == {
        hashlib.sha256(data).hexdigest()[:16] for data in store.values()
    }
    shutil.copyfile(make_readback_fixtures.CASES, tmp_path / "cases.json")
    shutil.copytree(make_readback_fixtures.STORE, tmp_path / "store")
    monkeypatch.setattr(make_readback_fixtures, "CASES", tmp_path / "cases.json")
    monkeypatch.setattr(make_readback_fixtures, "STORE", tmp_path / "store")
    make_readback_fixtures.write_fixtures()
    assert (tmp_path / "cases.json").read_bytes() == text
    assert _files(tmp_path / "store") == store
