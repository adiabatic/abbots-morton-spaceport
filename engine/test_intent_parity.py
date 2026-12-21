"""The build's intent as the build crate computes it (`engine/build-rs/src/readback_intent/senior.rs`, from a read-back request's `intent_sources`) held to the Python it stands beside (`font_intent.senior`), through `engine/tools/intent_parity.py`:

- the fixtures and goldens of `engine/build-rs/tests/intent.rs` are what their writer writes from the Python as it stands (`make_intent_fixtures.py`'s check), so the crate's tests hold it to the Python as it stands;
- over every glyph store `engine/test_font_intent.py` compiles (`STORES`), each compiled as that suite compiles it, with this checkout's glyph-name map, the crate computes the Python's advances, cmap and glyph classes, each mapping in the Python's order, and the font reads back to the same summary whether the request carries the Python's intent or the sources;
- over every case the fixture writer writes, the hand-made sources of that suite's rule tests among them, the same, read back against a font that is not the case's, which the computation does not read, but for the cases on which the crate follows the compile and the Python does not (`DEPARTURES`, by name), where the two differ as stated there;
- each refusal is the Python's, word for word, on a hand-made store;
- over the pipeline's mini fixture, its fonts of runes alone and its runes compiled with this checkout's glyph files, the same;
- the watchdog every comparison's binary runs under kills one that runs too long or holds too much.

Every test that runs the binary takes `one_read_back`: an exclusive lock under the run's shared temporary directory, which every xdist worker sees, so one read-back of these tests runs at a time across the whole run.
"""

from __future__ import annotations

import importlib.util
import subprocess
import sys
import textwrap
from collections.abc import Iterator
from pathlib import Path

import pytest

from engine.pipeline import build_exec, compile_exec, fixtures, run_build
from engine.pipeline.model import GlyphRecord
from engine.review import store_lock
from engine.test_font_intent import METADATA, STORES
from engine.test_readback_exec import EMPTY_PLAN, MINI_FONT
from engine.tools import intent_parity as parity

REPO_ROOT = Path(__file__).resolve().parent.parent
MAKER = REPO_ROOT / "engine" / "build-rs" / "tests" / "fixtures" / "make_intent_fixtures.py"
# The font and plan a comparison reads back where its sources' own font is not compiled: the review app's mini Senior against a plan that plans nothing.
ANY_FONT = parity.Subject(MINI_FONT, EMPTY_PLAN.encode())


def _maker():
    spec = importlib.util.spec_from_file_location("make_intent_fixtures", MAKER)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


MAKER_MODULE = _maker()
MAKER_CASES = {case.name: case for case in MAKER_MODULE.cases()}


@pytest.fixture
def one_read_back(tmp_path_factory, request) -> Iterator[None]:
    """Hold the run-wide read-back lock for the length of a test, as the module docstring says, the binary built before it."""
    basetemp = tmp_path_factory.getbasetemp()
    root = basetemp.parent if hasattr(request.config, "workerinput") else basetemp
    build_exec.ensure_built()
    with store_lock.hold_flock(root / "intent-parity-one.lock"):
        yield


def test_the_crate_s_fixtures_and_goldens_are_what_the_python_writes():
    """The writer, run over the Python as it stands, writes every fixture and golden the crate's command-line tests read, byte for byte."""
    assert MAKER_MODULE.check() == []


@pytest.mark.usefixtures("one_read_back")
@pytest.mark.parametrize("label", list(STORES))
def test_the_crate_computes_the_python_s_intent_over_every_store(tmp_path, label):
    """Each store of `engine/test_font_intent.py`, written and compiled as that suite does it, gives the same intent on both sides, and its font reads back to one summary with either request field, with no divergence of the intent's."""
    text, runes, codepoints = STORES[label]
    root = tmp_path / "checkout"
    (root / "glyph_data").mkdir(parents=True)
    (root / "glyph_data" / "metadata.yaml").write_text(METADATA)
    (root / "glyph_data" / "store.yaml").write_text(textwrap.dedent(text))
    (root / "postscript_glyph_names.yaml").write_bytes(
        (REPO_ROOT / "postscript_glyph_names.yaml").read_bytes()
    )
    records = {
        index: GlyphRecord(name=name, bitmap=tuple(rows), y_offset=y_offset, advance_width=advance)
        for index, (name, rows, y_offset, advance) in enumerate(runes)
    }
    font = compile_exec.build_font(
        records,
        "# no rune features\n",
        root / "Senior-Regular.otf",
        glyph_files=compile_exec.font_data(root)[0],
        root=root,
    )
    sources = parity.Sources(tuple(records.values()), codepoints, root, whole=True)
    compared = parity.compare(sources, parity.Subject(font, EMPTY_PLAN.encode()), tmp_path / "read-back")
    assert compared.differences == ()
    assert ", 0 of the intent's" in compared.agreed


@pytest.mark.usefixtures("one_read_back")
@pytest.mark.parametrize(
    "name",
    [name for name, case in MAKER_CASES.items() if not name.startswith("refused-") and not case.departs],
)
def test_the_crate_computes_the_python_s_intent_over_every_fixture_case(tmp_path, name):
    """Each case the fixture writer writes gives the same intent on both sides, as the goldens hold through the crate's own tests, and a read-back answers one summary with either request field."""
    sources = MAKER_CASES[name].checkout(tmp_path / "checkout")
    compared = parity.compare(sources, ANY_FONT, tmp_path / "read-back")
    assert compared.differences == ()
    assert "advances" in compared.agreed


REFUSALS = {
    "refused-advance-float": "glyph_data/store.yaml: glyph b's advance_width is 6.0, where an advance is a whole number of pixels",
    "refused-advance-half": "glyph_data/store.yaml: glyph b's advance_width is 2.5, where an advance is a whole number of pixels",
    "refused-advance-proportional": "glyph_data/store.yaml: glyph b.prop's advance_width is 6.0, where an advance is a whole number of pixels",
    "refused-record-list": "glyph_data/store.yaml: glyph b is a list, where a glyph record is a mapping",
    "refused-record-int": "glyph_data/store.yaml: glyph b is an int, where a glyph record is a mapping",
    "refused-proportional-twice": "glyph_data/store.yaml: glyph b.alt.prop and glyph_data/store.yaml: glyph b.prop.alt both name b.alt in the proportional fonts, of which the compile keeps only the later; rename one",
    "refused-rune-advance": "the glyph chain: glyph qsPea's advance_width is 6.0, where an advance is a whole number of pixels",
    "refused-document-list": "{root}/glyph_data/store.yaml: a document is not a mapping of glyphs, kern_groups, kerning, metadata",
    "refused-document-key": "{root}/glyph_data/store.yaml: a document is not a mapping of glyphs, kern_groups, kerning, metadata",
    "refused-names-list": "{root}/postscript_glyph_names.yaml: the glyph-name map is no mapping",
}


def test_every_refusal_the_fixture_writer_writes_is_stated_here():
    assert {name for name in MAKER_CASES if name.startswith("refused-")} == set(REFUSALS)


@pytest.mark.usefixtures("one_read_back")
@pytest.mark.parametrize("name", list(REFUSALS))
def test_each_refusal_is_the_python_s_word_for_word(tmp_path, name):
    """A hand-made store for each refusal: `font_intent` raises `FontSourceError` and the crate refuses the request, both with the one message, which names the glyph and its glyph file relative to the checkout, or the file by its path."""
    root = (tmp_path / "checkout").resolve()
    sources = MAKER_CASES[name].checkout(root)
    compared = parity.compare(sources, ANY_FONT, tmp_path / "read-back")
    assert compared.differences == ()
    assert compared.agreed == f"both refuse: {REFUSALS[name].format(root=root)}"


# The fixture cases on which the crate follows the compile and the Python does otherwise, each with what the Python does: the exception it raises, or how its intent differs from the crate's, as `intent_parity.intent_differences` reports it.
DEPARTURES: dict[str, type[Exception] | list[str]] = {
    "departs-null-metadata": KeyError,
    "departs-proportional-name-unmapped": [
        "cmap: 1 code point(s) differ: U+F010 w.prop in Python and None in the crate"
    ],
    "departs-proportional-rune-name": [
        "advances: the crate lacks a.prop",
        "advances: the crate adds a",
        "cmap: 1 code point(s) differ: U+0061 None in Python and a in the crate",
    ],
    "departs-proportional-rune-names-over-glyph-files": [
        "advances: the crate lacks a.prop",
        "advances: the crate lacks b.prop",
        "advances: the crate lacks c.prop",
        "advances: the crate lacks e.prop",
        "advances: the crate lacks d.prop.alt",
        "advances: … and 8 more",
        "cmap: 1 code point(s) differ: U+0061 None in Python and a in the crate",
    ],
    "departs-proportional-rune-names-in-merged-order": [
        "advances: the crate lacks a.prop.b.c",
        "advances: the crate lacks a.b.prop.c",
        "advances: a.b.c is 150 in Python and 200 in the crate",
    ],
}


def test_every_departure_the_fixture_writer_writes_is_stated_here():
    assert {name for name, case in MAKER_CASES.items() if case.departs} == set(DEPARTURES)


@pytest.mark.usefixtures("one_read_back")
@pytest.mark.parametrize("name", list(DEPARTURES))
def test_where_the_crate_follows_the_compile_the_python_departs_as_stated(tmp_path, name):
    """On each departing case the crate computes an intent, the one its own golden holds and `engine/build-rs/tests/intent_compile.rs` holds to the font the compile writes; the Python raises the exception stated, or computes an intent that differs from the crate's as stated."""
    sources = MAKER_CASES[name].checkout(tmp_path / "checkout")
    crate = parity.read_back(ANY_FONT, tmp_path / "read-back", intent_sources=sources.crate()).intent
    assert crate is not None
    stated = DEPARTURES[name]
    if isinstance(stated, type):
        with pytest.raises(stated):
            sources.python()
        return
    assert parity.intent_differences(sources.python().document(), crate) == stated


@pytest.mark.usefixtures("one_read_back")
def test_an_intent_the_crate_s_reader_refuses_is_refused_with_either_field(tmp_path):
    """The crate reads the intent it computed as it reads a given one: an advance past the intent's 16 bits, which both sides compute, is refused in the same words whether the request carries the Python's intent or the sources."""
    case = MAKER_MODULE.Case("wide", "an advance past 16 bits", "glyphs:\n  b: {advance_width: 2000}\n")
    compared = parity.compare(case.checkout(tmp_path / "checkout"), ANY_FONT, tmp_path / "read-back")
    assert compared == parity.Compared(
        (), 'both requests are refused: intent.advances["b"] is 100000, outside 0 to 65535'
    )


@pytest.fixture(scope="module")
def mini(tmp_path_factory):
    return parity.mini_subjects(tmp_path_factory.mktemp("intent-parity-mini"))


@pytest.mark.usefixtures("one_read_back")
@pytest.mark.parametrize("label", ["runes-alone", "undispatched", "whole"])
def test_the_crate_computes_the_python_s_intent_over_the_mini_fixture(mini, tmp_path, label):
    """The mini fixture's fonts of runes alone, dispatched and not, and its runes compiled with this checkout's glyph files and Bold, each read back clean against the Python emitters' plan with either request field, the intent the same on both sides."""
    sources, subject = mini[label]
    compared = parity.compare(sources, subject, tmp_path / "read-back")
    assert compared.differences == ()
    assert "read-back passes with 0 divergence(s)" in compared.agreed
    assert sources.whole == (label == "whole")


def test_a_difference_is_named():
    """An intent that differs in a value, a key, an order or a code point is reported, each kind in its own line."""
    python = {
        "advances": {"a": 350, "b": 250, "c": 100},
        "cmap": [[97, "a"], [98, "b"]],
        "glyph_classes": {"a": 1},
    }
    assert parity.intent_differences(python, python) == []
    other = {
        "advances": {"a": 350, "b": 300, "d": 100},
        "cmap": [[97, "a"], [98, "c"], [99, "c"]],
        "glyph_classes": {},
    }
    assert parity.intent_differences(python, other) == [
        "advances: the crate lacks c",
        "advances: the crate adds d",
        "advances: b is 250 in Python and 300 in the crate",
        "glyph_classes: the crate lacks a",
        "cmap: 2 code point(s) differ: U+0062 b in Python and c in the crate, U+0063 None in Python and c in the crate",
    ]
    reordered = {**python, "advances": {"b": 250, "a": 350, "c": 100}}
    assert parity.intent_differences(python, reordered) == [
        "advances: the order differs from entry 0, a in Python and b in the crate"
    ]


def test_the_watchdog_kills_a_binary_that_runs_too_long_or_holds_too_much(monkeypatch):
    """`watched` kills the process it started once it runs past its seconds or holds more than its bytes resident, and raises `Watched`."""
    monkeypatch.setattr(build_exec, "ensure_built", lambda: None)

    def spawn(arguments, *, stdin, pass_fds=()):
        return subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(60)"],
            stdin=stdin,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )

    monkeypatch.setattr(build_exec, "spawn", spawn)
    with pytest.raises(parity.Watched, match="it ran past 0.2 seconds"):
        parity.watched({}, seconds=0.2)
    with pytest.raises(parity.Watched, match="bytes resident, past 1000"):
        parity.watched({}, most_bytes=1000)


def test_a_checkout_whose_table_reuse_inputs_moved_is_named(tmp_path):
    """`untouched` names neither the table driver digest nor the structure stamp over a copy of the code they hash, the driver's alone once a constant the driver reaches differs in the copy, and the stamp's alone once a source of the kernel crate does."""
    spec = fixtures.mini_spec()
    driver = tmp_path / "engine" / "pipeline" / "run_build.py"
    for path in (
        REPO_ROOT / driver.relative_to(tmp_path),
        *run_build.table_build_code_paths(REPO_ROOT),
    ):
        copied = tmp_path / path.relative_to(REPO_ROOT)
        copied.parent.mkdir(parents=True, exist_ok=True)
        copied.write_bytes(path.read_bytes())

    def moved() -> list[str]:
        return [line.split(" moved from ")[0] for line in parity.untouched(spec, tmp_path)]

    assert moved() == []
    source = driver.read_text(encoding="utf-8")
    assert source.count('SEGMENT_ROUTE = "segment"') == 1
    driver.write_text(
        source.replace('SEGMENT_ROUTE = "segment"', 'SEGMENT_ROUTE = "segments"'), encoding="utf-8"
    )
    assert moved() == ["table_driver_digest"]
    driver.write_text(source, encoding="utf-8")
    crate = tmp_path / "engine" / "kernel-rs" / "src" / "main.rs"
    crate.write_text(crate.read_text(encoding="utf-8") + "fn other() {}\n", encoding="utf-8")
    assert moved() == ["memo_structure_stamp"]


@pytest.mark.parametrize(
    ("kept", "status"),
    [("both", 0), ("no-bold", 1), ("another-bold", 1), ("another-regular", 1)],
)
def test_a_font_that_is_not_the_build_directory_s_fails_the_command(
    monkeypatch, tmp_path, capsys, kept, status
):
    """The command exits 0 when the two sides agree and the fonts the chain compiled are the build directory's, and 1, naming the font, when the directory lacks one or holds another, though the two sides agree."""
    regular, bold = "Senior-Regular.otf", run_build.BOLD_FONT
    build = tmp_path / "build"
    build.mkdir()
    held = {regular: b"regular", bold: b"bold"}
    changed = {"no-bold": bold, "another-bold": bold, "another-regular": regular}.get(kept)
    for name, made in held.items():
        if name != changed:
            (build / name).write_bytes(made)
        elif not kept.startswith("no-"):
            (build / name).write_bytes(made + b"!")

    def live_subject(spec, directory, out):
        out.mkdir(parents=True)
        for name, made in held.items():
            (out / name).write_bytes(made)
        return None, None

    monkeypatch.setattr(parity.spec_load, "load_default_spec", lambda: None)
    monkeypatch.setattr(build_exec, "ensure_built", lambda: None)
    monkeypatch.setattr(run_build, "head_commit", lambda: None)
    monkeypatch.setattr(parity, "live_subject", live_subject)
    monkeypatch.setattr(
        parity, "compare", lambda *arguments, commit=None: parity.Compared((), "the same intent")
    )
    assert parity.main(["--build", str(build), "--out", str(tmp_path / "out")]) == status
    printed = capsys.readouterr().out.splitlines()
    assert printed[0] == "live: equal; the same intent"
    assert [line.split()[1].rstrip(":") for line in printed if " NOT " in line] == (
        [] if changed is None else [changed]
    )
