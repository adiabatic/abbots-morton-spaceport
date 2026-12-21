"""Write the fixtures and goldens of the intent's command-line tests (`engine/build-rs/tests/intent.rs`), the goldens from the Python the crate's computation stands beside, so the expected intents and refusals are what `font_intent.senior` gives over the same sources (`intent_parity.Sources.python`), not only what the crate gives.

`intent/cases.json` holds the cases, each a small checkout: a glyph file's text (`store`, written as `glyph_data/store.yaml` beside `glyph_data/metadata.yaml`, the compile fixtures' metadata), or none for a font of runes alone, the glyph-name map (`GLYPH_NAMES`, or the case's own `names`), the rune records in a compile request's form, and the runes' code points. They are the cases of `engine/test_font_intent.py`: its glyph stores (`STORES`), the hand-made sources its three rule tests state, here as glyph files, its font of runes alone, and each refusal, with the refusals `font_intent.load_sources` makes and the one that names a rune record; rules those leave unpinned (`rules-long-uni-names`, `rules-base-and-drawing`, `rules-rune-after-the-glyph-files`, `rules-rune-offsets`, `rules-later-metadata`); and the cases on which the crate follows the compile where the Python does otherwise (`departs-…`, each with its `departs`, what the Python does there). `GLYPH_NAMES` is the part of the repository's glyph-name map those cases' glyph names reach.

The goldens, under `golden/intent/`, are the Python's: `<case>.json`, the intent in `FontIntent.document`'s form, indented by two spaces, its mappings in the Python's order, or `<case>.refused`, the refusal's message with the checkout's path written `<root>`. A `departs-…` case's golden is the crate's own, which this writer neither writes nor checks: `engine/build-rs/tests/intent.rs` says how it is written, and holds the crate's intent for it to the font the compile writes from the case.

Run it from the repository root: `uv run python engine/build-rs/tests/fixtures/make_intent_fixtures.py` writes every fixture and the Python's goldens, and drops a golden no case names; with `--check` it writes them into a scratch directory and exits 1, naming each file, where they differ from the checked-in ones, which `engine/test_intent_parity.py` runs.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
import tempfile
import textwrap
from dataclasses import dataclass
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
sys.path.insert(0, str(ROOT))

from engine.pipeline import compile_exec, font_intent
from engine.pipeline.model import GlyphRecord
from engine.test_font_intent import SIX, STORES
from engine.tools import intent_parity

FIXTURES = HERE / "intent"
GOLDEN = HERE.parent / "golden" / "intent"
CASES = "cases.json"
SOURCE = "make_intent_fixtures.py"
METADATA = (HERE / "compile" / "glyph_data" / "metadata.yaml").read_text()
# Where a case's checkout stands in a golden refusal.
ROOT_MARK = "<root>"
# The glyph-name map of every case that names none of its own: the entries of postscript_glyph_names.yaml the cases' glyph names reach.
GLYPH_NAMES = textwrap.dedent("""\
    space: 0x0020
    exclam: 0x0021
    grave: 0x0060
    dieresis: 0x00A8
    acute: 0x00B4
    periodcentered: 0x00B7
    cedilla: 0x00B8
    Aring: 0x00C5
    agrave: 0x00E0
    aacute: 0x00E1
    oacute: 0x00F3
    uacute: 0x00FA
    dotlessi: 0x0131
    qsPea: 0xE650
    qsTea: 0xE652
    qsAngleParenLeft: 0xE66E
    """)
# The glyph-name map `engine/test_font_intent.py`'s hand-made sources carry, which the cases of its advance and cmap rule tests take; the cases of its GDEF rule test, which asserts the glyph classes alone, take `GLYPH_NAMES`, under which the compile compiles them.
HAND_NAMES = "periodcentered: 0x00B7\nqsPea: 0xE650\nspace: 0x0020\n"
Rune = tuple[str, list[str], int, Any]


@dataclass(frozen=True)
class Case:
    """One case: its name, what it is, its glyph file's text or None for a font of runes alone, its own glyph-name map or None for `GLYPH_NAMES`, the rune records as (name, rows, y_offset, advance), the runes' code points, and, for a case on which the crate follows the compile and not the Python, what the Python does there."""

    name: str
    description: str
    store: str | None
    runes: tuple[Rune, ...] = ()
    codepoints: tuple[tuple[str, int | None], ...] = ()
    names: str | None = None
    departs: str | None = None

    def records(self) -> tuple[GlyphRecord, ...]:
        return tuple(
            GlyphRecord(name=name, bitmap=tuple(rows), y_offset=y_offset, advance_width=advance)
            for name, rows, y_offset, advance in self.runes
        )

    def document(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "store": self.store,
            "names": self.names,
            "glyphs": compile_exec.glyph_entries(self.records()),
            "rune_codepoints": dict(self.codepoints),
            "departs": self.departs,
        }

    def checkout(self, root: Path) -> intent_parity.Sources:
        """The case written as a checkout under `root`, and the sources both sides compute its intent from."""
        (root / "glyph_data").mkdir(parents=True)
        (root / "glyph_data" / "metadata.yaml").write_text(METADATA)
        if self.store is not None:
            (root / "glyph_data" / "store.yaml").write_text(self.store)
        (root / "postscript_glyph_names.yaml").write_text(self.names or GLYPH_NAMES)
        return intent_parity.Sources(
            self.records(), dict(self.codepoints), root, whole=self.store is not None
        )


def _slug(label: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-")


def _glyphs(body: str) -> str:
    return "glyphs:\n" + textwrap.indent(textwrap.dedent(body), "  ")


def _records(lines: tuple[str, ...]) -> str:
    return "glyphs:\n" + "".join(f"  {line}\n" for line in lines)


GDEF_GLYPHS = (
    'acute: {bitmap: ["#"], is_mark: true, y_offset: 7}',
    'a: {bitmap: ["#"], top_mark_y: 6}',
    'c: {bitmap: ["#"], bottom_mark_y: 0}',
    "aacute: {base: a, top: acute, top_mark_y: 8}",
)
CEDILLA = 'cedilla: {bitmap: ["#"], is_mark: true, y_offset: -1}'
REFUSED_RECORDS = (
    (
        "advance-float",
        '  b: {bitmap: ["#"], advance_width: 6.0}\n',
        "a drawn glyph's advance is a float",
    ),
    (
        "advance-half",
        "  b: {advance_width: 2.5}\n",
        "an empty glyph's advance is half a pixel",
    ),
    (
        "advance-proportional",
        '  b.prop: {bitmap: ["#"], advance_width: 6.0}\n',
        "a proportional record's advance is a float, and the refusal names its key",
    ),
    ("record-list", '  b: [bitmap, "#"]\n', "a glyph record is a list"),
    ("record-int", "  b: 7\n", "a glyph record is an integer, and the refusal's article agrees"),
    (
        "proportional-twice",
        '  b.alt.prop: {bitmap: ["#"]}\n  b.prop.alt: {bitmap: ["##"]}\n',
        "two proportional keys name one glyph",
    ),
)


def cases() -> list[Case]:
    """Every case, as the module docstring lists them."""
    hand = [
        Case(
            "rules-advances",
            "the advances of drawn, tightened, composite, empty and rune records, with `space` and `uni200C` added",
            _glyphs("""\
                a.prop: {bitmap: ["###"], top_mark_y: 1}
                a: {bitmap: ["#####"]}
                acute: {bitmap: ["#"], is_mark: true, advance_width: 0}
                aacute.prop: {base: a, top: acute}
                abase: {base: space}
                anull: {base: aacute}
                uniE6F0: {bitmap: ["####"]}
                blank: {advance_width: 3}
                nothing: {}
                periodcentered.prop: {bitmap: ["####"]}
                """),
            (
                ("qsPea", ["#####"], 0, None),
                ("qsPea.half", ["##"], 0, None),
                ("periodcentered", ["#"], 0, None),
            ),
            (("qsPea", 0xE650),),
            HAND_NAMES,
        ),
        Case(
            "rules-cmap",
            "a rune's code point from its rune file, a rune of none, and names of one character, `uniXXXX`, `uXXXXX` and the glyph-name map",
            _glyphs("""\
                A: {bitmap: ["#"]}
                uni00C0: {bitmap: ["#"]}
                u10450: {bitmap: ["#"]}
                u0041: {bitmap: ["#"]}
                """),
            (
                ("qsPea", ["#"], 0, None),
                ("qsPea_qsTea", ["#"], 0, None),
                ("periodcentered", ["#"], 0, None),
            ),
            (("qsPea", 0xE651), ("qsPea_qsTea", None)),
            HAND_NAMES,
        ),
        Case(
            "rules-gdef-top",
            "a mark on top classes the glyphs anchored on top, and no glyph anchored below alone or composed of others",
            _records(GDEF_GLYPHS),
        ),
        Case(
            "rules-gdef-both",
            "marks on both sides class the glyphs anchored on either",
            _records((*GDEF_GLYPHS, CEDILLA)),
        ),
        Case(
            "rules-gdef-unmarked",
            "with no mark nothing is classed",
            _records(tuple(line for line in GDEF_GLYPHS if "is_mark" not in line)),
        ),
        Case(
            "rules-rune-offsets",
            "rune records away from the baseline, drawn and empty, as composites' bases and accents: a rune record's `y_offset` moves no advance",
            _glyphs("""\
                a: {bitmap: ["#"], top_mark_y: 6, bottom_mark_y: 0}
                o: {y_offset: 2, top_mark_y: 6}
                uni00E1: {base: a, top: acute, bottom: periodcentered}
                uni00F0: {base: qsPea}
                uni00F1: {base: exclam}
                uni00F3: {base: o, top: exclam}
                """),
            (
                ("acute", ["##"], 7, None),
                ("periodcentered", ["###"], -4, None),
                ("qsPea", ["####"] * 9, -3, None),
                ("exclam", [], 5, None),
            ),
            (("qsPea", 0xE650),),
        ),
        Case(
            "rules-runes-alone",
            "a font of runes alone reads the glyph-name map and classes nothing",
            None,
            (("periodcentered", ["#"], 0, None),),
        ),
    ]
    hand += [
        Case(
            "rules-long-uni-names",
            "a name of `uni` and five digits, or `u` and six, stands for no code point of its own and is the glyph-name map's",
            _glyphs("""\
                uni00E90: {bitmap: ["#"]}
                u104500: {bitmap: ["##"]}
                uni00E9: {bitmap: ["#"]}
                u10450: {bitmap: ["#"]}
                """),
            names=GLYPH_NAMES + "uni00E90: 0xF001\nu104500: 0xF002\n",
        ),
        Case(
            "rules-base-and-drawing",
            "a record with a `base` and a drawing of its own draws its own bitmap, and one whose bitmap has no row is the composite",
            _glyphs("""\
                o: {bitmap: ["###"], top_mark_y: 3}
                acute: {bitmap: ["#####", "#####"]}
                oacute: {base: o, top: acute, bitmap: ["#"]}
                uni01A1: {base: o, top: acute, bitmap: []}
                uni00F2: {base: o, top: acute}
                """),
        ),
    ]
    hand += [
        Case(
            "rules-rune-after-the-glyph-files",
            "a rune record takes its name from a glyph-file record of it and comes after every glyph-file record, so it is the later glyph at a code point a glyph-file record also stands for",
            _glyphs("""\
                periodcentered: {bitmap: ["####"]}
                uni00B7: {bitmap: ["#"]}
                """),
            (("periodcentered", ["##"], 2, None),),
        ),
    ]
    hand += [
        Case(
            "rules-later-metadata",
            "a later glyph file's `metadata` is the font's: its `pixel_size`, 40 where the earlier file's is 50, sizes every advance",
            textwrap.dedent("""\
                metadata:
                  font_name: Fixture
                  version: 2.010
                  units_per_em: 440
                  pixel_size: 40
                  ascender: 440
                  descender: -120
                  cap_height: 320
                  x_height: 240
                glyphs:
                  a: {bitmap: ["###"]}
                  b: {advance_width: 3}
                """),
            (("qsPea", SIX, 0, None),),
            (("qsPea", 0xE650),),
        ),
    ]
    departing = [
        Case(
            "departs-null-metadata",
            "a later glyph file's null `metadata` leaves the earlier file's the font's, as the compile merges it",
            'metadata:\nglyphs:\n  a: {bitmap: ["###"]}\n',
            departs="font_intent.load_sources takes the null metadata for the font's, and font_intent.senior then raises KeyError for want of a pixel_size",
        ),
        Case(
            "departs-proportional-name-unmapped",
            "a glyph whose own name is still proportional (`w.prop`, of the key `w.prop.prop`) is mapped at no code point, as the compile maps none, though the glyph-name map names it",
            _glyphs("""\
                w.prop.prop: {bitmap: ["###"]}
                w.prop: {bitmap: ["#"]}
                """),
            names=GLYPH_NAMES + "w.prop: 0xF010\n",
            departs="font_intent.senior maps U+F010 to w.prop",
        ),
        Case(
            "departs-proportional-rune-name",
            "a rune record the request names `a.prop` makes the glyph `a`, at U+0061, as the compile files the record under its name and names the glyph by its proportional name",
            None,
            (("a.prop", ["#"], 0, None),),
            departs="font_intent.senior makes the glyph a.prop, which it maps at no code point",
        ),
        Case(
            "departs-proportional-rune-names-over-glyph-files",
            "rune records take their proportional names in place of the rune and glyph-file records of the plain names, `d.prop.alt` leaves out the glyph-file record its name less a `.prop` names and stands where the glyph-file record `d.alt.prop` stood, before `g.alt` at the one code point both names map to, a composite names its base by the glyph-file key the rune record replaces, and `space.prop` is the font's `space`",
            _glyphs("""\
                b: {bitmap: ["#"]}
                d.alt.prop: {bitmap: ["#"]}
                d.prop.alt.prop: {bitmap: ["#"]}
                uni00F0: {base: d.alt.prop}
                g: {bitmap: ["##"]}
                g.alt: {bitmap: ["##"]}
                """),
            (
                ("a.prop", ["###"], 0, None),
                ("b.prop", ["##"], 0, None),
                ("c", ["#"], 0, None),
                ("c.prop", ["####"], 0, None),
                ("e.prop", ["##"], 0, None),
                ("e", ["#"], 0, None),
                ("d.prop.alt", ["#####"], 0, None),
                ("space.prop", [], 0, 5),
            ),
            names=GLYPH_NAMES + "d.alt: 0xF020\ng.alt: 0xF020\n",
            departs="font_intent.senior keeps every rune record under the name the request gives it, beside the glyph-file records of the plain names",
        ),
        Case(
            "departs-proportional-rune-names-in-merged-order",
            "of two rune records that name one glyph the first in the request is the font's, as the second is keyed as a glyph-file record and stands in its place, before the first",
            _glyphs("""\
                a.b.prop.c: {bitmap: ["#"]}
                """),
            (
                ("a.prop.b.c", ["##"], 0, None),
                ("a.b.prop.c", ["####"], 0, None),
            ),
            names=GLYPH_NAMES + "a.b.c: 0xF020\n",
            departs="font_intent.senior keeps both rune records under the names the request gives them, beside the glyph-file record",
        ),
    ]
    stores = [
        Case(
            f"store-{_slug(label)}",
            f"engine/test_font_intent.py's store {label!r}",
            textwrap.dedent(text),
            tuple(runes),
            tuple(codepoints.items()),
        )
        for label, (text, runes, codepoints) in STORES.items()
    ]
    refused = [
        Case(
            f"refused-{name}",
            f"refused: {what}",
            f'glyphs:\n  a: {{bitmap: ["#"]}}\n{record}',
        )
        for name, record, what in REFUSED_RECORDS
    ]
    refused += [
        Case(
            "refused-rune-advance",
            "refused: a rune record's advance is a float, and the refusal names the glyph chain",
            'glyphs:\n  a: {bitmap: ["#"]}\n',
            (("qsPea", SIX, 0, 6.0),),
        ),
        Case(
            "refused-document-list",
            "refused: a glyph file's document is a list",
            "- glyphs\n",
        ),
        Case(
            "refused-document-key",
            "refused: a glyph file's document holds a key no glyph file carries",
            'glyphs:\n  a: {bitmap: ["#"]}\nfeatures: {}\n',
        ),
        Case(
            "refused-names-list",
            "refused: the glyph-name map is a list",
            'glyphs:\n  a: {bitmap: ["#"]}\n',
            names="- space\n",
        ),
    ]
    return hand + stores + refused + departing


def golden(case: Case) -> tuple[str, str]:
    """A case's golden, its file's suffix and its text: the Python's intent, or its refusal. A case that departs from the Python has none here."""
    assert case.departs is None, f"{case.name}'s golden is the crate's"
    with tempfile.TemporaryDirectory(prefix="ams-intent-fixture-") as scratch:
        root = Path(scratch).resolve() / "checkout"
        sources = case.checkout(root)
        try:
            document = sources.python().document()
        except font_intent.FontSourceError as refused:
            return "refused", str(refused).replace(str(root), ROOT_MARK) + "\n"
    return "json", json.dumps(document, indent=2) + "\n"


def write_all(fixtures_root: Path, golden_root: Path) -> None:
    """Write `cases.json` under `fixtures_root` and every golden under `golden_root`."""
    fixtures_root.mkdir(parents=True, exist_ok=True)
    golden_root.mkdir(parents=True, exist_ok=True)
    held = cases()
    names = [case.name for case in held]
    assert len(names) == len(set(names)), "two cases share a name"
    document = {
        "source": SOURCE,
        "glyph_files": ["glyph_data/metadata.yaml", "glyph_data/store.yaml"],
        "glyph_names": GLYPH_NAMES,
        "metadata": METADATA,
        "cases": [case.document() for case in held],
    }
    (fixtures_root / CASES).write_text(json.dumps(document, indent=2) + "\n")
    for case in held:
        if case.departs is None:
            suffix, text = golden(case)
            (golden_root / f"{case.name}.{suffix}").write_text(text)


def crate_goldens() -> set[str]:
    """The goldens this writer neither writes nor checks: those of the cases that depart from the Python."""
    return {f"{case.name}.{suffix}" for case in cases() if case.departs for suffix in ("json", "refused")}


def differences(left: Path, right: Path) -> list[str]:
    """The files under either root that the other lacks or holds otherwise."""
    names = {path.relative_to(left) for path in left.rglob("*") if path.is_file()} | {
        path.relative_to(right) for path in right.rglob("*") if path.is_file()
    }
    return sorted(
        str(name)
        for name in names
        if not (left / name).is_file()
        or not (right / name).is_file()
        or (left / name).read_bytes() != (right / name).read_bytes()
    )


def check() -> list[str]:
    """The files `write_all` writes that differ from the checked-in ones, the goldens' prefixed `golden/`."""
    with tempfile.TemporaryDirectory(prefix="ams-intent-check-") as scratch:
        fixtures_root, golden_root = (
            Path(scratch) / "fixtures",
            Path(scratch) / "golden",
        )
        write_all(fixtures_root, golden_root)
        return differences(fixtures_root, FIXTURES) + [
            f"golden/{name}" for name in differences(golden_root, GOLDEN) if name not in crate_goldens()
        ]


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check",
        action="store_true",
        help="write into a scratch directory and compare",
    )
    args = parser.parse_args(argv)
    if args.check:
        found = check()
        for name in found:
            print(f"differs: {name}")
        sys.exit(1 if found else 0)
    if FIXTURES.exists():
        shutil.rmtree(FIXTURES)
    write_all(FIXTURES, GOLDEN)
    named = {f"{case.name}.{suffix}" for case in cases() for suffix in ("json", "refused")}
    for path in GOLDEN.iterdir():
        if path.name not in named:
            path.unlink()
    for case in cases():
        if case.departs and not any(
            (GOLDEN / f"{case.name}.{suffix}").exists() for suffix in ("json", "refused")
        ):
            print(
                f"{case.name}: its golden is the crate's; write it with AMS_BLESS_GOLDEN=1 cargo test --test intent"
            )


if __name__ == "__main__":
    main()
