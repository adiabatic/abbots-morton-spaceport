"""Write into `snapshot/` beside this file two small builds in the forms the pipeline writes them. The accept's tests (`engine/test_review_accept.py`) accept `after/`, and `engine/sweep-blood/fixtures/kept/snapshots.json.gz` keeps both among its inputs.

- `before/` and `after/`: the settlement and join tables of the one table a take covers, `every-set` (`table.TABLE`), and its windows output in the segment format (`row_delta`): a head, a head file holding its head line, a base and, in `after/`, a segment of upserts and a tombstone over the same base; the rules and certificates name the mini fixture spec's runes, a ligature among them, and the rows a deep class. `after/` settles ·Tea after ·Day+Utter and before ·May another way, adds a window, drops one, and changes a join row. Every gzipped file is stored deflate blocks this script writes itself (`_gzipped`), so these files do not depend on the zlib the Python links. Each holds a `kern.tsv` and a `Senior-Regular.otf`, the review corpus fixtures' snapshot and new fonts.

Run it from the repository root, after a change to it, to the mini fixture spec or to the review corpus fixtures' fonts, with `uv run python -m engine.fixtures.make_snapshot`. It copies those fonts, so `review-corpus/` has to be there: `uv run python -m engine.fixtures.make_review_corpus` writes it. It rewrites `before/` and `after/`, which `engine/test_review_snapshot.py` holds to it.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import struct
import zlib
from pathlib import Path

from engine.pipeline import table

HERE = Path(__file__).resolve().parent
OUT = HERE / "snapshot"
# Each build's font.
FONTS = {
    "before": HERE / "review-corpus" / "snapshot" / "Senior-Regular.otf",
    "after": HERE / "review-corpus" / "new" / "Senior-Regular.otf",
}
STAMP = "fp-fixture"
CLASS = "#C0123456789ab"
SETTLEMENT_COLUMNS = (
    "input\tbacktrack\tlookahead1\tlookahead2\tlookahead3\tlookahead4\toutcome\tjoint\tprovenance"
)
COLUMNS = "input\tleft\tlookahead1\tlookahead2\tlookahead3\tlookahead4\toutcome\n"
# The table's settlement sets in the bit order of a combination's number, as the kernel lists them, and the mask of all their combinations.
SETS = ("ss03", "ss04", "ss07", "ss05")
EVERY_COMBINATION = format((1 << (1 << len(SETS))) - 1, "x")


def _rules(moved: bool) -> list[list]:
    """The table's rules, as the head line lists them: input, five slots, outcome, provenance, joint."""
    return [
        [
            "qsDay_qsUtter",
            None,
            None,
            None,
            None,
            None,
            "qsDay_qsUtter.full",
            ["glyph_data/runes/qsDay.yaml:ligatures[0]"],
            False,
        ],
        ["qsMay", None, None, None, None, None, "qsMay.a", ["glyph_data/runes/qsMay.yaml:entries[0]"], False],
        [
            "qsTea",
            ["qsDay_qsUtter.full"],
            ["qsMay"],
            None,
            None,
            None,
            "qsTea.half" if moved else "qsTea.full",
            ["glyph_data/runes/qsTea.yaml:entries[0]"],
            moved,
        ],
        [
            "qsTea",
            None,
            None,
            None,
            None,
            None,
            "qsTea.sole",
            ["glyph_data/runes/qsTea.yaml:entries[1]"],
            False,
        ],
    ]


CERTIFICATES = [
    ["qsDay_qsUtter", "qsTea"],
    ["qsMay"],
    ["qsDay_qsUtter", "qsTea", "qsMay"],
    [],
]


def _windows(after: bool) -> dict[tuple[str, ...], str]:
    """The table's window rows by key."""
    rows = {
        ("qsDay_qsUtter", "#EDGE", "qsTea", "#NA", "#NA", "#NA"): "qsDay_qsUtter.full",
        ("qsDay_qsUtter", "space", "qsTea", "#NA", "#NA", "#NA"): "qsDay_qsUtter.full",
        ("qsMay", "#EDGE", "qsTea", "#NA", "#NA", "#NA"): "qsMay.a",
        ("qsMay", "qsTea.full", "#EDGE", "#NA", "#NA", "#NA"): "qsMay.a",
        ("qsMay", "qsTea.half", "#EDGE", "#NA", "#NA", "#NA"): "qsMay.a",
        ("qsTea", "#EDGE", "#EDGE", "#NA", "#NA", "#NA"): "qsTea.sole",
        ("qsTea", "qsDay_qsUtter.full", "qsMay", "qsTea", CLASS, "#NA"): "qsTea.full",
        ("qsTea", "qsDay_qsUtter.full", "qsMay", "qsTea", "#NA", "#NA"): "qsTea.full",
        ("qsTea", "qsDay_qsUtter.full", "qsMay", "#NA", "#NA", "#NA"): "qsTea.full",
        ("qsTea", "qsMay.a", "qsMay", "#EDGE", "#NA", "#NA"): "qsTea.sole",
    }
    if after:
        rows[("qsTea", "qsDay_qsUtter.full", "qsMay", "qsTea", CLASS, "#NA")] = "qsTea.half"
        rows[("qsTea", "qsDay_qsUtter.full", "qsMay", "qsTea", "qsDay_qsUtter", "qsTea")] = "qsTea.half"
        rows[("qsMay", "#EDGE", "qsMay", "#NA", "#NA", "#NA")] = "qsMay.a"
        del rows[("qsDay_qsUtter", "space", "qsTea", "#NA", "#NA", "#NA")]
    return dict(sorted(rows.items()))


def _gzipped(data: bytes) -> bytes:
    """`data` gzipped as one member of stored deflate blocks, with no name, a zero time and the unknown system, written here rather than by zlib, so the fixture's packed bytes, and the sizes and SHA-256 digests its heads record of them, are the same whatever zlib the Python links."""
    blocks = bytearray()
    chunks = [data[at : at + 0xFFFF] for at in range(0, len(data), 0xFFFF)] or [b""]
    for number, chunk in enumerate(chunks):
        final = 1 if number == len(chunks) - 1 else 0
        blocks += bytes([final]) + struct.pack("<HH", len(chunk), 0xFFFF ^ len(chunk)) + chunk
    return (
        b"\x1f\x8b\x08\x00\x00\x00\x00\x00\x00\xff"
        + bytes(blocks)
        + struct.pack("<II", zlib.crc32(data), len(data))
    )


def _part(directory: Path, name: str, data: bytes, rows: int, rows_bytes: int) -> dict:
    packed = _gzipped(data)
    (directory / name).write_bytes(packed)
    return {
        "name": name,
        "size": len(packed),
        "sha256": hashlib.sha256(packed).hexdigest(),
        "rows": rows,
        "rows_bytes": rows_bytes,
    }


def write_table(directory: Path, after: bool) -> None:
    """Write the table's settlement and join tables and its windows output into a build's directory."""
    config = table.TABLE
    rules = _rules(after)
    settlement = [f"# settlement table, config {config}", SETTLEMENT_COLUMNS] + [
        "\t".join(
            (
                rule[0],
                *(" ".join(slot) if slot else "-" for slot in rule[1:6]),
                rule[6],
                "joint" if rule[8] else "-",
                "; ".join(rule[7]),
            )
        )
        for rule in rules
    ]
    table.settlement_path(directory).write_text("\n".join(settlement) + "\n", encoding="utf-8")
    extension = "1" if after else "0"
    joins = [
        f"# join table, config {config}, sets {','.join(SETS)}",
        "left\tright\tjunction\textension\tunder",
        f"qsMay.a\tqsTea.full\ty5\t{extension}\t{EVERY_COMBINATION}",
        f"qsTea.full\tqsMay.a\tbreak\t0\t{EVERY_COMBINATION}",
    ]
    table.joins_path(directory).write_text("\n".join(joins) + "\n", encoding="utf-8")
    beside = {key: [] for key in table.BESIDE_KEYS}
    head_document = {
        "config": config,
        "inputs": STAMP,
        "identity_guard_rules": 0,
        "cited_provenance": ["glyph_data/runes/qsTea.yaml:entries[0]"],
        "cells": [["qsTea", "full", None, None, []]],
        "deep_classes": [[CLASS, ["qsTea", "qsMay"]]],
        "rules": rules,
        "certificates": CERTIFICATES,
        **beside,
        "combinations": {
            "sets": list(SETS),
            "beside": beside,
            "rules": [int(EVERY_COMBINATION, 16)] * len(rules),
        },
        "passed_over": 0,
    }
    head_line = (
        f"# {table.WINDOWS_FORMAT}\t" + json.dumps(head_document, separators=(",", ":")) + "\n"
    ).encode()
    head_file = f"windows-{table.TABLE}.head.json.gz"
    packed_head = _gzipped(head_line)
    (directory / head_file).write_bytes(packed_head)
    output = table.WINDOWS_OUTPUT
    base_rows = _windows(False)
    lines = [("\t".join((*key, outcome)) + "\n").encode() for key, outcome in base_rows.items()]
    base = _part(
        directory,
        f"{output}.1.base",
        head_line + COLUMNS.encode() + b"".join(lines),
        len(lines),
        sum(map(len, lines)),
    )
    segments = []
    if after:
        target = _windows(True)
        changes = []
        for key in sorted(set(base_rows) | set(target)):
            if key not in target:
                changes.append(("-\t" + "\t".join(key) + "\n").encode())
            elif base_rows.get(key) != target[key]:
                changes.append(("+\t" + "\t".join((*key, target[key])) + "\n").encode())
        header = (
            json.dumps(
                {
                    "format": "ams-row-delta-segment/1",
                    "output": output,
                    "generation": 1,
                    "segment": 1,
                    "merge": "key",
                }
            )
            + "\n"
        ).encode()
        if changes:
            segments.append(
                _part(
                    directory,
                    f"{output}.1.1.delta",
                    header + b"".join(changes),
                    len(changes),
                    sum(map(len, changes)),
                )
            )
    head = {
        "format": "ams-row-delta-head/1",
        "output": output,
        "generation": 1,
        "content": 1 + len(segments),
        "stamps": {
            "inputs": STAMP,
            "table_digest": hashlib.sha256(f"{config}{after}".encode()).hexdigest(),
            "head_file": {
                "name": head_file,
                "size": len(packed_head),
                "sha256": hashlib.sha256(packed_head).hexdigest(),
            },
        },
        "base": base,
        "segments": segments,
        "merge": "key",
    }
    table.windows_head_path(directory).write_text(json.dumps(head, indent=1) + "\n", encoding="utf-8")


def _write_build(directory: Path, after: bool) -> None:
    directory.mkdir(parents=True)
    write_table(directory, after)
    (directory / "kern.tsv").write_text("# kern table\nqsTea\tqsMay\t-50\n", encoding="utf-8")
    shutil.copyfile(FONTS["after" if after else "before"], directory / "Senior-Regular.otf")


def main(out: Path = OUT) -> None:
    """Write both builds into `out`; without the fonts it copies, it stops before it changes anything there."""
    for font in FONTS.values():
        if not font.is_file():
            raise SystemExit(
                f"{font} is missing: write it first with `uv run python -m engine.fixtures.make_review_corpus`"
            )
    for name in ("before", "after"):
        shutil.rmtree(out / name, ignore_errors=True)
    _write_build(out / "before", after=False)
    _write_build(out / "after", after=True)


if __name__ == "__main__":
    main()
