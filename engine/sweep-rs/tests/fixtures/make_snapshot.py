"""Write into `snapshot/` beside this file the inputs and golden outputs of the snapshot side's command-line tests (`engine/sweep-rs/tests/snapshot.rs`): two small builds in the forms the pipeline writes them, and what the Python the crate stands beside makes of them.

- `before/` and `after/`: each settled configuration's settlement and join tables, and its windows output in the segment format (`row_delta`): a head, a head file holding its head line, a base and, in `after/`, a segment of upserts and a tombstone over the same base; the rules and certificates name the mini fixture spec's runes, a guard certificate and a ligature among them, and the rows a deep class. `after/` settles ·Tea after ·Day+Utter and before ·May another way under every configuration but ss03, adds a window, drops one, and changes a join row under ss04. Every gzipped file is stored deflate blocks this script writes itself (`_gzipped`), so these files do not depend on the zlib the Python links. Each holds a `kern.tsv` and a `Senior-Regular.otf`, the review corpus fixtures' snapshot and new fonts.
- `golden/snapshot.json`: the record `snapshot.take` writes of `before/` over the mini spec's dump (`review-units/spec.json`), taken at `TAKEN_AT` under Python `PYTHON`, with `before` as its source; its directory is its digest's first twelve hex digits.
- `golden/python-snapshot/`: that snapshot's directory as `snapshot.take` wrote it, its tables and certificates packed by the zlib this Python links and its windows files copies of `before/`'s, which the crate's tests read as a snapshot Python took.
- `golden/window-diff-<config>.json`: what `window_diff.diff_config` finds between that snapshot's windows rows and `after/`'s, written as `ams-sweep window-diff` writes it.
- `golden/accept-sweep.json`: the record `accept_sweep.ensure` writes over that snapshot and `after/` at a context of 0 with its scan one thread wide, run at `TAKEN_AT`, its times and peaks zero. The fonts hold no Quikscript letter, so no text shows a change and every cell change is unwitnessed.

Run it from the repository root, after a change to it, to the snapshot side's Python or to the mini fixture spec, with `uv run python engine/sweep-rs/tests/fixtures/make_snapshot.py`; it rewrites every file.
"""

from __future__ import annotations

import hashlib
import json
import platform
import shutil
import struct
import sys
import tempfile
import zlib
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.pipeline import fixtures  # noqa: E402
from engine.review import accept_sweep, snapshot, tablediff, window_diff  # noqa: E402

OUT = HERE / "snapshot"
TAKEN_AT = "2026-12-13T00:00:00Z"
PYTHON = "3.15.2"
STAMP = "fp-fixture"
CLASS = "#C0123456789ab"
SETTLEMENT_COLUMNS = (
    "input\tbacktrack\tlookahead1\tlookahead2\tlookahead3\tlookahead4\toutcome\tjoint\tprovenance"
)
COLUMNS = "input\tleft\tlookahead1\tlookahead2\tlookahead3\tlookahead4\toutcome\n"


def _rules(config: str, after: bool) -> list[list]:
    """A configuration's rules, as the head line lists them: input, five slots, outcome, provenance, joint."""
    moved = after and config != "ss03"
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
    ["#guard", "ss03", "qsMay"],
    ["qsDay_qsUtter", "qsTea", "qsMay"],
    [],
]


def _windows(config: str, after: bool) -> dict[tuple[str, ...], str]:
    """A configuration's window rows by key."""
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
    if after and config != "ss03":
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


def _write_build(directory: Path, after: bool) -> None:
    directory.mkdir(parents=True)
    for config in tablediff.SETTLED_CONFIGS:
        rules = _rules(config, after)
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
        (directory / f"settlement-{config}.tsv").write_text("\n".join(settlement) + "\n", encoding="utf-8")
        extension = "1" if after and config == "ss04" else "0"
        joins = [
            f"# join table, config {config}",
            "left\tright\tjunction\textension",
            f"qsMay.a\tqsTea.full\ty5\t{extension}",
            "qsTea.full\tqsMay.a\tbreak\t0",
        ]
        (directory / f"joins-{config}.tsv").write_text("\n".join(joins) + "\n", encoding="utf-8")
        head_document = {
            "config": config,
            "inputs": STAMP,
            "cells": [["qsTea", "full", None, None, []]],
            "rules": rules,
            "identity_guard_rules": 0,
            "cited_provenance": ["glyph_data/runes/qsTea.yaml:entries[0]"],
            "deep_classes": [[CLASS, ["qsTea", "qsMay"]]],
            "certificates": CERTIFICATES,
        }
        head_line = ("# ams-windows/3\t" + json.dumps(head_document, separators=(",", ":")) + "\n").encode()
        head_file = f"windows-{config}.head.json.gz"
        packed_head = _gzipped(head_line)
        (directory / head_file).write_bytes(packed_head)
        output = f"windows-{config}.tsv.gz"
        base_rows = _windows(config, False)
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
            target = _windows(config, True)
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
        (directory / f"{output}.head").write_text(json.dumps(head, indent=1) + "\n", encoding="utf-8")
    (directory / "kern.tsv").write_text("# kern table\nqsTea\tqsMay\t-50\n", encoding="utf-8")
    font = HERE / "review-corpus" / ("new" if after else "snapshot") / "Senior-Regular.otf"
    shutil.copyfile(font, directory / "Senior-Regular.otf")


def _diff_json(found: window_diff.ConfigDiff) -> str:
    """A diff as `ams-sweep window-diff` writes it."""
    return (
        json.dumps(
            {
                "config": found.config,
                "groups": found.groups,
                "differing": found.differing,
                "one_sided": found.one_sided,
                "windows": found.windows,
                "cells": [
                    {
                        "input": cell.input,
                        "old": cell.old,
                        "new": cell.new,
                        "windows": cell.windows,
                        "example": list(cell.example),
                        "witnesses": [list(labels) for labels in cell.witnesses],
                    }
                    for cell in found.cells
                ],
            },
            separators=(",", ":"),
        )
        + "\n"
    )


def main(out: Path = OUT) -> None:
    """Write every file into `out`."""
    with (
        mock.patch.object(snapshot, "utc_now", lambda: TAKEN_AT),
        mock.patch.object(platform, "python_version", lambda: PYTHON),
    ):
        _write(out)


def _write(out: Path) -> None:
    shutil.rmtree(out, ignore_errors=True)
    _write_build(out / "before", after=False)
    _write_build(out / "after", after=True)
    golden = out / "golden"
    golden.mkdir()
    spec = fixtures.mini_spec()
    with tempfile.TemporaryDirectory() as scratch:
        home = Path(scratch) / "home"
        taken = snapshot.take(out / "before", home, spec=spec, repo_root=out)
        (golden / "snapshot.json").write_bytes((taken.directory / snapshot.RECORD_NAME).read_bytes())
        shutil.copytree(taken.directory, golden / "python-snapshot")
        for config in tablediff.SETTLED_CONFIGS:
            found = window_diff.diff_config(taken.windows, out / "after", config)
            (golden / f"window-diff-{config}.json").write_text(_diff_json(found), encoding="utf-8")
        record_path = Path(scratch) / "accept-sweep.json"
        outcome = accept_sweep.ensure(
            store=record_path,
            tables=out / "after",
            home=home,
            record_path=record_path,
            spec=spec,
            repo_root=out,
            ordinary_context=0,
            diff=lambda accepted, tables, configs: {
                config: window_diff.diff_config(accepted.windows, Path(tables), config) for config in configs
            },
            scan=lambda work: accept_sweep.run_scan(work, threads=1),
            say=lambda _line: None,
        )
        record = outcome.record
        assert record is not None
        for field in ("diff_seconds", "seconds", "peak_diff_bytes", "peak_scan_bytes"):
            record["cost"][field] = 0
        (golden / "accept-sweep.json").write_text(json.dumps(record, indent=1) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
