"""Hold the kern inventory in the build binary (`ams-build kern-inventory`, through `engine/tools/kern_inventory_exec.py`) and its position check in the sweep binary (`ams-sweep check-inventory`) to the Python they stand beside, `engine/pipeline/kern_inventory.py` with the kernel's `kern-inventory` (`build_inventory`, `check_document`, `check_positions`): over the same tables, Manual pages, glyph-name map and settlement, the two give the same `kern-inventory.json` byte for byte, the same refusal, and the same position problems, and the kern request the binary builds in memory (`--kern-request`) is the one `kern._crate_inputs` and `kernel_io.inventory_section` hand the kernel, cell for cell, so every index the document holds counts through the same cells.

The functions here take a build directory of tables (`write_tables` writes one from tables in memory, heads holding only the reachable cells and the beside lists, as the kern stage reads them) and give each side's result: `python_inventory` reads the tables back as `kern_inventory.main` does and builds the document as `write_inventory` does, and `rust_inventory` runs the binary over the same directory. `python_request` and `rust_request` give the two kern requests as parsed JSON, and `request_differences` names where they differ, with each table's join path, a pipe on one side and a file on the other, set aside.

`uv run python -m engine.tools.kern_inventory_parity --build <dir> --out <dir>` runs every comparison over a build directory, a copy of `engine/out/build` (it reads the tables and the font there and writes only under `--out`), with the rune files, the Manual pages and the glyph-name map of this checkout: the kern requests; the Manual's words over both readings (`kern_inventory.manual_words` with the kern glyphs' marks and without); the kern glyphs' code points; the pages' digest; the document, each side timed with its process's resident peak; the keep check against a matching stamp and a stale one; and the position check over the document and over copies with a glyph and a position moved. It prints one line a comparison and exits 1 when any differs.
"""

from __future__ import annotations

import argparse
import contextlib
import copy
import gzip
import json
import os
import shutil
import sys
import time
import warnings
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from engine.pipeline import (
    conform,
    font_intent,
    kern,
    kern_inventory,
    kernel_exec,
    kernel_io,
    row_delta,
)
from engine.pipeline import table as table_module
from engine.pipeline.model import CellId, GlyphRecord, ResolvedSpec
from engine.pipeline.table import DecisionTable, JoinTable
from engine.tools import kern_inventory_exec as exec_
from engine.tools.peak_rss import rss_token

REPO_ROOT = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class Inputs:
    """What both sides read besides the spec: the build directory of tables and its configurations and stamp, the repository root the Manual pages are read under, the glyph-name map, and the canned answers to settle from (None to settle through the kernel), a text they do not list answered as `unlisted` says."""

    tables: Path
    configs: tuple[str, ...]
    stamp: str
    root: Path = REPO_ROOT
    glyph_names: Path = exec_.GLYPH_NAMES
    answers: tuple[kernel_io.SettleAnswer, ...] | None = None
    unlisted: str = "refused"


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


def read_tables(out_dir: Path, configs: Sequence[str]) -> dict[str, tuple[DecisionTable, JoinTable]]:
    """Each configuration's tables as `kern_inventory.main` reads them: its head's cells and beside lists, and its join table."""
    return {
        config: (
            table_module.read_windows_head(out_dir, config, cells_only=True)[1],
            table_module.read_join_tsv(out_dir / f"joins-{config}.tsv"),
        )
        for config in configs
    }


def glyph_codepoints(spec: ResolvedSpec, names: Path) -> dict[str, int]:
    """`kern_inventory.glyph_codepoints` over the glyph-name map at `names` in place of the checkout's: each kern glyph's code point (`font_intent.code_point`), or `KernInventoryError` for one no code point reaches."""
    if not spec.kern_glyphs:
        return {}
    mapped = font_intent.read_glyph_names(Path(names))
    found: dict[str, int] = {}
    for name in spec.kern_glyphs:
        codepoint = font_intent.code_point(name, mapped)
        if codepoint is None:
            codepoint = font_intent.code_point(name.split(".")[0], mapped)
        if codepoint is None:
            raise kern_inventory.KernInventoryError(
                f"the kern glyph {name} has no code point, so no text can be typed with it"
            )
        found[name] = codepoint
    return found


def letters(spec: ResolvedSpec) -> list[int]:
    """The alphabet's code points, as `write_inventory` hands them to `manual_words`."""
    return [rune.codepoint for rune in spec.runes.values() if rune.codepoint is not None]


@dataclass(frozen=True)
class PythonSide:
    """What the Python gives over the inputs: the tables it read, the minted cells, the copies, the stamp, the Manual's words and the marks."""

    tables: dict[str, tuple[DecisionTable, JoinTable]]
    cells: dict[CellId, GlyphRecord]
    copies: dict[str, str]
    stamp: dict[str, str]
    words: list[tuple[int, ...]]
    marks: dict[str, int]


def python_side(spec: ResolvedSpec, inputs: Inputs) -> PythonSide:
    """Read the inputs as `kern_inventory.main` and `write_inventory` read them, raising `KernInventoryError` for a kern glyph with no code point."""
    tables = read_tables(inputs.tables, inputs.configs)
    pages = kern_inventory.read_manual_pages(inputs.root)
    marks = glyph_codepoints(spec, inputs.glyph_names)
    return PythonSide(
        tables=tables,
        cells=kern_inventory.mint_cells(
            spec, {config: decision for config, (decision, _joins) in tables.items()}
        ),
        copies=kern_inventory.letter_copies(spec),
        stamp=kern_inventory.inventory_stamp(inputs.stamp, pages),
        words=kern_inventory.manual_words(pages, letters(spec), marks.values()),
        marks=marks,
    )


def python_inventory(spec: ResolvedSpec, inputs: Inputs) -> tuple[bytes, kern_inventory.InventoryOutcome]:
    """The document and the outcome the Python gives over `inputs`, raising as `write_inventory` raises before it writes: the guard swept first when the kernel settles, and the document held to its shape (`check_document`)."""
    side = python_side(spec, inputs)
    if inputs.answers is None:
        kernel_exec.guard_sweep(spec)
    data, outcome = kern_inventory.build_inventory(
        spec,
        side.tables,
        side.cells,
        side.copies,
        side.stamp,
        side.words,
        side.marks,
        answers=inputs.answers,
        unlisted=inputs.unlisted,
    )
    errors = kern_inventory.check_document(json.loads(data))
    if errors:
        raise kern_inventory.KernInventoryError(
            "the kern inventory breaks its own shape: " + "; ".join(errors[:5])
        )
    return data, outcome


def _request(spec: ResolvedSpec, inputs: Inputs, target: Path, staging: Path | None = None) -> dict[str, Any]:
    from engine.pipeline import run_build

    return exec_.request_document(
        spec,
        inputs.tables,
        inputs.configs,
        inputs.stamp,
        target,
        namer_dots=run_build.namer_dot_glyphs(),
        staging=staging,
        repo_root=inputs.root,
        glyph_names=inputs.glyph_names,
    )


def rust_inventory(
    spec: ResolvedSpec, inputs: Inputs, target: Path, *, staging: Path | None = None, timings: bool = False
) -> tuple[exec_.Answer, exec_.Ran]:
    """The binary's answer over `inputs` for the inventory at `target` (written at `staging` when given), raising each refusal as the Python raises it (`kern_inventory_exec.decode`)."""
    ran = exec_.run(
        spec,
        _request(spec, inputs, target, staging),
        answers=inputs.answers,
        unlisted=inputs.unlisted,
        timings=timings,
    )
    return exec_.decode(ran.stdout, spec, inputs.configs), ran


def python_request(spec: ResolvedSpec, inputs: Inputs) -> dict[str, Any]:
    """The kern request `build_inventory` hands the kernel over `inputs` (`kern._crate_inputs`, `kernel_io.inventory_section`), parsed, each table's join path the pipe's placeholder `/dev/fd/-`."""
    side = python_side(spec, inputs)
    _sources, _realized, (cells, realized, tables, ss10) = kern._crate_inputs(
        spec, side.tables, side.cells, side.copies
    )
    text = kernel_io.kern_request_json(
        spec,
        cells,
        realized,
        [(config, "/dev/fd/-", kernel_exec._beside(decision)) for config, _rows, decision in tables],
        ss10,
        kernel_io.inventory_section(side.words, side.marks, side.stamp),
    )
    return json.loads(text)


def rust_request(
    spec: ResolvedSpec, inputs: Inputs, *, payload: Mapping[str, Any] | None = None
) -> dict[str, Any]:
    """The kern request the binary builds in memory over `inputs` (`--kern-request`), parsed, with the request's `kern` replaced by `payload` when given."""
    request = _request(spec, inputs, inputs.tables / kern_inventory.KERN_INVENTORY_JSON)
    if payload is not None:
        request["kern"] = dict(payload)
    ran = exec_.run(spec, request, echo=True)
    return json.loads(ran.stdout)


def request_differences(python: Mapping[str, Any], rust: Mapping[str, Any]) -> list[str]:
    """Where two kern requests differ, each table's join path set aside: the keys, each list's length, and then the first entry of each list, and each other value, that differs."""
    left, right = copy.deepcopy(dict(python)), copy.deepcopy(dict(rust))
    for request in (left, right):
        for entry in request.get("tables") or ():
            entry["joins"] = "-"
    found: list[str] = []
    if list(left) != list(right):
        return [f"the keys differ: {list(left)} against {list(right)}"]
    for key in left:
        one, other = left[key], right[key]
        if one == other:
            continue
        if isinstance(one, list) and isinstance(other, list):
            if len(one) != len(other):
                found.append(f"{key} holds {len(one)} entries against {len(other)}")
            at = next((at for at, (a, b) in enumerate(zip(one, other)) if a != b), None)
            if at is not None:
                found.append(
                    f"{key}[{at}] differs: {json.dumps(one[at])[:300]} against {json.dumps(other[at])[:300]}"
                )
        elif isinstance(one, dict) and isinstance(other, dict):
            for inner in sorted(set(one) | set(other)):
                if one.get(inner) != other.get(inner):
                    found.append(
                        f"{key}.{inner} differs: {json.dumps(one.get(inner))[:300]} against {json.dumps(other.get(inner))[:300]}"
                    )
        else:
            found.append(f"{key} differs: {json.dumps(one)[:300]} against {json.dumps(other)[:300]}")
    return found


def python_positions(
    document: Mapping, font: Path, copies: Mapping[str, str], overlay: Iterable[str]
) -> list[str]:
    """`kern_inventory.check_positions` over `font` with `kern` off, as `write_inventory` runs it."""
    from engine.pipeline.shapers import Shaper

    shaper = Shaper(Path(font))
    return kern_inventory.check_positions(
        document, lambda text, features: shaper.shape(text, features, kern=False), copies, overlay
    )


def moved(document: Mapping, *, glyph: bool) -> dict:
    """A copy of `document` with its first text of more than one glyph changed: its second glyph swapped for another glyph of the document, or its second glyph's position moved a pixel right."""
    changed = copy.deepcopy(dict(document))
    text = next(text for text in changed["texts"] if len(text["glyphs"]) > 1)
    if glyph:
        text["glyphs"][1] = next(
            index for index in range(len(changed["glyphs"])) if index != text["glyphs"][1]
        )
    else:
        text["x"][1] += 1
    return changed


@contextlib.contextmanager
def _timed(label: str, say: Callable[[str], None]) -> Iterator[None]:
    started = time.perf_counter()
    yield
    say(f"{label} {time.perf_counter() - started:.1f}s")


def _line(name: str, same: bool, detail: str = "") -> str:
    return f"{'same' if same else 'DIFFERS'} {name}{': ' + detail if detail else ''}"


def live(build: Path, out: Path, say: Callable[[str], None] = print) -> list[str]:
    """Every comparison over the build directory `build`, as the module docstring says, writing under `out`; one line each, each handed to `say` as it is made."""
    from engine.pipeline import spec_load

    lines: list[str] = []

    def report(line: str) -> None:
        lines.append(line)
        say(line)

    with warnings.catch_warnings():
        warnings.simplefilter("ignore", spec_load.SpecWarning)
        spec = spec_load.load_default_spec()
    configs = tuple(conform.SETTLEMENT_CONFIGS)
    stamp = table_module.read_windows_head(build, configs[0], cells_only=True)[0]
    inputs = Inputs(tables=build, configs=configs, stamp=stamp)
    out.mkdir(parents=True, exist_ok=True)

    python = python_request(spec, inputs)
    rust = rust_request(spec, inputs)
    differences = request_differences(python, rust)
    report(
        _line(
            "kern request",
            not differences,
            f"{len(python['cells'])} cells, {len(python['realized'])} realized, {len(python['ss10'])} copies, {len(python['tables'])} tables"
            + ("; " + "; ".join(differences[:5]) if differences else ""),
        )
    )
    marks = python["inventory"]["marks"]
    report(
        _line(
            "glyph code points",
            marks == rust["inventory"]["marks"] and marks == kern_inventory.glyph_codepoints(spec),
            f"{len(marks)} kern glyphs",
        )
    )
    words = python["inventory"]["words"]
    report(_line("manual words with marks", words == rust["inventory"]["words"], f"{len(words)} words"))
    bare_payload = {**kernel_io.kern_payload(spec), "kern_glyphs": {}, "kern_groups": {}}
    pages = kern_inventory.read_manual_pages(REPO_ROOT)
    bare_python = [list(word) for word in kern_inventory.manual_words(pages, letters(spec))]
    bare_rust = rust_request(spec, inputs, payload=bare_payload)["inventory"]["words"]
    report(_line("manual words without marks", bare_python == bare_rust, f"{len(bare_python)} words"))
    zwnj = 0x200C
    report(
        f"words holding a ZWNJ: {sum(zwnj in word for word in words)} with marks, {sum(zwnj in word for word in bare_python)} without"
    )
    digest = kern_inventory.manual_digest(pages)
    report(
        _line(
            "manual digest",
            python["inventory"]["stamp"]["manual"] == digest == rust["inventory"]["stamp"]["manual"],
        )
    )

    with _timed("python guard sweep and build_inventory", report):
        data, outcome = python_inventory(spec, inputs)
    (out / "python-kern-inventory.json").write_bytes(data)
    target = out / kern_inventory.KERN_INVENTORY_JSON
    with _timed("rust kern-inventory", report):
        answer, ran = rust_inventory(spec, inputs, target, timings=True)
    report(
        _line(
            "kern-inventory.json",
            target.read_bytes() == data,
            f"{len(data)} bytes; python {outcome.tokens()}; rust texts={answer.texts} pairs={answer.pairs} settled={answer.settled} file={answer.file}"
            + (f" {rss_token(ran.peaks.resident)}" if ran.peaks.resident is not None else ""),
        )
    )
    for line in ran.stderr.splitlines():
        report(f"rust {line}")
    same_counts = (answer.texts, answer.pairs, answer.settled, dict(answer.sources)) == (
        outcome.texts,
        outcome.pairs,
        outcome.settled,
        dict(outcome.sources),
    )
    report(_line("summary counts", same_counts))

    before = os.stat(target)
    held = kern_inventory.stamp_of(target) == kern_inventory.inventory_stamp(stamp, pages)
    with _timed("rust kern-inventory, kept", report):
        kept, _ran = rust_inventory(spec, inputs, target)
    after = os.stat(target)
    report(
        _line(
            "keep check, matching stamp",
            held
            and kept.kept
            and target.read_bytes() == data
            and (before.st_mtime_ns, before.st_ino) == (after.st_mtime_ns, after.st_ino),
        )
    )
    stale = Inputs(tables=build, configs=configs, stamp=stamp, root=out / "stale-root")
    (stale.root / "site").mkdir(parents=True, exist_ok=True)
    for name in kern_inventory.MANUAL_PAGES:
        shutil.copyfile(REPO_ROOT / name, stale.root / name)
    with (stale.root / kern_inventory.MANUAL_PAGES[1]).open("a") as handle:
        handle.write("\n")
    stale_stamp = kern_inventory.inventory_stamp(stamp, kern_inventory.read_manual_pages(stale.root))
    python_keeps = kern_inventory.stamp_of(target) == stale_stamp
    with _timed("rust kern-inventory, stale", report):
        rebuilt, _ran = rust_inventory(spec, stale, target)
    report(
        _line(
            "keep check, stale stamp",
            not python_keeps
            and not rebuilt.kept
            and rebuilt.file == "changed"
            and kern_inventory.stamp_of(target) == stale_stamp
            and os.stat(target).st_ino != after.st_ino,
        )
    )

    font = build / "Senior-Regular.otf"
    document = json.loads(data)
    copies = kern_inventory.letter_copies(spec)
    overlay = kern.overlay_configs(spec)
    for name, checked in (
        ("as built", document),
        ("a glyph moved", moved(document, glyph=True)),
        ("a position moved", moved(document, glyph=False)),
    ):
        path = out / f"check-{name.replace(' ', '-')}.json"
        path.write_text(json.dumps(checked, ensure_ascii=False, separators=(",", ":")) + "\n")
        with _timed(f"python check_positions, {name}", report):
            expected = python_positions(checked, font, copies, overlay)
        with _timed(f"rust check-inventory, {name}", report):
            found = exec_.check_positions(font, path, copies, overlay)
        report(_line(f"position check, {name}", found == expected, f"{len(found)} problems"))
        for problem in found[:1]:
            report(f"  {problem[:300]}")
    return lines


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m engine.tools.kern_inventory_parity", description=__doc__)
    parser.add_argument("--build", type=Path, required=True, help="a copy of a build directory, read only")
    parser.add_argument(
        "--out", type=Path, required=True, help="where to write the two documents and the checks"
    )
    args = parser.parse_args(argv)
    lines = live(args.build, args.out, lambda line: print(line, flush=True))
    sys.exit(1 if any(line.startswith("DIFFERS") for line in lines) else 0)


if __name__ == "__main__":
    main()
