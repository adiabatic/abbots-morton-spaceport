"""Tests that the expected reports of the build crate's read-back tests (`engine/build-rs/tests/golden/readback/`) are what Python's read-back writes over the same fonts and plans, as `engine/build-rs/tests/fixtures/make_readback_fixtures.py` writes them: each case's summary and coverage message over the checked-in store, a raise wherever the case says Python's read-back raises, and a store that holds every file a case names and no other. The cutover that retires the Python read-back deletes this test; the crate's tests then hold the goldens, and `engine/build-rs/tests/readback.rs` says how a rewrite of them is checked."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
WRITER = REPO_ROOT / "engine" / "build-rs" / "tests" / "fixtures" / "make_readback_fixtures.py"


def _writer():
    spec = importlib.util.spec_from_file_location("make_readback_fixtures", WRITER)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("make_readback_fixtures", module)
    spec.loader.exec_module(module)
    return module


writer = _writer()


def test_the_goldens_are_the_python_read_back_s_reports():
    written = writer.goldens()
    assert sorted(written) == sorted(path.name for path in writer.GOLDEN.iterdir())
    for name, text in written.items():
        assert (writer.GOLDEN / name).read_text() == text, name


def test_every_case_names_stored_files_and_the_store_holds_no_other():
    cases = json.loads(writer.CASES.read_text())
    assert len({case["name"] for case in cases}) == len(cases)
    named = set()
    for case in cases:
        for key, kind in (("font", "otf"), ("bold", "otf"), ("plan", "json")):
            if case[key] is not None:
                named.add(f"{case[key]}.{kind}.gz")
        if case["coverage"] is not None:
            named.add(f"{case['coverage']['facts']}.json.gz")
        assert case["python_raises"] is False or case["refused"] is not None, case["name"]
    assert named == {path.name for path in writer.STORE.iterdir()}
    assert any(case["refused"] and case["python_raises"] for case in cases)
    assert any(case["refused"] and not case["python_raises"] for case in cases)
    assert any(case["coverage"] for case in cases) and any(case["bold"] for case in cases)
    assert any(case["source"].startswith("engine/test_cosmetic.py") for case in cases)
