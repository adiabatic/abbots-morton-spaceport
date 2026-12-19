"""The kern inventory in the build binary (`ams-build kern-inventory`, `engine/tools/kern_inventory_exec.py`) and its position check in the sweep binary (`ams-sweep check-inventory`) held to the Python they stand beside (`engine/pipeline/kern_inventory.py`, `engine/tools/kern_inventory_parity.py`):

- the command-line fixtures and goldens of `engine/build-rs/tests/kern_inventory.rs` are what their writer writes from the Python as it stands (`make_kern_inventory_fixtures.py --check`), so the crate's tests hold it to the Python as it stands;
- over `engine/test_sweep_font.py`'s mini font and its tables, settled through the kernel, the binary writes the Python's document byte for byte, through a staging file the position check reads before it is put in place, keeps it while its stamp holds and rebuilds it when a page moves the stamp, and counts each write as `output_sink` counts one; and the position check names the texts of a document with a glyph or a position moved in the Python's words;
- each refusal reaches the caller as the Python raises it: `KernInventoryError`, `kern.KernInternalError`, `kern.KernError`, and the binary's own refusal of its input as `KernInventoryRunError`;
- the Manual's words over the live pages, with the live spec's marks and without, the kern glyphs' code points over the live glyph-name map, and the pages' digest are the Python's, and over hand-written pages with every reference form the binary reads what the Python reads, but refuses a named reference outside the ones the pages use, with its page and line, where the Python would decode or keep it.

Every test that runs a binary takes `one_inventory`: an exclusive lock under the run's shared temporary directory, which every xdist worker sees, so one inventory process runs at a time across the whole run, and the bound `engine/test_sweep_run_parity.py` holds its drivers to, which kills every process the test started past its time or its memory and fails the test when one is left.
"""

from __future__ import annotations

import importlib.util
import json
import os
from collections.abc import Iterator
from pathlib import Path

import pytest

from engine.pipeline import build_exec, conform, kern, kern_inventory, kernel_exec, kernel_io, output_sink
from engine.review import store_lock
from engine.test_sweep_font import TABLE_CONFIGS, mini  # noqa: F401 (`mini` is a fixture)
from engine.test_sweep_run_parity import _bounded
from engine.tools import kern_inventory_exec as exec_
from engine.tools import kern_inventory_parity as parity
from engine.tools import sweep_binary

REPO_ROOT = Path(__file__).resolve().parent.parent
MAKER = REPO_ROOT / "engine" / "build-rs" / "tests" / "fixtures" / "make_kern_inventory_fixtures.py"
STAMP = "kern-inventory-parity"


@pytest.fixture
def one_inventory(tmp_path_factory, request) -> Iterator[None]:
    """Hold the run-wide inventory lock and the bound for the length of a test, as the module docstring says. The three binaries are built before the bound starts, so a `cargo build` is not counted against it."""
    basetemp = tmp_path_factory.getbasetemp()
    root = basetemp.parent if hasattr(request.config, "workerinput") else basetemp
    with store_lock.hold_flock(root / "kern-inventory-one.lock"):
        kernel_exec.ensure_built()
        build_exec.ensure_built()
        sweep_binary.ensure_built()
        with _bounded():
            yield


def _maker():
    spec = importlib.util.spec_from_file_location("make_kern_inventory_fixtures", MAKER)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.usefixtures("one_inventory")
def test_the_crate_s_fixtures_and_goldens_are_what_the_python_writes(tmp_path):
    """The writer, run over the Python as it stands, writes every fixture and golden the crate's command-line tests read, byte for byte."""
    maker = _maker()
    fixtures, golden = tmp_path / "fixtures", tmp_path / "golden"
    maker.write_all(fixtures, golden)
    assert maker.differences(fixtures, maker.FIXTURES) == []
    assert maker.differences(golden, maker.GOLDEN) == []


def _mini_inputs(mini, directory: Path, root: Path = REPO_ROOT) -> parity.Inputs:
    """The mini font's tables, built by the crate and written as a build leaves them, read under `root`'s Manual pages."""
    tables = {
        config: kernel_exec.build_tables(mini.spec, conform.features_for_config(config))
        for config in TABLE_CONFIGS
    }
    parity.write_tables(directory, tables, STAMP)
    return parity.Inputs(tables=directory, configs=TABLE_CONFIGS, stamp=STAMP, root=root)


def _pages(root: Path, manual: str) -> Path:
    (root / "site").mkdir(parents=True, exist_ok=True)
    (root / kern_inventory.MANUAL_PAGES[0]).write_text(manual, encoding="utf-8")
    return root


@pytest.mark.usefixtures("one_inventory")
def test_the_mini_inventory_is_the_pythons_and_is_checked_before_it_is_put_in_place(
    mini, tmp_path, monkeypatch
):
    """Through the kernel, the binary writes the Python's document over the mini font's tables and a page of its words; the write goes through a staging file the position check reads first, is counted as `output_sink` counts it, is kept while the stamp holds, and is rebuilt when a page moves the stamp. The position check finds the mini font as the inventory says, and names the texts of a document with a glyph or a position moved as the Python names them."""
    root = _pages(tmp_path / "root", "<p>\ue650\ue652 \ue670&zwnj;\ue650 \ue665\ue670 &#xE652;\ue679</p>\n")
    inputs = _mini_inputs(mini, tmp_path / "build", root)
    data, outcome = parity.python_inventory(mini.spec, inputs)
    document = json.loads(data)
    assert sum(1 for text in document["texts"] if text["manual"]) >= 3
    copies = kern_inventory.letter_copies(mini.spec)
    overlay = kern.overlay_configs(mini.spec)
    assert parity.python_positions(document, mini.font, copies, overlay) == []
    out = tmp_path / "out"
    out.mkdir()
    counts = tmp_path / "counts.tsv"
    counts.write_text("")
    monkeypatch.setenv(output_sink.OUTPUT_COUNTS_ENV, str(counts))
    written = exec_.write_inventory(
        mini.spec, inputs.tables, inputs.configs, STAMP, out, mini.font, repo_root=root
    )
    target = out / kern_inventory.KERN_INVENTORY_JSON
    assert target.read_bytes() == data
    assert (written.texts, written.pairs, written.settled, dict(written.sources)) == (
        outcome.texts,
        outcome.pairs,
        outcome.settled,
        dict(outcome.sources),
    )
    assert written.resident is None or written.resident > 0
    assert counts.read_text() == f"changed\t{len(data)}\n"
    before = os.stat(target)
    assert exec_.write_inventory(
        mini.spec, inputs.tables, inputs.configs, STAMP, out, mini.font, repo_root=root
    ).kept
    assert (os.stat(target).st_mtime_ns, os.stat(target).st_ino) == (before.st_mtime_ns, before.st_ino)
    assert counts.read_text() == f"changed\t{len(data)}\n"
    with (root / kern_inventory.MANUAL_PAGES[0]).open("a", encoding="utf-8") as handle:
        handle.write("<p>\ue652\ue650</p>\n")
    rebuilt = exec_.write_inventory(mini.spec, inputs.tables, inputs.configs, STAMP, out, repo_root=root)
    assert not rebuilt.kept and os.stat(target).st_ino != before.st_ino
    assert kern_inventory.stamp_of(target) == kern_inventory.inventory_stamp(
        STAMP, kern_inventory.read_manual_pages(root)
    )
    assert counts.read_text().splitlines()[-1].startswith("changed\t")
    for glyph in (True, False):
        moved = parity.moved(document, glyph=glyph)
        path = tmp_path / f"moved-{glyph}.json"
        path.write_text(json.dumps(moved, ensure_ascii=False, separators=(",", ":")) + "\n")
        expected = parity.python_positions(moved, mini.font, copies, overlay)
        assert expected and exec_.check_positions(mini.font, path, copies, overlay) == expected
        assert str(exec_.disagreement(expected, mini.font)).startswith(
            f"{len(expected)} kern inventory text(s) disagree with HarfBuzz on {mini.font} with kern off: texts["
        )


@pytest.mark.usefixtures("one_inventory")
def test_the_kern_request_is_the_pythons_cell_for_cell(mini, tmp_path):
    """The kern request the binary builds in memory over the mini font's tables is the one the Python hands the kernel, but for each table's join path: every cell in its order, so every index the document holds counts through the same cells."""
    root = _pages(tmp_path / "root", "<p>\ue650\ue652 \ue670&zwnj;\ue650</p>\n")
    inputs = _mini_inputs(mini, tmp_path / "build", root)
    python = parity.python_request(mini.spec, inputs)
    rust = parity.rust_request(mini.spec, inputs)
    assert parity.request_differences(python, rust) == []
    assert [entry["cell"] for entry in rust["cells"]] == [entry["cell"] for entry in python["cells"]]
    assert len(rust["realized"]) == len(python["realized"]) and rust["ss10"] == python["ss10"]


def _refusal(call, *arguments) -> tuple[type, str]:
    with pytest.raises(Exception) as caught:
        call(*arguments)
    return type(caught.value), str(caught.value)


@pytest.mark.usefixtures("one_inventory")
def test_each_refusal_reaches_the_caller_as_the_python_raises_it(tmp_path):
    """A witness the ladder refuses, an ss10 copy whose source cell has a live side and two incomparable kern records end the binary's run as they end the Python's, with the same exception and message; a request the binary refuses raises `KernInventoryRunError` with its one line."""
    maker = _maker()
    previous = Path.cwd()
    os.chdir(tmp_path)
    try:
        cases = {case.name: case for case in maker.cases(Path("."))}
    finally:
        os.chdir(previous)
    for case in cases.values():
        if case.built is not None:
            case.built = tmp_path / case.built
    for name, raised in (
        ("world-refused", kern_inventory.KernInventoryError),
        ("marked-unnamed", kern_inventory.KernInventoryError),
        ("mini", kern.KernInternalError),
        ("world-issues", kern.KernError),
    ):
        case = cases[name]
        tables = tmp_path / f"{name}-tables"
        for config, (line, joins) in maker._head_lines(case).items():
            parity.write_head(tables, config, line, maker.STAMP)
            (tables / f"joins-{config}.tsv").write_text(joins)
        names = tmp_path / f"{name}-names.yaml"
        names.write_text(
            "".join(f"{glyph}: {point}\n" for glyph, point in case.glyph_names.items()) or "{}\n"
        )
        root = _pages(tmp_path / f"{name}-root", case.pages.get(kern_inventory.MANUAL_PAGES[0], ""))
        inputs = parity.Inputs(
            tables=tables,
            configs=case.configs,
            stamp=maker.STAMP,
            root=root,
            glyph_names=names,
            answers=None if case.answers is None else tuple(case.answers),
            unlisted=case.unlisted,
        )
        python = _refusal(parity.python_inventory, case.spec, inputs)
        rust = _refusal(parity.rust_inventory, case.spec, inputs, tmp_path / f"{name}.json")
        assert python[0] is raised, (name, python)
        assert rust == python, name
        if raised is kern.KernError:
            assert "E-KERN-INCOMPARABLE" in python[1]
        assert not (tmp_path / f"{name}.json").exists()
    with pytest.raises(exec_.KernInventoryRunError) as caught:
        exec_.run(cases["world-refused"].spec, {"format": exec_.REQUEST_FORMAT})
    assert str(caught.value).startswith("/") and "the request holds no `inventory` section" in str(
        caught.value
    )
    assert "\n" not in str(caught.value)


def _live_spec():
    import warnings

    from engine.pipeline import spec_load

    with warnings.catch_warnings():
        warnings.simplefilter("ignore", spec_load.SpecWarning)
        return spec_load.load_default_spec()


def _echoed_words(spec, tables: Path, root: Path, names: Path, *, marks: bool) -> dict:
    """The inventory section of the kern request the binary builds over `spec` with no settled cell, the pages under `root` and the map `names`; without `marks`, from a kern payload with no kern glyph."""
    parity.write_tables(tables, {"default": (_empty_head(), _no_joins())}, STAMP)
    inputs = parity.Inputs(tables=tables, configs=("default",), stamp=STAMP, root=root, glyph_names=names)
    payload = None if marks else {**kernel_io.kern_payload(spec), "kern_glyphs": {}, "kern_groups": {}}
    return parity.rust_request(spec, inputs, payload=payload)["inventory"]


def _empty_head():
    from engine.pipeline.table import DecisionTable

    return DecisionTable(config="default")


def _no_joins():
    from engine.pipeline.table import JoinTable

    return JoinTable(config="default", rows=())


@pytest.mark.usefixtures("one_inventory")
def test_the_live_pages_words_code_points_and_digest_are_the_pythons(tmp_path):
    """Over the Manual pages and the glyph-name map as they stand, with the live spec: the words with the kern glyphs' marks, where `&zwnj;` joins the letters around it, and without them, where it splits them, so fewer words hold a ZWNJ; each kern glyph's code point; and the pages' digest, which the Python keeps for the review server's staleness check."""
    spec = _live_spec()
    pages = kern_inventory.read_manual_pages(REPO_ROOT)
    marks = kern_inventory.glyph_codepoints(spec)
    with_marks = _echoed_words(spec, tmp_path / "marked", REPO_ROOT, exec_.GLYPH_NAMES, marks=True)
    without = _echoed_words(spec, tmp_path / "bare", REPO_ROOT, exec_.GLYPH_NAMES, marks=False)
    expected = [
        list(word) for word in kern_inventory.manual_words(pages, parity.letters(spec), marks.values())
    ]
    bare = [list(word) for word in kern_inventory.manual_words(pages, parity.letters(spec))]
    assert with_marks["words"] == expected
    assert without["words"] == bare
    assert with_marks["marks"] == marks and without["marks"] == {}
    assert with_marks["stamp"] == {"tables": STAMP, "manual": kern_inventory.manual_digest(pages)}
    zwnj = 0x200C
    assert sum(zwnj in word for word in expected) > sum(zwnj in word for word in bare)


@pytest.mark.usefixtures("one_inventory")
def test_hand_written_pages_read_every_reference_form_as_the_python_does(tmp_path):
    """Over pages holding numeric references in decimal and hexadecimal, inside a tag and out, named references of HTML 4.01's, those the Manual pages use and others (`&lsquo;`, `&mdash;`, `&quot;`, `&middot;`), `&zwnj;` between letters, references the marked reading never reads (inside an attribute and a comment), a mark against a letter and a missing page, the binary reads the Python's words with marks and without, and the Python's digest. A name HTML 4.01 lacks and a reference with no `;` are refused with marks, with the page and the line, and read as the Python reads them without; a numeric reference to a noncharacter is refused on both readings."""
    from engine import test_kern_glyphs

    spec = test_kern_glyphs.load(tmp_path / "sources")
    names = tmp_path / "names.yaml"
    names.write_text("period: 0x2E\nperiodcentered: 0xB7\nquotedblleft: 0x201C\nqsAngleParenLeft: 0xE66E\n")
    named = "&amp;&ensp;&gt;&lt;&minus;&nbsp;&pound;&rsquo;&lsquo;&mdash;&quot;"
    manual = (
        '<p title="&#xE670; &bogus; &#xFFFF">&#58982;&#xe652;&zwnj;\ue670 &ldquo;\ue670\ue652.&rdquo; '
        f"\ue666\u00b7&zwnj;\ue670 {named}\ue652&#x2E; \ue666&middot;\ue670</p>\n<!-- \ue670 &mdash &ZWNJ; -->\n"
    )
    root = _pages(tmp_path / "root", manual)
    pages = kern_inventory.read_manual_pages(root)
    assert pages[kern_inventory.MANUAL_PAGES[1]] is None
    marks = parity.glyph_codepoints(spec, names)
    with_marks = _echoed_words(spec, tmp_path / "marked", root, names, marks=True)
    without = _echoed_words(spec, tmp_path / "bare", root, names, marks=False)
    assert with_marks["words"] == [
        list(word) for word in kern_inventory.manual_words(pages, parity.letters(spec), marks.values())
    ]
    assert without["words"] == [
        list(word) for word in kern_inventory.manual_words(pages, parity.letters(spec))
    ]
    assert with_marks["words"] != without["words"]
    assert with_marks["stamp"]["manual"] == kern_inventory.manual_digest(pages)
    for at, (page, refused) in enumerate(
        (
            (
                "<p>\n\ue670&quot\ue652</p>\n",
                {True: "site/index.html:2: &quot is no whole character reference"},
            ),
            (
                "<p>\n\ue670&AMP;\ue652</p>\n",
                {True: "site/index.html:2: &AMP; names no character of HTML 4.01's"},
            ),
            (
                "<p>\n\n\ue670&#xFDD0;\ue652</p>\n",
                {
                    True: "site/index.html:3: the numeric character reference &#xFDD0; names no character",
                    False: "site/index.html:3: the numeric character reference &#xFDD0; names no character",
                },
            ),
        )
    ):
        (root / kern_inventory.MANUAL_PAGES[1]).write_text(page, encoding="utf-8")
        pages = kern_inventory.read_manual_pages(root)
        for marked in (True, False):
            where = tmp_path / f"refused-{at}-{marked}"
            if marked in refused:
                with pytest.raises(exec_.KernInventoryRunError) as caught:
                    _echoed_words(spec, where, root, names, marks=marked)
                assert str(caught.value).startswith(refused[marked])
            else:
                read = _echoed_words(spec, where, root, names, marks=marked)
                assert read["words"] == [
                    list(word) for word in kern_inventory.manual_words(pages, parity.letters(spec))
                ]


def test_the_named_references_the_crate_decodes_are_html_4_01_s():
    """The crate's table of named references (`engine/build-rs/src/kern_inventory/html4_entities.rs`) is Python's `html.entities.name2codepoint`, name for name and code point for code point, sorted by name as the crate's lookup needs."""
    import html.entities
    import re

    source = (REPO_ROOT / "engine" / "build-rs" / "src" / "kern_inventory" / "html4_entities.rs").read_text(
        encoding="utf-8"
    )
    entries = [(name, int(point, 16)) for name, point in re.findall(r'\("(\w+)", 0x([0-9A-F]+)\)', source)]
    assert dict(entries) == html.entities.name2codepoint
    assert [name for name, _ in entries] == sorted(html.entities.name2codepoint, key=str.encode)
    assert f"pub const NAMED: [(&str, u32); {len(entries)}]" in source


@pytest.mark.usefixtures("one_inventory")
def test_a_configuration_token_is_refused_as_the_kernel_refuses_it(tmp_path):
    """A table whose configuration token is not its features' canonical form, or names a feature the spec never mentions, fails the binary's witness search as it fails the kernel's `kern-inventory`, in the kernel's words (`config_features` and `feature_syms`, private to the kernel's binary, which the crate restates), past the request's and the spec's paths."""
    import dataclasses

    from engine.pipeline.table import JoinTable
    from engine.test_glyph_chain_exec import kernable_spec

    spec = kernable_spec()
    decision, joins = kernel_exec.build_tables(spec, frozenset())
    for token, said in (
        ("ss05+ss03", "ss05+ss03 is not a configuration token in --configs= form"),
        ("ss99", "ss99 is a feature this spec never mentions"),
    ):
        tables = tmp_path / token
        other = (dataclasses.replace(decision, config=token), JoinTable(config=token, rows=joins.rows))
        parity.write_tables(tables, {"default": (decision, joins), token: other}, STAMP)
        inputs = parity.Inputs(tables=tables, configs=("default", token), stamp=STAMP, root=tmp_path)
        with pytest.raises(kernel_exec.KernelRunError) as python:
            parity.python_inventory(spec, inputs)
        with pytest.raises(exec_.KernInventoryRunError) as rust:
            parity.rust_inventory(spec, inputs, tmp_path / f"{token}.json")
        assert str(python.value).rsplit(": ", 1)[-1] == str(rust.value).rsplit(": ", 1)[-1] == said
