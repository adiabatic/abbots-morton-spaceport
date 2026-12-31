"""The small alphabet of the kern tests and the checkouts written from it, which `ams kern-check` (`engine/build-blood/kern_check.blood`) runs over.

The alphabet: ·It is a one-pixel bar; ·No has a `loop` and a `flipped` stance whose right-hand edges differ; ·Tea has a `full` and a `half` stance, and its half has a `pad_left` record, so a half ·Tea can be drawn from the `padded-left-1` copy; ·Day redraws itself through a `joined:` binding when entered at the baseline, and has a `low` drawing a `bind` can name; ·Utter is the trailing component of the ·Day+Utter ligature, whose `full` stance maps to ·Utter's `sole` and whose `bare` stance opts out.

A tree (`write_tree`) is a whole checkout of that alphabet: its rune files, the registry, a glyph file where one is given, the schemas linked from this checkout, an empty ligature-omission ledger, an allow-list where one is given, and a build directory whose table `every-set` holds the join rows and the cells beside each boundary that the test names, in place of a table build's. `marked_tree` writes the one the build package's tests run over (`MARKED`).
"""

from __future__ import annotations

import gzip
import hashlib
import json
import shutil
import warnings
from collections.abc import Mapping, Sequence
from pathlib import Path

import yaml

from engine.fixtures.settlement import cell_label
from engine.pipeline import spec_load
from engine.pipeline.labels import features_for_config
from engine.pipeline.model import CellId, ResolvedSpec
from engine.pipeline.table import BESIDE_KEYS, TABLE, Combinations, JoinRow, JoinTable, join_tsv
from engine.tools import ams_program

REGISTRY = """\
heights: {baseline: 0, x-height: 5, y6: 6, top: 8}
boundary_tokens:
  space: {codepoint: 0x0020, splits_runs: true}
features:
  ss10: {kind: taste, description: "isolated forms overlay", overlay: isolated}
predicate_classes:
  can-enter-at-baseline: {can_enter_at: baseline}
families:
  qsTea: {codepoint: 0xE652}
  qsDay: {codepoint: 0xE653}
  qsDay_qsUtter: {sequence: [qsDay, qsUtter]}
  qsNo: {codepoint: 0xE666}
  qsIt: {codepoint: 0xE670}
  qsUtter: {codepoint: 0xE67A}
"""

REGISTRY_WITHOUT_OVERLAY = REGISTRY.replace(
    'features:\n  ss10: {kind: taste, description: "isolated forms overlay", overlay: isolated}\n',
    "features: {}\n",
)

REGISTRY_WITH_ZWNJ = REGISTRY.replace(
    "  space: {codepoint: 0x0020, splits_runs: true}\n",
    "  space: {codepoint: 0x0020, splits_runs: true}\n  zwnj: {codepoint: 0x200C, splits_runs: true}\n",
)

# The stamp of a tree's table, which no build gives.
TREE_STAMP = "kern-tree"
BUILD = Path("engine") / "out" / "build"


def rune_document(name: str, codepoint: int | None, stances: dict, **rest) -> dict:
    head: dict = {"rune": name}
    if codepoint is not None:
        head["codepoint"] = codepoint
    else:
        head["sequence"] = name.split("_")
    head["ductus"] = {stance: f"The {stance} motion." for stance in stances}
    for stance_name, stance in stances.items():
        stance.setdefault("motion", stance_name)
    return {**head, "stances": stances, **rest}


def alphabet() -> dict[str, dict]:
    return {
        "qsIt": rune_document(
            "qsIt",
            0xE670,
            {
                "sole": {
                    "bitmap": ["#"] * 6,
                    "surface": {
                        "entries": {"baseline": {"x": 0}},
                        "exits": {"baseline": {"x": 1, "unjoined": "safe"}},
                    },
                }
            },
        ),
        "qsNo": rune_document(
            "qsNo",
            0xE666,
            {
                "loop": {
                    "bitmap": ["###"] + ["  #"] * 5,
                    "surface": {
                        "entries": {"baseline": {"x": 2}},
                        "exits": {"baseline": {"x": 3, "unjoined": "safe"}},
                    },
                },
                "flipped": {
                    "bitmap": ["###"] + ["#  "] * 5,
                    "surface": {
                        "entries": {"baseline": {"x": 0}},
                        "exits": {"x-height": {"x": 3, "unjoined": "safe"}},
                    },
                },
            },
        ),
        "qsTea": rune_document(
            "qsTea",
            0xE652,
            {
                "full": {
                    "bitmap": ["#"] * 9,
                    "surface": {
                        "entries": {"baseline": {"x": 0}},
                        "exits": {"baseline": {"x": 1, "unjoined": "safe"}},
                    },
                },
                "half": {
                    "traits": ["half"],
                    "bitmap": ["#"] * 4 + [" "] * 2,
                    "surface": {"exits": {"x-height": {"x": 1, "unjoined": "safe"}}},
                },
            },
            policy={"pad_left": [{"stance": "half", "by": 1, "when": {"right": {"family": "qsIt"}}}]},
        ),
        "qsDay": rune_document(
            "qsDay",
            0xE653,
            {
                "sole": {
                    "bitmap": ["#"] * 6,
                    "bitmaps": {
                        "reach": {"bitmap": ["# "] * 5 + ["##"]},
                        "low": {"bitmap": ["##"] * 6},
                    },
                    "surface": {
                        "entries": {"baseline": {"x": 0, "joined": "reach"}},
                        "exits": {"baseline": {"x": 1, "unjoined": "safe"}},
                    },
                }
            },
        ),
        "qsUtter": rune_document(
            "qsUtter",
            0xE67A,
            {
                "sole": {
                    "bitmap": ["###"] + ["#  "] * 4 + ["###"],
                    "surface": {"entries": {"baseline": {"x": 0}}},
                }
            },
        ),
        "qsDay_qsUtter": rune_document(
            "qsDay_qsUtter",
            None,
            {
                "full": {"outgoing": {"stance": "sole"}, "bitmap": ["####"] * 6},
                "bare": {
                    "outgoing": {"exception": "The bare drawing ends without the trailing stroke."},
                    "bitmap": ["#   "] * 6,
                },
            },
        ),
    }


def roomy_alphabet() -> dict[str, dict]:
    """The alphabet with a blank column at the right of both of ·No's drawings, so ·No's ink stays clear of the next letter's at a kern of -1 and touches it at -2: for the tests that write a kern the defect gate must take."""
    written = alphabet()
    for stance in written["qsNo"]["stances"].values():
        stance["bitmap"] = [f"{row} " for row in stance["bitmap"]]
    return written


def cell(
    rune: str, stance: str, entry: str | None = None, exit: str | None = None, *adjustments: str
) -> CellId:
    return CellId(rune, stance, entry, exit, tuple(adjustments))


IT = cell("qsIt", "sole")
NO_LOOP = cell("qsNo", "loop")
NO_FLIPPED = cell("qsNo", "flipped")
TEA_FULL = cell("qsTea", "full")
TEA_HALF = cell("qsTea", "half")
TEA_FULL_LOCKED = cell("qsTea", "full", None, None, "locked")
UTTER = cell("qsUtter", "sole")
LIGATURE_FULL = cell("qsDay_qsUtter", "full")
LIGATURE_BARE = cell("qsDay_qsUtter", "bare")

Rows = Mapping[str, Sequence[tuple[CellId, CellId, str]]]
Beside = Mapping[str, Mapping[str, Sequence[CellId]]]


def rune_files(
    runes_dir: Path, kerns: Mapping[str, list[dict]] | None = None, written: dict[str, dict] | None = None
) -> None:
    """Write each rune file of `written`, the alphabet by default, with each named rune's `kern:` block set to the records `kerns` gives it, one flow-style record a line as the kern editor writes them."""
    runes_dir.mkdir(parents=True, exist_ok=True)
    for name, document in (written or alphabet()).items():
        records = (kerns or {}).get(name) or []
        block = "".join(
            f"- {yaml.safe_dump(record, default_flow_style=True, sort_keys=False, width=1 << 20)}"
            for record in records
        )
        text = yaml.safe_dump(document, sort_keys=False) + (f"kern:\n{block}" if block else "")
        (runes_dir / f"{name}.yaml").write_text(text)


def tree_spec(root: Path) -> ResolvedSpec:
    """The spec a tree's sources load to, which names its table's cells."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", spec_load.SpecWarning)
        return spec_load.load_spec(
            root / "glyph_data" / "runes",
            root / "glyph_data" / "script.yaml",
            spec_load.DEFAULT_SCHEMA_DIR,
            root / "glyph_data" / "punctuation.yaml",
        )


def table_line(spec: ResolvedSpec, rows: Rows, beside: Beside | None = None) -> str:
    """The head line of the table `every-set` over `rows`, each configuration's join rows, and `beside`, each configuration's cells beside a boundary by head key (`table.BESIDE_KEYS`): its sets are those the configurations name, in the order first named; each row and each listed cell is reached under the combinations of the configurations that list it; its cells are every cell a row or a list names; and it has no rules."""
    named = [*rows, *(config for config in beside or {} if config not in rows)]
    sets = tuple(dict.fromkeys(name for config in named for name in sorted(features_for_config(config))))
    combinations = Combinations(sets)
    cells: dict[CellId, None] = {}
    for config_rows in rows.values():
        for left, right, _junction in config_rows:
            cells.update({left: None, right: None})
    listed: dict[str, dict[str, int]] = {key: {} for key in BESIDE_KEYS}
    for config, keyed in (beside or {}).items():
        for key, held in keyed.items():
            for one in held:
                cells[one] = None
                label = cell_label(spec, one)
                listed[key][label] = listed[key].get(label, 0) | 1 << combinations.number(config)
    line = {
        "config": TABLE,
        "inputs": TREE_STAMP,
        "identity_guard_rules": 0,
        "cited_provenance": [],
        "cells": [[one.rune, one.stance, one.entry, one.exit, list(one.adjustments)] for one in cells],
        "deep_classes": [],
        "rules": [],
        **{key: sorted(found) for key, found in listed.items()},
        "combinations": {
            "sets": list(sets),
            "beside": {
                key: [mask for _label, mask in sorted(found.items())] for key, found in listed.items()
            },
            "rules": [],
        },
    }
    return f"# ams-windows/4\t{json.dumps(line, separators=(',', ':'))}\n"


def join_table(spec: ResolvedSpec, rows: Rows, beside: Beside | None = None) -> str:
    """The join table that goes with `table_line`'s head line."""
    named = [*rows, *(config for config in beside or {} if config not in rows)]
    sets = tuple(dict.fromkeys(name for config in named for name in sorted(features_for_config(config))))
    combinations = Combinations(sets)
    under: dict[tuple[str, str, str], int] = {}
    for config, config_rows in rows.items():
        for left, right, junction in config_rows:
            key = (cell_label(spec, left), cell_label(spec, right), junction)
            under[key] = under.get(key, 0) | 1 << combinations.number(config)
    return join_tsv(JoinTable(TABLE, sets, tuple(JoinRow(*key, 0, mask) for key, mask in under.items())))


def write_table(directory: Path, line: str, joins: str) -> None:
    """Write a table as a build leaves it: the head file that holds `line`, the windows head that names it, and the join table."""
    directory.mkdir(parents=True, exist_ok=True)
    packed = gzip.compress(line.encode(), mtime=0)
    (directory / f"windows-{TABLE}.head.json.gz").write_bytes(packed)
    output = f"windows-{TABLE}.tsv.gz"
    head = {
        "format": "ams-row-delta-head/1",
        "output": output,
        "generation": 1,
        "content": 0,
        "stamps": {
            "inputs": json.loads(line.split("\t", 1)[1])["inputs"],
            "table_digest": "unread",
            "head_file": {
                "name": f"windows-{TABLE}.head.json.gz",
                "size": len(packed),
                "sha256": hashlib.sha256(packed).hexdigest(),
            },
        },
        "base": {"name": f"{output}.1.base", "size": 0, "sha256": "unread", "rows": 0, "rows_bytes": 0},
        "segments": [],
        "merge": "key",
    }
    (directory / f"{output}.head").write_text(json.dumps(head, separators=(",", ":")))
    (directory / f"joins-{TABLE}.tsv").write_text(joins)


def write_tree(
    root: Path,
    rows: Rows,
    beside: Beside | None = None,
    *,
    kerns: Mapping[str, list[dict]] | None = None,
    written: dict[str, dict] | None = None,
    registry: str = REGISTRY,
    punctuation: str | None = None,
    allow: Sequence[str] | None = None,
) -> Path:
    """Write a checkout of the alphabet (`written`, the alphabet by default) with `kerns` at `root`, as the module docstring says, its table over `rows` and `beside` (`table_line`), and return the root."""
    rune_files(root / "glyph_data" / "runes", kerns, written)
    (root / "glyph_data" / "script.yaml").write_text(registry)
    if punctuation is not None:
        (root / "glyph_data" / "punctuation.yaml").write_text(punctuation)
    (root / "engine").mkdir(parents=True, exist_ok=True)
    (root / "engine" / "schema").symlink_to(spec_load.DEFAULT_SCHEMA_DIR, target_is_directory=True)
    (root / "engine" / "ligature-omissions.yaml").write_text("[]\n")
    if allow is not None:
        (root / "engine" / "contact-allow.yaml").write_text(
            yaml.safe_dump([{"signature": signature} for signature in allow])
        )
    spec = tree_spec(root)
    write_table(root / BUILD, table_line(spec, rows, beside), join_table(spec, rows, beside))
    return root


def kern_check(root: Path, request: Mapping, *flags: str) -> tuple[int, dict | None, str]:
    """Run `ams kern-check` over the tree at `root` with `request` on its standard input, and return its exit status, its answer or None, and its standard error."""
    ams_program.ensure_built()
    ran = ams_program.invoke(
        "build", ["kern-check", f"--root={root}", *flags], stdin=json.dumps(request).encode()
    )
    answer = json.loads(ran.stdout) if ran.returncode == 0 else None
    return ran.returncode, answer, ran.stderr.decode()


def request(
    candidates: Sequence[Mapping] = (),
    reach: Sequence[Mapping] = (),
    probes: Sequence[Sequence] = (),
    font: Mapping | None = None,
) -> dict:
    """A kern check request."""
    return {
        "format": "ams-kern-check-request/1",
        "candidates": list(candidates),
        "reach": list(reach),
        "probes": [list(probe) for probe in probes],
        "font": None if font is None else dict(font),
    }


# The checkout that `engine/build-blood/kern_check_tests.blood` runs over, as a tree: the alphabet with a blank column right of ·No's drawings and ·Utter's entry row coverage-only, five marks with the period's own record and two nested groups, and a table of break rows with a cell beside each boundary.
MARKED = ams_program.REPO_ROOT / "engine" / "build-blood" / "fixtures" / "kern-check" / "marked"


def marked_tree(root: Path) -> Path:
    """Write the checkout of `MARKED` at `root`, with the schemas linked and its table in the build directory, and return the root."""
    shutil.copytree(MARKED / "glyph_data", root / "glyph_data")
    (root / "engine").mkdir(parents=True)
    shutil.copyfile(
        MARKED / "engine" / "ligature-omissions.yaml", root / "engine" / "ligature-omissions.yaml"
    )
    (root / "engine" / "schema").symlink_to(spec_load.DEFAULT_SCHEMA_DIR, target_is_directory=True)
    write_table(
        root / BUILD,
        (MARKED / "head-every-set.txt").read_text(),
        (MARKED / "joins-every-set.tsv").read_text(),
    )
    return root
