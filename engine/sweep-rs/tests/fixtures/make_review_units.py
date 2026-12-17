"""Write into `review-units/` beside this file the inputs of the finder's cargo tests (`engine/sweep-rs/src/review_units.rs`), and of the test that holds the letters the corpus build's finder scans to the ones the accept's sweep scans (`engine/sweep-rs/src/accept_sweep.rs`). The tests make their edited copy of the mini bundle's font themselves.

- `spec.json`: the pipeline's mini fixture spec's dump (`kernel_io.spec_bytes` of `fixtures.mini_spec`).
- `changed-config.json`: one changed configuration's line of the table diff's answer over that spec, as the crate writes it (`engine/sweep-rs/src/table_diff.rs`): changed, provenance-only, regrouped, removed and added settlement rows over several runes, among them a `.noentry` input, a ligature, a letter whose rows changed both in what they settle to and in their provenance alone, one whose rows changed only in their provenance, and a label no rune spells; one changed join row; and both tables' certificates, the two lists of different lengths, holding texts of different lengths, a text both tables hold, texts of runes whose rows did not change, and rules with no text and with an empty one.

Beside them is `letters.json`, which this script does not write: the letters both of the crate's readings of that line scan, one letter a line, each its rune, its spelling's code points or null, and its certificates' code points, shortest first, in order. The crate's two readings are held to it. A change to this script, to the mini fixture spec or to which letters the sweep scans rewrites it by hand and checks it against the rules both crate modules' docs state: the letters are the runes of the line's settlement entries, a `.noentry` input under its letter, in the order the entries first name them, provenance-only entries and labels no rune spells left out of the spellings; each spelling is the rune's code point, or a ligature's components'; and each letter's certificates are the distinct texts of its rules' certificates in either table, none empty, shortest first and then by code points.

`engine/test_review_accept_sweep.py` holds every file this writes to what `files` makes. Run it from the repository root, after a change to it or to the mini fixture spec, with `uv run python engine/sweep-rs/tests/fixtures/make_review_units.py`; it rewrites both files and leaves `letters.json` as it is.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.pipeline import fixtures, kernel_io  # noqa: E402

OUT = HERE / "review-units"
CONFIG = "default"
# The code points the record's certificates hold: the space and the mini spec's letters.
SPACE = 0x20
PEA, TEA, DAY, SEE = 0xE650, 0xE652, 0xE653, 0xE65A
MAY, LOW, OY, UTTER = 0xE665, 0xE667, 0xE679, 0xE67A


def _key(input_label: str, *slots: list[str] | None) -> list:
    """A settlement key as the answer writes it: the input and five slots, each null or its members in byte order."""
    padded = [*slots, *([None] * (5 - len(slots)))]
    return [input_label, *(None if slot is None else sorted(slot) for slot in padded)]


def _value(outcome: str, provenance: str, joint: bool = False) -> list:
    return [outcome, joint, provenance]


# The changed configuration's answer line, its entries in the order the table diff lists them: the changed and provenance-only entries, the regrouped ones, the removals, then the additions.
RECORD = {
    "config": CONFIG,
    "state": "changed",
    "settlement": [
        [
            "changed",
            _key("qsTea.noentry", ["qsDay.full"]),
            _value("qsTea.noentry", "glyph_data/runes/qsTea.yaml:entries[0]"),
            _value("qsTea.half.en-y5", "glyph_data/runes/qsTea.yaml:entries[0]"),
            [],
        ],
        [
            "provenance-only",
            _key("qsOy"),
            _value("qsOy.sole", "glyph_data/runes/qsOy.yaml:exits[0]"),
            _value("qsOy.sole", "glyph_data/runes/qsOy.yaml:exits[1]"),
            [],
        ],
        [
            "changed",
            _key("qsMay", None, ["qsTea.noentry", "qsTea"]),
            _value("qsMay.loop", "glyph_data/runes/qsMay.yaml:exits[0]"),
            _value("qsMay.loop.ex-y5", "glyph_data/runes/qsMay.yaml:exits[0]", joint=True),
            [],
        ],
        [
            "provenance-only",
            _key("qsMay", ["qsPea.full"]),
            _value("qsMay.loop", "glyph_data/runes/qsMay.yaml:entries[0]"),
            _value("qsMay.loop", "glyph_data/runes/qsMay.yaml:entries[1]"),
            [],
        ],
        [
            "regrouped",
            _key("qsDay_qsUtter"),
            None,
            None,
            [
                ["removed", _key("qsDay_qsUtter"), _value("qsDay_qsUtter.full", ""), None, []],
                [
                    "added",
                    _key("qsDay_qsUtter", ["qsPea.full"]),
                    None,
                    _value("qsDay_qsUtter.full.ex-y5", "glyph_data/runes/qsDay_qsUtter.yaml:exits[0]"),
                    [],
                ],
            ],
        ],
        ["removed", _key("qsPea", None, ["qsOy"]), _value("qsPea.full", ""), None, []],
        ["added", _key("qsNothing"), None, _value("qsNothing.sole", "glyph_data/runes/qsNothing.yaml"), []],
        [
            "added",
            _key("qsTea", ["qsSee"]),
            None,
            _value("qsTea.full", "glyph_data/runes/qsTea.yaml:entries[1]"),
            [],
        ],
    ],
    "joins": [
        ["changed", ["qsDay_qsUtter.full.ex-y5", "qsTea.half.en-y5"], ["x-height", 1], ["x-height", 0]]
    ],
    "old": [
        ["qsTea.noentry", [DAY, TEA]],
        ["qsTea", [TEA]],
        ["qsMay", [TEA, MAY, TEA]],
        ["qsMay", None],
        ["qsMay", []],
        ["qsOy", [OY, PEA]],
        ["qsDay_qsUtter", [DAY, UTTER]],
        ["qsPea", [SPACE, PEA]],
        ["qsSee", [SEE]],
    ],
    "new": [
        ["qsTea.noentry", "qsTea.half.en-y5", [DAY, TEA]],
        ["qsTea", "qsTea.full", [PEA, TEA]],
        ["qsMay", "qsMay.loop.ex-y5", [MAY, TEA]],
        ["qsMay", "qsMay.loop", [PEA, MAY]],
        ["qsOy", "qsOy.sole", [OY]],
        ["qsDay_qsUtter", "qsDay_qsUtter.full.ex-y5", [DAY, UTTER, TEA]],
        ["qsDay_qsUtter", "qsDay_qsUtter.full", None],
        ["qsNothing", "qsNothing.sole", [PEA, PEA]],
        ["qsPea", "qsPea.full", [PEA]],
        ["qsSee", "qsSee.normal", [SEE, TEA]],
        ["qsLow", "qsLow.sole", [LOW]],
    ],
}


def files() -> dict[str, bytes]:
    """Every file this writer writes, by name under `review-units/`."""
    return {
        "spec.json": kernel_io.spec_bytes(fixtures.mini_spec()),
        "changed-config.json": (json.dumps(RECORD, separators=(",", ":")) + "\n").encode(),
    }


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for name, data in files().items():
        (OUT / name).write_bytes(data)
    print(f"wrote the review units' fixtures under {OUT}")


if __name__ == "__main__":
    main()
