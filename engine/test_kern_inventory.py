"""The kern inventory's Python side: the digest of its pages and glyph-name map that the review server compares with the one the crate stamps (`kern_inventory.sources_digest`), each program's table of HTML 4.01's named references, held to Python's, and the gates' position check over what a build wrote (`run_build_gates.kern_inventory_check_failure`, `engine/tools/check_inventory_exec.py`). engine/test_after_tables_exec.py holds the run that writes it, and engine/test_run_build_green.py where the gates run the check and how a red one ends the run. When the inventory is kept and when it is written anew, the witness search, the document, its shape and the Manual's words are the crates' to test (`engine/build-rs/tests/after_tables.rs`, `engine/build-rs/tests/kern_inventory.rs` and the build crate's unit tests), and the position check's shaping is the sweep crate's (`engine/sweep-rs/tests/check_inventory.rs`).

`head_line`, `write_head` and `write_tables` write a build directory of tables from tables in memory, as a build leaves them for the kern stage to read; the sweeps' fixture writers (`engine/fixtures/make_sweep_mini.py`, and the build crate's `make_sweep_facts_fixtures.py`) use them too.

The tests that run the binaries over a build's tables or the live spec take `one_inventory`, an exclusive lock under the run's shared temporary directory, which every xdist worker sees, so one of them runs at a time across the whole run.
"""

from __future__ import annotations

import copy
import gzip
import hashlib
import json
import warnings
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any

import pytest

from engine.pipeline import (
    after_tables_exec,
    build_exec,
    fixtures,
    glyph_chain_exec,
    kern,
    kern_inventory,
    kernel_exec,
    kernel_io,
    minting,
    row_delta,
    table_build_exec,
)
from engine.pipeline import table as table_module
from engine.pipeline.table import DecisionTable, JoinTable
from engine.review import store_lock
from engine.test_glyph_chain_exec import kernable_spec
from engine.test_sweep_boundary import mini  # noqa: F401 (`mini` is a fixture)
from engine.tools import check_inventory_exec, sweep_binary

REPO_ROOT = Path(__file__).resolve().parent.parent
STAMP = "kern-inventory-boundary"

ZWNJ = 0x200C


def head_line(config: str, decision: DecisionTable, stamp: str) -> str:
    """A configuration's head line, with its newline, holding the decision table's reachable cells and beside lists and no rule, stamped `stamp`: what the kern stage reads of a head."""
    head: dict[str, Any] = {
        "config": config,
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
        labels = getattr(decision, key)
        if labels is not None:
            head[key] = sorted(labels)
    return f"# {table_module.WINDOWS_FORMAT}\t{json.dumps(head)}\n"


def write_head(out_dir: Path, config: str, line: str, stamp: str) -> None:
    """Write a configuration's head file around the head line `line` and its windows head stamped `stamp` over it, under `out_dir`, as a build commits them."""
    out_dir.mkdir(parents=True, exist_ok=True)
    head_file = table_module.windows_head_file(out_dir, config)
    with open(head_file, "wb") as raw, gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as handle:
        handle.write(line.encode())
    output = table_module.windows_output(config)
    stamps = {
        table_module.INPUTS_STAMP: stamp,
        table_module.HEAD_FILE_STAMP: {
            "name": head_file.name,
            "size": head_file.stat().st_size,
            "sha256": row_delta.file_sha256(head_file),
        },
    }
    base = row_delta.Part(row_delta.base_name(output, 0), 0, "", 0, 0)
    fixtures.put_head(out_dir, row_delta.Head(output, 0, 0, stamps, base, (), row_delta.MERGE_KEY))


def write_tables(out_dir: Path, tables: Mapping[str, tuple[DecisionTable, JoinTable]], stamp: str) -> None:
    """Write each configuration's head (`head_line`, `write_head`) and join table under `out_dir`, as a build leaves them for the kern stage to read."""
    for config, (decision, joins) in tables.items():
        write_head(out_dir, config, head_line(config, decision, stamp), stamp)
        (out_dir / f"joins-{config}.tsv").write_text(table_module.join_tsv(config, joins.rows))


@pytest.fixture
def one_inventory(tmp_path_factory, request) -> Iterator[None]:
    """Hold the run-wide inventory lock for the length of a test, as the module docstring says, with the three binaries built first."""
    basetemp = tmp_path_factory.getbasetemp()
    root = basetemp.parent if hasattr(request.config, "workerinput") else basetemp
    with store_lock.hold_flock(root / "kern-inventory-one.lock"):
        kernel_exec.ensure_built()
        build_exec.ensure_built()
        sweep_binary.ensure_built()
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


@pytest.fixture(scope="module")
def written(tmp_path_factory) -> Path:
    """A directory holding what the after-tables run writes over a mini build stamped `STAMP`, its inventory among it."""
    from engine.pipeline import defects, run_build

    root = tmp_path_factory.mktemp("kern-inventory")
    spec, out = kernable_spec(), root / "out"
    out.mkdir()
    tables, _digests = table_build_exec.build_tables(spec, root / "tables", inputs=STAMP)
    after_tables_exec.run(
        spec,
        root / "tables",
        list(tables),
        STAMP,
        out,
        namer_dots=glyph_chain_exec.namer_dot_glyphs(),
        allow=defects.read_allow(run_build.CONTACT_ALLOW_YAML),
        inventory=True,
        say=lambda line: None,
    )
    return out


@pytest.mark.usefixtures("one_inventory")
def test_the_gates_position_check_passes_a_build_s_inventory_and_names_what_differs(written, tmp_path):
    """HarfBuzz sets every text of the inventory a run writes as the inventory says, over the font the same run wrote, and the check names a document with a glyph or a position moved, text by text, with the count, the font and the first three. An inventory that is missing, of another format or stamped for other tables is due, so the check fails it without shaping anything."""
    from engine.pipeline import run_build_gates

    spec = kernable_spec()
    font, target = tmp_path / "Senior-Regular.otf", tmp_path / kern_inventory.KERN_INVENTORY_JSON
    font.write_bytes((written / font.name).read_bytes())
    document = json.loads((written / target.name).read_text(encoding="utf-8"))
    target.write_bytes((written / target.name).read_bytes())

    def failure() -> str | None:
        return run_build_gates.kern_inventory_check_failure(tmp_path, STAMP, spec)

    assert document["texts"] and failure() is None
    for glyph in (True, False):
        target.write_text(
            json.dumps(moved(document, glyph=glyph), ensure_ascii=False, separators=(",", ":")) + "\n"
        )
        problems = check_inventory_exec.check_positions(
            font,
            target,
            check_inventory_exec.letter_copies(spec),
            kern.overlay_configs(spec),
            texts=len(document["texts"]),
        )
        assert len(problems) == 1 and problems[0].startswith("texts[")
        assert (
            failure()
            == f"1 kern inventory text(s) disagree with HarfBuzz on {font} with kern off: {problems[0]}"
        )
    target.write_text(json.dumps({**document, "stamp": {**document["stamp"], "tables": "other"}}))
    assert "is stamped for other tables than the ones on disk" in (failure() or "")
    target.write_text(json.dumps({**document, "format": "ams-kern-inventory/0"}))
    assert (failure() or "").startswith(f"no kern inventory at {target}")
    target.unlink()
    assert (failure() or "").startswith(f"no kern inventory at {target}")


@pytest.mark.usefixtures("one_inventory")
def test_the_gates_only_check_holds_the_inventory_to_the_facing_pairs(written, tmp_path):
    """Handed the facing pairs a glyph chain finds over the tables, the check passes the build's own inventory and fails, before it shapes anything, one with its pairs and texts emptied, one that lists the pairs in another order and one that lost its texts alone. The check shapes only the texts that are there, so without the pairs it passes the emptied one."""
    from engine.pipeline import run_build, run_build_gates

    spec = kernable_spec()
    tables = written.parent / "tables"
    built = run_build.serialized_tables(tables, STAMP)
    assert built is not None
    chain = run_build.crate_glyph_chain(spec, tables, list(built), STAMP)
    facing = run_build_gates.facing_side_names(chain.chain.resolution)
    font, target = tmp_path / "Senior-Regular.otf", tmp_path / kern_inventory.KERN_INVENTORY_JSON
    font.write_bytes((written / font.name).read_bytes())
    document = json.loads((written / target.name).read_text(encoding="utf-8"))
    assert len(facing) > 1

    def failure(changed: dict, pairs: list | None) -> str | None:
        target.write_text(json.dumps({**document, **changed}))
        return run_build_gates.kern_inventory_check_failure(tmp_path, STAMP, spec, pairs)

    emptied = {name: [] for name in ("pairs", "joined", "texts", "rune_pairs")}
    assert failure({}, facing) is None
    assert failure(emptied, None) is None
    for changed in (emptied, {"pairs": document["pairs"][::-1]}, {"texts": []}):
        assert "does not list the facing pairs the glyph chain finds" in (failure(changed, facing) or "")


@pytest.mark.usefixtures("one_inventory")
def test_a_check_that_cannot_be_made_fails_with_its_message(written, tmp_path, monkeypatch):
    """An inventory whose stamp stands but whose texts the check binary refuses, a font it cannot read, a missing font, and a binary that does not build or answers nonsense each give the gate a failure to record, not an exception."""
    from engine.pipeline import run_build_gates

    spec = kernable_spec()
    font, target = tmp_path / "Senior-Regular.otf", tmp_path / kern_inventory.KERN_INVENTORY_JSON
    whole = (written / target.name).read_bytes()
    font.write_bytes((written / font.name).read_bytes())

    def failure() -> str:
        return run_build_gates.kern_inventory_check_failure(tmp_path, STAMP, spec) or ""

    failed = "the kern inventory's position check failed: "
    broken = json.loads(whole)
    broken["texts"][0]["x"] = None
    target.write_text(json.dumps(broken))
    assert failure().startswith(f"{failed}the sweep binary exited 1 on check-inventory: ")
    target.write_bytes(whole)
    font.write_bytes(b"no font")
    assert failure().startswith(f"{failed}the sweep binary exited 1 on check-inventory: ")
    font.unlink()
    assert failure().startswith(f"no compiled font at {font}")
    font.write_bytes(b"unread")
    monkeypatch.setattr(sweep_binary, "run", lambda arguments: b"no\n")
    assert failure() == f"{failed}check-inventory answered b'no\\n', which is no position check"

    def unbuilt():
        raise sweep_binary.SweepBuildError("the sweep binary did not build (cargo exited 101)")

    monkeypatch.setattr(sweep_binary, "ensure_built", unbuilt)
    assert failure() == f"{failed}the sweep binary did not build (cargo exited 101)"


def test_the_check_s_copies_are_the_glyph_chain_s(mini):
    """The position check names each letter's ss10 copy as the build's minting does (`minting.mint_raw_glyphs`, which the glyph chain's minting is held to)."""

    assert check_inventory_exec.letter_copies(mini.spec) == minting.mint_raw_glyphs(mini.spec)[2]


def test_a_check_answer_outside_its_specification_is_refused(tmp_path, monkeypatch):
    """The position check's answer is one JSON object of its format, its text count and its problems, and it counts the texts the inventory holds; anything else raises `CheckRunError` naming what came back."""
    monkeypatch.setattr(sweep_binary, "ensure_built", lambda: None)
    answers = iter(
        [
            b'{"format":"ams-inventory-check/1","texts":2,"problems":["texts[0] x"]}\n',
            b'{"format":"ams-inventory-check/1","texts":2,"problems":[1]}\n',
            b'{"format":"other","texts":2,"problems":[]}\n',
            b"no\n",
            b'{"format":"ams-inventory-check/1","texts":1,"problems":[]}\n',
        ]
    )
    called: list[list[str]] = []

    def run(arguments):
        called.append(list(arguments))
        return next(answers)

    monkeypatch.setattr(sweep_binary, "run", run)
    font, inventory = tmp_path / "Senior.otf", tmp_path / "kern-inventory.json"
    assert check_inventory_exec.check_positions(
        font, inventory, {"qsTea": "qsTea.ss10"}, ["ss10"], texts=2
    ) == ["texts[0] x"]
    assert called[0][:3] == ["check-inventory", str(font), str(inventory)]
    assert called[0][3].startswith("--copies=") and called[0][4:] == ["--overlay=ss10"]
    for _ in range(3):
        with pytest.raises(check_inventory_exec.CheckRunError, match="^check-inventory answered "):
            check_inventory_exec.check_positions(font, inventory, {}, [], texts=2)
    with pytest.raises(
        check_inventory_exec.CheckRunError,
        match="^check-inventory checked 1 texts of an inventory that holds 2$",
    ):
        check_inventory_exec.check_positions(font, inventory, {}, [], texts=2)
    assert all(len(arguments) == 4 for arguments in called[1:])


def _echoed(spec, directory: Path, root: Path, names: Path, *, marks: bool) -> dict:
    """The inventory section of the kern request the binary builds over `spec` with no settled cell, the pages under `root` and the map `names`; without `marks`, from a kern payload with no kern glyph."""
    write_tables(
        directory, {"default": (DecisionTable(config="default"), JoinTable(config="default", rows=()))}, STAMP
    )
    request = glyph_chain_exec.request_document(
        spec, directory, ("default",), STAMP, namer_dots=glyph_chain_exec.namer_dot_glyphs(), allow=()
    )
    request["format"] = "ams-kern-inventory-request/1"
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
    return json.loads(build_exec.run(["kern-inventory", dump, str(path), "--kern-request"]))["inventory"]


@pytest.mark.usefixtures("one_inventory")
def test_the_live_pages_are_read_and_stamped_with_the_digest_the_review_server_computes(tmp_path):
    """Over the Manual pages and the glyph-name map as they stand, with the live spec, the crate reads every reference the pages hold, and stamps them, with the glyph-name map, with the digest `sources_digest` gives, which the review server compares. With the kern glyphs' marks, `&zwnj;` joins the letters around it, and without them it splits them, so more words hold a ZWNJ with the marks. Each kern glyph is typed with its character's code point, a lowered form with its base's."""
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


# Each language's table of named references, and how its source opens one of so many entries.
NAMED_REFERENCES = {
    "rust": ("engine/build-rs/src/kern_inventory/html4_entities.rs", "pub const NAMED: [(&str, u32); {}] ="),
    "blood": ("engine/build-blood/html4_entities.blood", "priv const HTML4_REFERENCES: [(str, u32); {}] ="),
}


@pytest.mark.parametrize("language", NAMED_REFERENCES)
def test_the_named_references_a_program_decodes_are_html_4_01_s(language):
    """The program's table of named references is Python's `html.entities.name2codepoint`, name for name and code point for code point, sorted by name as the program's lookup needs."""
    import html.entities
    import re

    path, opening = NAMED_REFERENCES[language]
    source = (REPO_ROOT / path).read_text(encoding="utf-8")
    entries = [(name, int(point, 16)) for name, point in re.findall(r'\("(\w+)", 0x([0-9A-F]+)\)', source)]
    assert dict(entries) == html.entities.name2codepoint
    assert [name for name, _ in entries] == sorted(html.entities.name2codepoint, key=str.encode)
    assert opening.format(len(entries)) in source
