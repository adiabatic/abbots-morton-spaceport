"""Tests that the expected texts of the build crate's emission tests (`engine/build-rs/tests/golden/emit/`) are what the Python emitters write over the same inputs, as `engine/build-rs/tests/fixtures/make_emit_fixtures.py` writes them: each command-line fixture's texts and contexts over its checked-in dump, extras and tables, all but `behavior_classes.json`, which only the crate writes, and the unit tests' hand-made feature text. So a golden that moves with the crate alone, `narrowed`'s marker tag and guard class among them, fails here until the Python emitters write it too. The Python emitters stay for the scratch build, the review app's kern splice and Junior's namer dot; this test goes with them, and the crate's tests then hold the goldens alone, as `engine/build-rs/tests/emit.rs` says."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
WRITER = REPO_ROOT / "engine" / "build-rs" / "tests" / "fixtures" / "make_emit_fixtures.py"


def _writer():
    spec = importlib.util.spec_from_file_location("make_emit_fixtures", WRITER)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("make_emit_fixtures", module)
    spec.loader.exec_module(module)
    return module


writer = _writer()


@pytest.mark.parametrize("fixture", writer.FIXTURES, ids=lambda fixture: fixture.name)
def test_each_fixture_s_goldens_are_the_python_emitters_texts(fixture, tmp_path):
    written = writer.goldens(fixture, tmp_path)
    directory = writer.GOLDEN / fixture.name
    assert sorted([*written, writer.BEHAVIOR_CLASSES]) == sorted(path.name for path in directory.iterdir())
    for name, text in written.items():
        assert (directory / name).read_text() == text, name


def test_the_hand_made_feature_text_is_the_python_emitter_s():
    assert (writer.GOLDEN / "units" / "hand.fea").read_text() == writer.hand_fea()


def test_the_letters_extras_are_the_glyph_chain_s_less_the_records_the_kern_lookup_refuses():
    whole = (writer.HERE / "glyph-chain" / "letters" / "extras.json").read_text()
    kept = (writer.HERE / "emit" / "letters" / "extras.json").read_text()
    assert "qsIt" in whole and kept != whole
    extras = json.loads(whole)
    extras["kern"]["runes"]["qsIt"]["records"] = []
    extras["kern"]["kern_groups"]["stops"]["kern"]["records"] = []
    assert json.loads(kept) == extras
