"""The kern inventory's Python side: the digest of its pages and glyph-name map that the review server compares with the one the font builder stamps (`kern_inventory.sources_digest`), the builder's table of HTML 4.01's named references, held to Python's, and the position check over what a run wrote (`engine/fixtures/inventory_check.py`), which a build makes in its own process (`engine/build-blood/inventory_gate_tests.blood` holds what the build says of it). When the inventory is kept and when it is written anew, the witness search, the document, its shape and the Manual's words are the build package's to test (`engine/build-blood/after_tables_tests.blood` and the `kern_inventory` tests beside it), and the position check's shaping is the sweep package's (`engine/sweep-blood/check_inventory_tests.blood` and the runs of the case folder `engine/sweep-blood/fixtures/runs/pins/`).

`head_line`, `write_head` and `write_tables` write a build directory of tables from tables in memory, as a build leaves them for the kern stage to read; the sweeps' session build (`engine/fixtures/sweep_cases.py`) uses them too.

The tests that run the program over a build's tables or the live spec take `one_inventory`, an exclusive lock under the run's shared temporary directory, which every xdist worker sees, so one of them runs at a time across the whole run.
"""

from __future__ import annotations

import copy
import gzip
import hashlib
import json
import warnings
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from engine.fixtures import chain_runs, drawn_glyphs, inventory_check, table_runs
from engine.pipeline import fingerprint, fixtures, kern, kern_inventory, kernel_exec, kernel_io, row_delta
from engine.pipeline import table as table_module
from engine.pipeline.table import DecisionTable, JoinTable
from engine.review import store_lock
from engine.test_glyph_chain_exec import kernable_spec
from engine.test_sweep_boundary import mini  # noqa: F401 (`mini` is a fixture)
from engine.tools import ams_program

REPO_ROOT = Path(__file__).resolve().parent.parent
STAMP = "kern-inventory-boundary"

ZWNJ = 0x200C


def head_line(decision: DecisionTable, stamp: str) -> str:
    """The table's head line, with its newline, holding the decision table's reachable cells, its beside lists, empty where it lists none, and their combinations, and no rule, stamped `stamp`: what the kern stage reads of a head."""
    head: dict[str, Any] = {
        "config": decision.config,
        "inputs": stamp,
        "identity_guard_rules": 0,
        "cited_provenance": [],
        "cells": [
            [cell.rune, cell.stance, cell.entry, cell.exit, list(cell.adjustments)]
            for cell in sorted(decision.reachable_cells(), key=lambda one: (one.rune, one.stance, str(one)))
        ],
        "deep_classes": [],
        "rules": [],
    }
    for key in table_module.BESIDE_KEYS:
        head[key] = sorted(getattr(decision, key) or ())
    head["combinations"] = {
        "sets": list(decision.combinations.sets),
        "beside": {key: list(decision.combinations.beside.get(key, ())) for key in table_module.BESIDE_KEYS},
        "rules": [],
    }
    return f"# {table_module.WINDOWS_FORMAT}\t{json.dumps(head)}\n"


def write_head(out_dir: Path, line: str, stamp: str) -> None:
    """Write the table's head file around the head line `line` and its windows head stamped `stamp` over it, under `out_dir`, as a build commits them."""
    out_dir.mkdir(parents=True, exist_ok=True)
    head_file = table_module.windows_head_file(out_dir)
    with open(head_file, "wb") as raw, gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as handle:
        handle.write(line.encode())
    output = table_module.WINDOWS_OUTPUT
    stamps = {
        table_module.INPUTS_STAMP: stamp,
        table_module.HEAD_FILE_STAMP: {
            "name": head_file.name,
            "size": head_file.stat().st_size,
            "sha256": fingerprint.file_sha256(head_file),
        },
    }
    base = row_delta.Part(row_delta.base_name(output, 0), 0, "", 0, 0)
    fixtures.put_head(out_dir, row_delta.Head(output, 0, 0, stamps, base, (), row_delta.MERGE_KEY))


def write_tables(out_dir: Path, tables: tuple[DecisionTable, JoinTable], stamp: str) -> None:
    """Write the table's head (`head_line`, `write_head`) and join table under `out_dir`, as a build leaves them for the kern stage to read."""
    decision, joins = tables
    write_head(out_dir, head_line(decision, stamp), stamp)
    table_module.joins_path(out_dir).write_text(table_module.join_tsv(joins))


@pytest.fixture
def one_inventory(tmp_path_factory, request) -> Iterator[None]:
    """Hold the run-wide inventory lock for the length of a test, as the module docstring says, with the program built first."""
    basetemp = tmp_path_factory.getbasetemp()
    root = basetemp.parent if hasattr(request.config, "workerinput") else basetemp
    with store_lock.hold_flock(root / "kern-inventory-one.lock"):
        ams_program.ensure_built()
        ams_program.ensure_built()
        ams_program.ensure_built()
        yield


def test_the_stamp_names_the_tables_each_page_and_the_glyph_name_map_or_their_absence():
    """The stamp's `manual` half is the digest of the inventory's sources besides the tables: a line for each Manual page and then one for the glyph-name map, each its sha256 or `missing`, so an edit to a page or to the map, or either going missing, moves it."""
    missing = kern_inventory.sources_digest({}, None)
    lines = "\n".join(
        [f"{name}\tmissing" for name in kern_inventory.MANUAL_PAGES]
        + ["postscript_glyph_names.yaml\tmissing"]
    )
    assert missing == hashlib.sha256(lines.encode()).hexdigest()
    digests = {
        missing,
        kern_inventory.sources_digest({"site/the-manual.html": b"x"}, None),
        kern_inventory.sources_digest({}, b"period: 0x2E\n"),
        kern_inventory.sources_digest({}, b"period: 0x2F\n"),
    }
    assert len(digests) == 4


def moved(document: dict, *, glyph: bool) -> dict:
    """A copy of `document` with its first text of more than one glyph changed: its second glyph swapped for another glyph of the document, or its second glyph's position moved a pixel right."""
    changed = copy.deepcopy(document)
    text = next(text for text in changed["texts"] if len(text["glyphs"]) > 1)
    if glyph:
        text["glyphs"][1] = next(
            index for index in range(len(changed["glyphs"])) if index != text["glyphs"][1]
        )
    else:
        text["x"][1] += 1
    return changed


@pytest.mark.usefixtures("one_inventory")
def test_the_position_check_passes_a_run_s_inventory_and_names_what_differs(tmp_path):
    """HarfBuzz sets every text of the inventory a run writes as the inventory says, over the font the same run wrote, and the check names the text of a document with a glyph or a position moved."""
    spec, out = kernable_spec(), tmp_path / "out"
    out.mkdir()
    table_runs.build_tables(spec, tmp_path / "tables", inputs=STAMP)
    chain_runs.after_tables(spec, tmp_path / "tables", STAMP, out)
    target = out / kern_inventory.KERN_INVENTORY_JSON
    document = json.loads(target.read_text(encoding="utf-8"))
    copies, overlay = inventory_check.letter_copies(spec), kern.overlay_configs(spec)

    def problems() -> list[str]:
        return inventory_check.check_positions(out / "Senior-Regular.otf", target, copies, overlay)

    assert document["texts"] and problems() == []
    for glyph in (True, False):
        target.write_text(json.dumps(moved(document, glyph=glyph), ensure_ascii=False) + "\n")
        (problem,) = problems()
        assert problem.startswith("texts[")


def test_the_check_s_copies_are_the_glyph_chain_s(mini):
    """The position check names each letter's ss10 copy as the build's minting does (`drawn_glyphs.mint_raw_glyphs`, which the glyph chain's minting is held to)."""

    assert inventory_check.letter_copies(mini.spec) == drawn_glyphs.mint_raw_glyphs(mini.spec)[2]


def _echoed(spec, directory: Path, root: Path, names: Path, *, marks: bool) -> dict:
    """The inventory section of the kern request the binary builds over `spec` with no settled cell, the pages under `root` and the map `names`; without `marks`, from a kern payload with no kern glyph."""
    write_tables(
        directory,
        (DecisionTable(config=table_module.TABLE), JoinTable(config=table_module.TABLE, rows=())),
        STAMP,
    )
    request = chain_runs.request_document(spec, directory, STAMP, configs=("default",))
    request["format"] = "ams-kern-inventory-request/2"
    request["inventory"] = {
        "pages": [{"name": name, "path": str(root / name)} for name in kern_inventory.MANUAL_PAGES],
        "glyph_names": str(names),
        "target": str(directory / kern_inventory.KERN_INVENTORY_JSON),
    }
    if not marks:
        request["kern"] = {**kernel_io.kern_payload(spec), "kern_glyphs": {}, "kern_groups": {}}
    path = directory / "request.json"
    path.write_text(json.dumps(request))
    dump = str(kernel_exec._spec_dump(spec))
    return json.loads(ams_program.output("build", ["kern-inventory", dump, str(path), "--kern-request"]))[
        "inventory"
    ]


@pytest.mark.usefixtures("one_inventory")
def test_the_live_pages_are_read_and_stamped_with_the_digest_the_review_server_computes(tmp_path):
    """Over the Manual pages and the glyph-name map as they stand, with the live spec, the binary reads every reference the pages hold, and stamps them, with the glyph-name map, with the digest `sources_digest` gives, which the review server compares. With the kern glyphs' marks, `&zwnj;` joins the letters around it, and without them it splits them, so more words hold a ZWNJ with the marks. Each kern glyph is typed with its character's code point, a lowered form with its base's."""
    from engine.pipeline import spec_load

    with warnings.catch_warnings():
        warnings.simplefilter("ignore", spec_load.SpecWarning)
        spec = spec_load.load_default_spec()
    with_marks = _echoed(spec, tmp_path / "marked", REPO_ROOT, kern_inventory.GLYPH_NAMES, marks=True)
    without = _echoed(spec, tmp_path / "bare", REPO_ROOT, kern_inventory.GLYPH_NAMES, marks=False)
    digest = kern_inventory.sources_digest(
        kern_inventory.read_manual_pages(REPO_ROOT), kern_inventory.read_glyph_name_map()
    )
    assert with_marks["stamp"] == without["stamp"] == {"tables": STAMP, "manual": digest}
    assert with_marks["words"] and without["words"]
    assert sum(ZWNJ in word for word in with_marks["words"]) > sum(ZWNJ in word for word in without["words"])
    marks = with_marks["marks"]
    assert set(marks) == set(spec.kern_glyphs) and without["marks"] == {}
    assert (marks["period"], marks["periodcentered.lowered"], marks["quotedblleft"]) == (0x2E, 0xB7, 0x201C)


# The font builder's table of named references, and how its source opens one of so many entries.
NAMED_REFERENCES = (
    "engine/build-blood/html4_entities.blood",
    "priv const HTML4_REFERENCES: [(str, u32); {}] =",
)


def test_the_named_references_the_program_decodes_are_html_4_01_s():
    """The program's table of named references is Python's `html.entities.name2codepoint`, name for name and code point for code point, sorted by name as the program's lookup needs."""
    import html.entities
    import re

    path, opening = NAMED_REFERENCES
    source = (REPO_ROOT / path).read_text(encoding="utf-8")
    entries = [(name, int(point, 16)) for name, point in re.findall(r'\("(\w+)", 0x([0-9A-F]+)\)', source)]
    assert dict(entries) == html.entities.name2codepoint
    assert [name for name, _ in entries] == sorted(html.entities.name2codepoint, key=str.encode)
    assert opening.format(len(entries)) in source
