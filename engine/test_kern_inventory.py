"""The kern inventory's boundary in Python (`engine/pipeline/kern_inventory.py`) and the gates' position check (`run_build_gates.kern_inventory_check_failure`, `engine/tools/check_inventory_exec.py`): the request `write_inventory` writes for the build binary's `ams-build kern-inventory`, the answer it decodes, what each exit and each refusal raises and the bound on the wait, the keep check it makes before it spawns anything, and the rename by which the binary puts the document in place (engine/test_run_build_tail.py holds the call the build makes and its place after read-back, and engine/test_run_build_green.py where the gates run the check and how a red one and a refusal end the run); the pages' digest it keeps for the keep check and the review server, held equal to the one the crate stamps; and the crate's table of HTML 4.01's named references, held to Python's. The witness search, the document, its shape and the Manual's words are the crates' to test (`engine/build-rs/tests/kern_inventory.rs` and the build crate's unit tests), and the position check's shaping is the sweep crate's (`engine/sweep-rs/tests/check_inventory.rs`).

`head_line`, `write_head` and `write_tables` write a build directory of tables from tables in memory, as a build leaves them for the kern stage to read; the crates' sweep fixture writers (`engine/build-rs/tests/fixtures/make_sweep_facts_fixtures.py`, `engine/sweep-rs/tests/fixtures/make_sweep_mini.py`) use them too.

The tests that run the binaries over the mini font's tables or the live spec take `one_inventory`, an exclusive lock under the run's shared temporary directory, which every xdist worker sees, so one of them runs at a time across the whole run.
"""

from __future__ import annotations

import copy
import dataclasses
import gzip
import hashlib
import json
import os
import subprocess
import time
import warnings
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any

import pytest

from engine.pipeline import build_exec, kern, kern_inventory, kernel_exec, kernel_io, output_sink, row_delta
from engine.pipeline import table as table_module
from engine.pipeline.table import DecisionTable, JoinTable
from engine.review import store_lock
from engine.test_kern import IT, NO_LOOP, TEA_FULL, TEA_HALF, cell, load, zwnj_tables
from engine.test_sweep_boundary import TABLE_CONFIGS, mini  # noqa: F401 (`mini` is a fixture)
from engine.tools import check_inventory_exec, sweep_binary

REPO_ROOT = Path(__file__).resolve().parent.parent
STAMP = "kern-inventory-boundary"

IT_OUT = cell("qsIt", "sole", None, "baseline")
NO_IN = cell("qsNo", "loop", "baseline", None)
NO_FLIPPED_IN = cell("qsNo", "flipped", "baseline", None)
NO = 0xE666
TEA = 0xE652
IT_LETTER = 0xE670
ZWNJ = 0x200C
ZWNJ_ANSWERS = {
    (TEA, ZWNJ): [TEA_FULL, "uni200C"],
    (ZWNJ, IT_LETTER): ["uni200C", IT],
    (TEA, ZWNJ, IT_LETTER): [TEA_FULL, "uni200C", IT],
}
FULL_ANSWERS = {
    (NO, TEA): [NO_LOOP, TEA_FULL],
    (IT_LETTER, NO): [IT_OUT, NO_IN],
    (IT_LETTER, NO, TEA): [IT_OUT, NO_FLIPPED_IN, TEA_HALF],
    **ZWNJ_ANSWERS,
}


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
    row_delta.commit(out_dir, row_delta.Head(output, 0, 0, stamps, base, (), row_delta.MERGE_KEY))


def write_tables(out_dir: Path, tables: Mapping[str, tuple[DecisionTable, JoinTable]], stamp: str) -> None:
    """Write each configuration's head (`head_line`, `write_head`) and join table under `out_dir`, as a build leaves them for the kern stage to read."""
    for config, (decision, joins) in tables.items():
        write_head(out_dir, config, head_line(config, decision, stamp), stamp)
        (out_dir / f"joins-{config}.tsv").write_text(table_module.join_tsv(config, joins.rows))


def canned(answers: Mapping[tuple[int, ...], list]) -> list:
    """A stand-in for the kernel: each text it knows settles to its slots under any configuration, and every other is refused."""
    return [(None, text, slots) for text, slots in answers.items()]


def world(directory: Path, stamp: str, *, kerns: dict[str, list[dict]] | None = None) -> Any:
    """engine/test_kern.py's alphabet loaded under `directory` and its `default` tables written under `directory / "tables"` stamped `stamp`: ·No before full ·Tea and flipped ·No before half ·Tea break, ·It joins ·No at the baseline, and full ·Tea before a ZWNJ meets ·It after one."""
    (directory / "sources").mkdir(parents=True, exist_ok=True)
    spec = load(directory / "sources", kerns)
    rows = {
        "default": [
            (NO_LOOP, TEA_FULL, "break"),
            (NO_IN, TEA_FULL, "break"),
            (NO_FLIPPED_IN, TEA_HALF, "break"),
            (IT_OUT, NO_IN, "baseline"),
            (IT_OUT, NO_FLIPPED_IN, "baseline"),
        ]
    }
    built = zwnj_tables(spec, rows, {"default": [TEA_FULL]}, {"default": [IT]})
    cells = {one for left, right, _junction in rows["default"] for one in (left, right)} | {IT}
    tables = {
        config: (dataclasses.replace(decision, _cells=frozenset(cells)), joins)
        for config, (decision, joins) in built.items()
    }
    write_tables(directory / "tables", tables, stamp)
    return spec


def namer_dots():
    from engine.pipeline import run_build

    return run_build.namer_dot_glyphs()


def spawned_verbs(monkeypatch) -> list[str]:
    """Record the subcommand of every build binary process `kern_inventory` spawns from here on (`build_exec.spawn`, which `run` goes through)."""
    spawned: list[str] = []
    spawn = build_exec.spawn

    def counting(arguments, *rest, **keywords):
        spawned.append(arguments[0])
        return spawn(arguments, *rest, **keywords)

    monkeypatch.setattr(build_exec, "spawn", counting)
    return spawned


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
    assert kern_inventory.inventory_stamp("t", {}, None) == {"tables": "t", "manual": missing}


def test_the_timing_line_carries_the_counts_and_the_process_s_peak():
    """The `[t] kern_inventory` tokens: the facing pairs, the texts, the texts settled and each step's facing pairs, then the `kern-inventory` process's resident peak when it could be read (`peak_rss.rss_token`), or `kept=true` alone for a kept file."""
    outcome = kern_inventory.InventoryOutcome(
        kept=False, texts=4, pairs=3, sources={"zwnj": 1, "letters": 2}, settled=9, resident=147_000_000
    )
    assert outcome.tokens() == "facing_pairs=3 texts=4 settled=9 letters=2 zwnj=1 rss_gb=0.15"
    unread = kern_inventory.InventoryOutcome(kept=False, texts=4, pairs=3, sources={"letters": 3}, settled=9)
    assert unread.tokens() == "facing_pairs=3 texts=4 settled=9 letters=3"
    assert kern_inventory.InventoryOutcome(kept=True, resident=1).tokens() == "kept=true"


def test_the_request_is_the_glyph_chain_s_with_the_inventory_section(tmp_path):
    spec = world(tmp_path, STAMP)
    target = tmp_path / "out" / kern_inventory.KERN_INVENTORY_JSON
    request = kern_inventory.request_document(
        spec, tmp_path / "tables", ("default",), STAMP, target, namer_dots=namer_dots(), repo_root=tmp_path
    )
    assert request["format"] == kern_inventory.REQUEST_FORMAT
    assert all(path is None for path in request["outputs"].values()) and request["answered"] == []
    assert "emit" not in request and "compile" not in request
    assert request["inventory"] == {
        "pages": [{"name": name, "path": str(tmp_path / name)} for name in kern_inventory.MANUAL_PAGES],
        "glyph_names": str(kern_inventory.GLYPH_NAMES),
        "target": str(target),
    }


def _line(**fields) -> bytes:
    return (
        json.dumps({"format": kern_inventory.ANSWER_FORMAT, **fields}, separators=(",", ":")) + "\n"
    ).encode()


def test_each_answer_decodes_to_its_outcome_or_its_refusal(tmp_path):
    """A kept target, a built document's counts and what the binary did with it (`changed`, `written` or `kept`, as `output_sink` counts a write; it writes nowhere else, so `staged` or any other word is no answer), and each refusal the binary answers, raised as the build raises it: the kern stage's invariant as `kern.KernInternalError`, its authoring errors as `kern.KernError` once the collection's configurations are the tables' and the overlay's (another list is the invariant's), and the inventory's own as `KernInventoryError`. Any other line is no answer."""
    spec = world(tmp_path, STAMP)
    configs = ("default",)
    assert kern_inventory.decode(_line(state="kept"), spec, configs).kept
    built = kern_inventory.decode(
        _line(state="built", texts=4, pairs=3, settled=9, sources={"letters": 2, "zwnj": 1}, file="written"),
        spec,
        configs,
    )
    assert (built.kept, built.texts, built.pairs, built.settled, built.file) == (False, 4, 3, 9, "written")
    assert built.outcome(5).tokens() == "facing_pairs=3 texts=4 settled=9 letters=2 zwnj=1 rss_gb=0.00"
    with pytest.raises(kern.KernInternalError, match="^broken$"):
        kern_inventory.decode(_line(internal="broken"), spec, configs)
    expected = list(dict.fromkeys([*configs, *kern.overlay_configs(spec)]))
    issue = [["E-KERN-UNMATCHED", "a record matches nothing"]]
    with pytest.raises(kern.KernError) as caught:
        kern_inventory.decode(_line(issues=issue, configs=expected), spec, configs)
    assert caught.value.issues == (("E-KERN-UNMATCHED", "a record matches nothing"),)
    with pytest.raises(kern.KernInternalError, match="the crate's break collection names"):
        kern_inventory.decode(_line(issues=issue, configs=["default"]), spec, configs)
    with pytest.raises(kern_inventory.KernInventoryError, match="^·Tea$"):
        kern_inventory.decode(_line(inventory_error="·Tea"), spec, configs)
    for stdout in (
        _line(state="kept").rstrip(b"\n"),
        _line(state="kept") + _line(state="kept"),
        b'{"format":"other","state":"kept"}\n',
        _line(state="built", texts=4, pairs=3, settled=9, sources={"letters": 2}, file="kept"),
        _line(state="built", texts=4, pairs=3, settled=9, sources={"letters": 3}, file="staged"),
        _line(state="built", texts=4, pairs=3, settled=9, sources={"letters": 3}, file="moved"),
        _line(state="built", texts=True, pairs=3, settled=9, sources={"letters": 3}, file="kept"),
        b"not JSON\n",
    ):
        with pytest.raises(kern_inventory.KernInventoryRunError, match="^kern-inventory answered "):
            kern_inventory.decode(stdout, spec, configs)


def test_a_file_already_stamped_for_these_tables_and_pages_is_kept_and_nothing_is_spawned(
    tmp_path, monkeypatch
):
    """The build binary writes the document under the stamp `inventory_stamp` gives for the same tables, Manual pages and glyph-name map, so the keep check, made here before anything is spawned, keeps it while they hold, which also holds the crate's digest of the pages and the map to `sources_digest`: a kept file settles nothing, spawns nothing and keeps its modification time. A page edit, an edit to the glyph-name map or another tables' stamp rebuilds it, which the binary renames over the old file, a new inode, leaving no staging file."""
    out = tmp_path / "out"
    out.mkdir()
    spawned = spawned_verbs(monkeypatch)

    glyph_names = tmp_path / "glyph-names.yaml"
    glyph_names.write_text("period: 0x2E\n")

    def write(stamp: str):
        spec = world(tmp_path / stamp, stamp)
        return kern_inventory.write_inventory(
            spec,
            tmp_path / stamp / "tables",
            ("default",),
            stamp,
            out,
            namer_dots=namer_dots(),
            repo_root=tmp_path,
            glyph_names=glyph_names,
            answers=canned(FULL_ANSWERS),
        )

    def stamp(tables: str) -> dict:
        return kern_inventory.inventory_stamp(
            tables,
            kern_inventory.read_manual_pages(tmp_path),
            kern_inventory.read_glyph_name_map(glyph_names),
        )

    built = write("tables-1")
    assert not built.kept and spawned == ["kern-inventory"]
    path = out / kern_inventory.KERN_INVENTORY_JSON
    document = json.loads(path.read_text(encoding="utf-8"))
    assert document["stamp"] == stamp("tables-1")
    assert "letters=" in built.tokens()
    assert built.resident is None or built.resident > 0
    before = path.stat()
    spawned.clear()
    assert write("tables-1").kept and spawned == []
    assert path.stat().st_mtime_ns == before.st_mtime_ns
    (tmp_path / "site").mkdir()
    (tmp_path / "site" / "the-manual.html").write_text("<p>\ue666\ue652</p>\n", encoding="utf-8")
    rebuilt = write("tables-1")
    assert not rebuilt.kept and spawned == ["kern-inventory"]
    assert path.stat().st_ino != before.st_ino
    assert kern_inventory.stamp_of(path) == stamp("tables-1")
    spawned.clear()
    glyph_names.write_text("period: 0x2E\nquotedblleft: 0x201C\n")
    assert not write("tables-1").kept and spawned == ["kern-inventory"]
    assert kern_inventory.stamp_of(path) == stamp("tables-1")
    assert write("tables-1").kept
    assert not write("tables-2").kept
    assert write("tables-2").tokens() == "kept=true"
    assert not list(out.glob("*.partial"))


def test_a_stamp_is_read_only_from_an_inventory_of_the_format(tmp_path):
    """The keep check reads a stamp only from a document of the inventory's format, so a file of another format that carries the same stamp is rebuilt, not kept."""
    path = tmp_path / kern_inventory.KERN_INVENTORY_JSON
    stamp = {"tables": "t", "manual": "m"}
    path.write_text(json.dumps({"format": kern_inventory.INVENTORY_FORMAT, "stamp": stamp}))
    assert kern_inventory.stamp_of(path) == stamp
    path.write_text(json.dumps({"format": "ams-kern-inventory/0", "stamp": stamp}))
    assert kern_inventory.stamp_of(path) is None
    path.write_text(json.dumps([stamp]))
    assert kern_inventory.stamp_of(path) is None
    assert kern_inventory.stamp_of(tmp_path / "missing.json") is None


@pytest.mark.parametrize(
    ("script", "raised", "said"),
    [
        (
            "echo 'ams-build: site/index.html:486: &T is no whole character reference' >&2; exit 1",
            "KernInventoryRefusal",
            "^site/index.html:486: &T is no whole character reference$",
        ),
        ("kill -9 $$", "KernInventoryRunError", "^the build binary exited -9 on kern-inventory"),
        ("exit 3", "KernInventoryRunError", "^the build binary exited 3 on kern-inventory"),
        (
            "echo noise >&2; echo '{}'",
            "KernInventoryRunError",
            "^the build binary wrote to stderr on a clean kern-inventory exit: noise$",
        ),
    ],
)
def test_the_binary_s_exit_decides_what_is_raised(tmp_path, monkeypatch, script, raised, said):
    """The binary's exit 1 is its refusal of its input, `KernInventoryRefusal` with its one line less the `ams-build: ` prefix, which a build records red without a traceback; a signal, any other exit and stderr on a clean exit are a binary that cannot answer, `KernInventoryRunError`, which propagates. A stand-in shell script plays the binary."""
    spec = world(tmp_path, STAMP)
    monkeypatch.setattr(build_exec, "ensure_built", lambda: None)
    monkeypatch.setattr(
        build_exec,
        "spawn",
        lambda arguments, *, stdin: subprocess.Popen(
            ["/bin/sh", "-c", script], stdin=stdin, stdout=subprocess.PIPE, stderr=subprocess.PIPE
        ),
    )
    with pytest.raises(getattr(kern_inventory, raised), match=said):
        kern_inventory.run(spec, {"format": kern_inventory.REQUEST_FORMAT})
    assert not issubclass(kern_inventory.KernInventoryRefusal, build_exec.RunError)
    assert issubclass(kern_inventory.KernInventoryRunError, build_exec.RunError)


@pytest.mark.parametrize(
    "script",
    [
        "exec sleep 60",
        "exec sleep 60 >&- 2>&-",
        """printf '%s\\n' '{"format":"ams-kern-inventory-answer/1","state":"kept"}'; exec sleep 60 >&- 2>&-""",
    ],
    ids=["holds-its-pipes", "closes-its-pipes", "answers-then-lingers"],
)
def test_a_binary_that_does_not_answer_and_exit_in_time_is_killed_and_reaped(tmp_path, monkeypatch, script):
    """A binary that has not answered and exited within the run's limit (`TIMEOUT` in a build) is killed and reaped, and the run raises `KernInventoryRunError` naming the limit, whether it holds its pipes open, closes them and keeps running, or answers and lingers, so a stopped or stalled process cannot hang the build. A stand-in shell script plays the binary, and the test's own deadline bounds it."""
    spec = world(tmp_path, STAMP)
    monkeypatch.setattr(build_exec, "ensure_built", lambda: None)
    spawned: list[subprocess.Popen] = []

    def spawn(arguments, *, stdin):
        process = subprocess.Popen(
            ["/bin/sh", "-c", script], stdin=stdin, stdout=subprocess.PIPE, stderr=subprocess.PIPE
        )
        spawned.append(process)
        return process

    monkeypatch.setattr(build_exec, "spawn", spawn)
    started = time.monotonic()
    try:
        with pytest.raises(
            kern_inventory.KernInventoryRunError, match="^the build binary gave no answer within 0.5 seconds"
        ):
            kern_inventory.run(spec, {"format": kern_inventory.REQUEST_FORMAT}, timeout=0.5)
        took = time.monotonic() - started
    finally:
        for process in spawned:
            if process.poll() is None:
                process.kill()
                process.wait()
    assert took < 5, took
    [process] = spawned
    assert process.returncode is not None and process.returncode < 0
    with pytest.raises(ProcessLookupError):
        os.kill(process.pid, 0)
    assert kern_inventory.TIMEOUT == 300


def _run_refusal(spec, tables: Path, root: Path, names: Path, out: Path, answers) -> Exception:
    with pytest.raises(Exception) as caught:
        kern_inventory.write_inventory(
            spec,
            tables,
            ("default",),
            STAMP,
            out,
            namer_dots=namer_dots(),
            repo_root=root,
            glyph_names=names,
            answers=answers,
        )
    return caught.value


def test_each_refusal_reaches_the_caller_and_nothing_is_written(tmp_path):
    """A witness the ladder refuses raises `KernInventoryError` in the kernel's words, two incomparable kern records `kern.KernError`, and a Manual page reference the crate does not read, or a request it refuses, `KernInventoryRefusal` with the binary's one line: the page's name, the line and what to write instead, or the request's path and what is wrong with it. None writes the inventory."""
    from engine import test_kern_glyphs

    out = tmp_path / "out"
    out.mkdir()
    spec = world(tmp_path / "refused", STAMP)
    refused = _run_refusal(
        spec,
        tmp_path / "refused" / "tables",
        tmp_path,
        kern_inventory.GLYPH_NAMES,
        out,
        canned({(NO, TEA): [NO_LOOP, TEA_HALF]}),
    )
    assert type(refused) is kern_inventory.KernInventoryError
    assert (
        str(refused)
        == "E666:E652 breaks between qsNo.loop and qsTea.half under default, which no facing pair holds"
    )
    spec = world(
        tmp_path / "issues",
        STAMP,
        kerns={
            "qsIt": [
                {"right": {"family": ["qsTea", "qsNo"]}, "by": -1},
                {"right": {"family": ["qsTea", "qsIt"]}, "by": -2},
            ]
        },
    )
    issues = _run_refusal(
        spec, tmp_path / "issues" / "tables", tmp_path, kern_inventory.GLYPH_NAMES, out, canned(FULL_ANSWERS)
    )
    assert type(issues) is kern.KernError and "E-KERN-INCOMPARABLE" in str(issues)
    marked = test_kern_glyphs.load(tmp_path / "marked")
    names = tmp_path / "names.yaml"
    names.write_text("period: 0x2E\nperiodcentered: 0xB7\nquotedblleft: 0x201C\nqsAngleParenLeft: 0xE66E\n")
    root = tmp_path / "root"
    (root / "site").mkdir(parents=True)
    (root / "site" / "index.html").write_text("<p>\n\ue670&quot\ue652</p>\n", encoding="utf-8")
    write_tables(
        tmp_path / "empty",
        {"default": (DecisionTable(config="default"), JoinTable(config="default", rows=()))},
        STAMP,
    )
    page = _run_refusal(marked, tmp_path / "empty", root, names, out, [])
    assert type(page) is kern_inventory.KernInventoryRefusal
    assert str(page) == (
        "site/index.html:2: &quot is no whole character reference: end a named reference with ;, or write &amp; for a literal ampersand"
    )
    with pytest.raises(kern_inventory.KernInventoryRefusal) as caught:
        kern_inventory.run(spec, {"format": kern_inventory.REQUEST_FORMAT})
    assert str(caught.value).startswith("/") and "the request holds no `inventory` section" in str(
        caught.value
    )
    assert "\n" not in str(caught.value)
    assert not (out / kern_inventory.KERN_INVENTORY_JSON).exists()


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
def test_the_build_s_inventory_settles_through_the_kernel_and_passes_the_gates_position_check(
    mini, tmp_path, monkeypatch
):
    """Through the kernel, as a build runs it over the mini font's tables and a page of its words: one `kern-inventory` process builds the document and puts it in place, counted as `output_sink` counts a write. It settles more texts than it keeps, counts every facing pair by the step that witnessed it, and keeps the Manual's words that settle, in code point order, a ligature formed and a join made among them; with no kern glyph in the spec, `&zwnj;` is no character of a word and splits the letters around it. It is kept while its stamp holds and rebuilt when a page moves the stamp. The gates' position check (`run_build_gates.kern_inventory_check_failure`) finds HarfBuzz setting every text as the inventory says over the font beside it, and names a document with a glyph or a position moved, text by text, with the count, the font and the first three. An inventory that is missing, of another format or stamped for other tables is due, so the check fails it without shaping anything."""
    from engine.pipeline import conform, run_build, run_build_gates

    root = tmp_path / "root"
    (root / "site").mkdir(parents=True)
    (root / kern_inventory.MANUAL_PAGES[0]).write_text(
        "<p>\ue650\ue652 \ue670&zwnj;\ue650 \ue665\ue670 &#xE652;\ue679</p>\n", encoding="utf-8"
    )
    tables = {
        config: kernel_exec.build_tables(mini.spec, conform.features_for_config(config))
        for config in TABLE_CONFIGS
    }
    write_tables(tmp_path / "build", tables, STAMP)
    out = tmp_path / "out"
    out.mkdir()
    (out / "Senior-Regular.otf").write_bytes(Path(mini.font).read_bytes())
    counts = tmp_path / "counts.tsv"
    counts.write_text("")
    monkeypatch.setenv(output_sink.OUTPUT_COUNTS_ENV, str(counts))
    spawned = spawned_verbs(monkeypatch)

    def write() -> kern_inventory.InventoryOutcome:
        return kern_inventory.write_inventory(
            mini.spec,
            tmp_path / "build",
            TABLE_CONFIGS,
            STAMP,
            out,
            namer_dots=run_build.namer_dot_glyphs(),
            repo_root=root,
        )

    def failure() -> str | None:
        return run_build_gates.kern_inventory_check_failure(out, STAMP, mini.spec)

    outcome = write()
    assert spawned == ["kern-inventory"]
    target = out / kern_inventory.KERN_INVENTORY_JSON
    data = target.read_bytes()
    document = json.loads(data)
    assert (outcome.texts, outcome.pairs) == (len(document["texts"]), len(document["pairs"]))
    assert outcome.settled > outcome.texts and sum(outcome.sources.values()) == outcome.pairs
    assert outcome.resident is None or outcome.resident > 0
    assert [text["notation"] for text in document["texts"] if text["manual"]] == [
        "·Pea",
        "·Pea | ·Tea",
        "·Tea+Oy",
        "·May ~x~ ·It",
        "·It",
    ]
    assert counts.read_text() == f"changed\t{len(data)}\n"
    assert failure() is None
    before = os.stat(target)
    spawned.clear()
    assert write().kept and spawned == []
    assert (os.stat(target).st_mtime_ns, os.stat(target).st_ino) == (before.st_mtime_ns, before.st_ino)
    with (root / kern_inventory.MANUAL_PAGES[0]).open("a", encoding="utf-8") as handle:
        handle.write("<p>\ue652\ue650</p>\n")
    rebuilt = write()
    assert not rebuilt.kept and os.stat(target).st_ino != before.st_ino
    assert not list(out.glob("*.partial"))
    assert kern_inventory.stamp_of(target) == kern_inventory.inventory_stamp(
        STAMP, kern_inventory.read_manual_pages(root), kern_inventory.read_glyph_name_map()
    )
    assert counts.read_text().splitlines()[-1].startswith("changed\t")
    for glyph in (True, False):
        target.write_text(
            json.dumps(moved(document, glyph=glyph), ensure_ascii=False, separators=(",", ":")) + "\n"
        )
        problems = check_inventory_exec.check_positions(
            out / "Senior-Regular.otf",
            target,
            check_inventory_exec.letter_copies(mini.spec),
            kern.overlay_configs(mini.spec),
            texts=len(document["texts"]),
        )
        assert len(problems) == 1 and problems[0].startswith("texts[")
        assert (
            failure()
            == f"1 kern inventory text(s) disagree with HarfBuzz on {out / 'Senior-Regular.otf'} with kern off: {problems[0]}"
        )
    target.write_text(json.dumps({**document, "stamp": {**document["stamp"], "tables": "other"}}))
    assert "is stamped for other tables than the ones on disk" in (failure() or "")
    target.write_text(json.dumps({**document, "format": "ams-kern-inventory/0"}))
    assert (failure() or "").startswith(f"no kern inventory at {target}")
    target.unlink()
    assert (failure() or "").startswith(f"no kern inventory at {target}")


def test_the_check_s_copies_are_the_glyph_chain_s(mini):
    """The position check names each letter's ss10 copy as the build's minting does (`run_build.mint_raw_glyphs`, which the glyph chain's minting is held to)."""
    from engine.pipeline import run_build

    assert check_inventory_exec.letter_copies(mini.spec) == run_build.mint_raw_glyphs(mini.spec)[2]


def test_a_check_answer_outside_its_specification_is_refused(tmp_path, monkeypatch):
    """The position check's answer is one JSON object of its format, its text count and its problems, and it counts the texts the inventory holds; anything else raises `KernInventoryRunError` naming what came back."""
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
        with pytest.raises(kern_inventory.KernInventoryRunError, match="^check-inventory answered "):
            check_inventory_exec.check_positions(font, inventory, {}, [], texts=2)
    with pytest.raises(
        kern_inventory.KernInventoryRunError,
        match="^check-inventory checked 1 texts of an inventory that holds 2$",
    ):
        check_inventory_exec.check_positions(font, inventory, {}, [], texts=2)
    assert all(len(arguments) == 4 for arguments in called[1:])


def _echoed(spec, directory: Path, root: Path, names: Path, *, marks: bool) -> dict:
    """The inventory section of the kern request the binary builds over `spec` with no settled cell, the pages under `root` and the map `names`; without `marks`, from a kern payload with no kern glyph."""
    write_tables(
        directory, {"default": (DecisionTable(config="default"), JoinTable(config="default", rows=()))}, STAMP
    )
    request = kern_inventory.request_document(
        spec,
        directory,
        ("default",),
        STAMP,
        directory / kern_inventory.KERN_INVENTORY_JSON,
        namer_dots=namer_dots(),
        repo_root=root,
        glyph_names=names,
    )
    if not marks:
        request["kern"] = {**kernel_io.kern_payload(spec), "kern_glyphs": {}, "kern_groups": {}}
    return json.loads(kern_inventory.run(spec, request, echo=True).stdout)["inventory"]


@pytest.mark.usefixtures("one_inventory")
def test_the_live_pages_are_read_and_stamped_with_the_digest_the_keep_check_computes(tmp_path):
    """Over the Manual pages and the glyph-name map as they stand, with the live spec, the crate reads every reference the pages hold, and stamps them, with the glyph-name map, with the digest `sources_digest` gives, which the keep check and the review server compute. With the kern glyphs' marks, `&zwnj;` joins the letters around it, and without them it splits them, so more words hold a ZWNJ with the marks. Each kern glyph is typed with its character's code point, a lowered form with its base's."""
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
