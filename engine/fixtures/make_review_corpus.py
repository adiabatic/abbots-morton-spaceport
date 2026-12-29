"""Write the inputs of the review corpus build's golden test (`engine/test_review_corpus.py`), a snapshot and a build whose only table is the same one for every combination of the stylistic sets, so the table diff finds no change, and whose fonts and kern tables differ. `write_inputs(out)` writes them under `out` when a test runs (`golden_inputs` there):

- `snapshot/`: `Senior-Regular.otf`, a font of five letters and three copies with four cursive lookups at heights 0, 5, 6 and 8, one of them an extension lookup; `kern.tsv.gz`, a kern table of three pairs gzipped with no name and a zero time in its header; the table for every combination as a snapshot holds it, its settlement and join tables gzipped alike, its rules' certificates, which have no text, and its windows output in `windows/`; and `snapshot.json`, the record `snapshot.load` checks, its files' content and its digest as `engine/test_review_snapshot.py` computes them apart from the sweep binary (`content`, `record_digest`).
- `new/`: `Senior-Regular.otf`, the same font with ·C (`qsC`) a pixel taller and a lookup that moves ·A's and ·B's cursive anchors, which the junction classifier refuses; `kern.tsv`, the kern table with one value moved, one pair gone, one added, and one between two glyphs outside Quikscript; `kern-inventory.json`, whose pairs are that table's rows, the first with a witness; and the table for every combination, which `make_snapshot.write_table` writes.
- `static/`: two app files, one in a subdirectory, and a dot file the copy leaves out, and no `index.html`, so the build writes its placeholder.

`review-corpus/` beside this file holds what is checked in: `outlines/`, fonts of a few hand-written charstrings with a local and a global subroutine, which the font compile never writes and the facts refuse (`engine/test_shaper.py`): the shapes (`SHAPES`), and one font a construct an outline reader may refuse (`REFUSED`); and `golden/`, the corpus `build.build_table_diff` writes of the inputs, in the form `engine/test_review_corpus.py` holds a build to (`golden_corpus` there).

Run it from the repository root, after a change to the outline fonts, with `uv run python -m engine.fixtures.make_review_corpus`, which writes `outlines/` again. With `--golden` it writes the golden corpus again as well, through the sweep binary, for a change to the inputs or to what the build writes: read the corpus's diff against that change. `engine/test_fixture_writers.py` holds `outlines/` to what it writes.
"""

from __future__ import annotations

import argparse
import gzip
import json
import shutil
import struct
import tempfile
from pathlib import Path

from fontTools.feaLib.builder import addOpenTypeFeaturesFromString
from fontTools.fontBuilder import FontBuilder
from fontTools.pens.t2CharStringPen import T2CharStringPen

from engine.fixtures import make_snapshot
from engine.pipeline import table
from engine.review import snapshot
from engine.test_review_snapshot import content, record_digest

OUT = Path(__file__).resolve().parent / "review-corpus"
UPEM = 1000
ADVANCE = 500
# The fonts' `head` creation and modification times, in seconds since 1904: the start of 2026.
EPOCH = 3_849_984_000
HEADER = "# kern table\nleading\tleading_side\tfollowing\tfollowing_side\tby\trecord\tconfigs\tmixed\n"
OLD_KERN = [
    ("qsPea", "qsPea", "qsTea", "qsTea", -1, "glyph_data/runes/qsPea.yaml:kern[0]", "default,ss03", ""),
    ("qsTea", "qsTea", "qsPea", "qsPea", 2, "", "default,ss03,ss04,ss05,ss03+ss05,ss07", ""),
    ("qsDay", "qsDay", "qsDay", "qsDay", 0, "", "default", ""),
]
NEW_KERN = [
    ("qsPea", "qsPea", "qsTea", "qsTea", -2, "glyph_data/runes/qsPea.yaml:kern[0]", "default,ss03", ""),
    ("qsDay", "qsDay", "qsKey", "qsKey", 1, "glyph_data/runes/qsDay.yaml:kern[2]", "ss04", ""),
    ("exclam", "exclam", "exclam", "exclam", 1, "", "default,ss03,ss04,ss05,ss03+ss05,ss07,ss10", ""),
]
# Glyph name, code point and drawing: a rectangle's corners, or none.
LETTERS = (
    ("qsA", 0xE650, (50, 0, 150, 250)),
    ("qsB", 0xE651, (50, 0, 250, 250)),
    ("qsC", 0xE652, (50, 0, 300, 250)),
    ("qsD", 0xE653, (50, 0, 350, 250)),
    ("qsZ", 0xE654, (50, 0, 400, 250)),
)
# Each copy, the letter it copies, its drawing and its advance.
COPIES = (
    ("qsB.alt", (50, 0, 250, 250), ADVANCE),
    ("qsC.alt", (50, 0, 250, 300), ADVANCE),
    ("qsD.alt", (50, 0, 350, 250), ADVANCE + 50),
)


def _charstring(box, advance: int):
    pen = T2CharStringPen(advance, None)
    if box is not None:
        left, bottom, right, top = box
        pen.moveTo((left, bottom))
        pen.lineTo((right, bottom))
        pen.lineTo((right, top))
        pen.lineTo((left, top))
        pen.closePath()
    return pen.getCharString()


def _cursive(name: str, glyphs: str, y: int, extension: bool = False) -> str:
    use = " useExtension" if extension else ""
    rules = "\n".join(
        f"    pos cursive {glyph} <anchor 0 {y}> <anchor {ADVANCE} {y}>;" for glyph in glyphs.split()
    )
    return f"lookup {name}{use} {{\n{rules}\n}} {name};\n"


FOUR = (
    _cursive("y0", "qsA qsZ", 0)
    + _cursive("y5", "qsB qsZ", 250, extension=True)
    + _cursive("y6", "qsC qsZ", 300)
    + _cursive("y8", "qsZ", 400)
)
FEATURE = "feature curs {\n    lookup y0;\n    lookup y5;\n    lookup y6;\n    lookup y8;\n} curs;\n"
# The font has a GSUB table too.
SS01 = "feature ss01 {\n    sub qsB by qsB.alt;\n} ss01;\n"
# The `calt` of `write_font`'s `breaking` font.
BREAKING = "lookup alternates {\n    sub qsB by qsB.alt;\n    sub qsC by qsC.alt;\n    sub qsD by qsD.alt;\n} alternates;\nfeature calt {\n    sub qsA [qsB qsC qsD]' lookup alternates;\n} calt;\n"
MOVED = "lookup moved {\n    pos cursive qsA <anchor 0 250> <anchor 500 250>;\n    pos cursive qsB <anchor 0 300> <anchor NULL>;\n} moved;\n"


def _save(builder: FontBuilder, path: Path) -> None:
    """Save the font with its `head` times fixed, so the fixtures are the same bytes each time they are written."""
    head = builder.font["head"]
    head.created = head.modified = EPOCH  # pyright: ignore[reportAttributeAccessIssue]
    builder.font.recalcTimestamp = False
    builder.save(str(path))


def write_font(path: Path, taller: bool, breaking: bool = False) -> None:
    """Write the snapshot's font at `path`, or with `taller` the new build's. With `breaking` it has a `calt` as well that turns ·B, ·C and ·D after ·A into their copies (`BREAKING`), for the pins of `engine/sweep-blood/fixtures/runs/checks/`."""
    letters = [
        (name, point, (50, 0, 300, 300) if taller and name == "qsC" else box) for name, point, box in LETTERS
    ]
    order = [".notdef", *(name for name, _, _ in letters), *(copy for copy, _, _ in COPIES)]
    charstrings = {".notdef": _charstring(None, ADVANCE)}
    metrics = {".notdef": (ADVANCE, 0)}
    for name, _, box in letters:
        charstrings[name] = _charstring(box, ADVANCE)
        metrics[name] = (ADVANCE, box[0])
    for copy, box, advance in COPIES:
        charstrings[copy] = _charstring(box, advance)
        metrics[copy] = (advance, box[0])
    builder = FontBuilder(UPEM, isTTF=False)
    builder.setupGlyphOrder(order)
    builder.setupCharacterMap({point: name for name, point, _ in letters})
    builder.setupCFF("PinFixture", {"FullName": "Pin Fixture"}, charstrings, {})
    builder.setupHorizontalMetrics(metrics)
    builder.setupHorizontalHeader(ascent=800, descent=-200)
    builder.setupNameTable({"familyName": "Pin Fixture", "styleName": "Regular"})
    builder.setupOS2()
    builder.setupPost()
    fea = FOUR + FEATURE + SS01
    if taller:
        fea = FOUR + MOVED + FEATURE.replace("lookup y8;", "lookup moved;") + SS01
    if breaking:
        fea += BREAKING
    addOpenTypeFeaturesFromString(builder.font, fea)
    _save(builder, path)


def _table(rows) -> str:
    return HEADER + "".join("\t".join(map(str, row)) + "\n" for row in rows)


# The shapes font's glyphs, each a Type 2 program: a contour closed by an explicit line back to its start, a lone `moveTo` before a contour and one at the end, a line of no length, lines with no `moveTo` before them, lines and curves of every operator the compile's specializer writes, a hinted glyph and one drawn through a local and a global subroutine.
SHAPES = {
    "closed": [
        50,
        0,
        "rmoveto",
        100,
        0,
        "rlineto",
        0,
        100,
        "rlineto",
        -100,
        0,
        "rlineto",
        0,
        -100,
        "rlineto",
        "endchar",
    ],
    "lone": [100, 100, "rmoveto", 50, 0, "rmoveto", 50, 0, "rlineto", 0, 50, "rlineto", "endchar"],
    "trailing": [0, 0, "rmoveto", 100, 0, "rlineto", 0, 100, "rlineto", 10, 10, "rmoveto", "endchar"],
    "zero": [0, 0, "rmoveto", 100, 0, "rlineto", 0, 0, "rlineto", 0, 100, "rlineto", "endchar"],
    "nomove": [100, 0, "rlineto", 0, 100, "rlineto", "endchar"],
    "lines": [
        0,
        0,
        "rmoveto",
        100,
        50,
        -100,
        "hlineto",
        50,
        30,
        "vlineto",
        10,
        10,
        20,
        20,
        "rlineto",
        "endchar",
    ],
    "curves": [
        *(0, 0, "rmoveto"),
        *(10, 20, 30, 40, 50, 60, "rrcurveto"),
        *(5, 10, 20, 30, 40, "hhcurveto"),
        *(5, 10, 20, 30, 40, "vvcurveto"),
        *(10, 20, 30, 40, 50, "hvcurveto"),
        *(10, 20, 30, 40, "vhcurveto"),
        *(10, 20, 30, 40, 50, 60, 70, 80, "rcurveline"),
        *(10, 20, 10, 20, 30, 40, 50, 60, "rlinecurve"),
        "endchar",
    ],
    "hinted": [
        10,
        20,
        "hstem",
        30,
        40,
        "vstem",
        "hintmask",
        b"\xc0",
        0,
        0,
        "rmoveto",
        50,
        0,
        "rlineto",
        "hintmask",
        b"\x80",
        0,
        50,
        "rlineto",
        "endchar",
    ],
    "subrs": [0, 0, "rmoveto", -107, "callsubr", -107, "callgsubr", "endchar"],
}
# One font a refusal, each with one glyph: a fixed-point operand whose point is whole, one whose point is not, a flex, and an accented character.
REFUSED = {
    "fixed-whole": [0, 0, "rmoveto", 50.0, 0, "rlineto", 0, 50, "rlineto", "endchar"],
    "fixed-fraction": [0, 0, "rmoveto", 50.5, 0, "rlineto", 0, 50, "rlineto", "endchar"],
    "flex": [0, 0, "rmoveto", 10, 10, 10, 10, 10, 10, 10, 10, 10, 10, 10, 10, 50, "flex", "endchar"],
    "seac": [0, 0, 65, 66, "endchar"],
}


def _program_font(path: Path, programs: dict) -> None:
    """A CFF font of `.notdef` and one glyph a program, with a local and a global subroutine that each draw a line. A `float` in a program is written as a fixed-point operand, which fontTools' own compiler writes as an integer where it is whole, and which fontTools reads back as a `float` either way."""
    from fontTools.cffLib import GlobalSubrsIndex, SubrsIndex
    from fontTools.misc.psCharStrings import T2CharString

    def encode_fixed(f, pack=struct.pack):
        return b"\xff" + pack(">l", round(f * 65536))

    class FixedT2CharString(T2CharString):
        def getFixedEncoder(self):
            return encode_fixed

    order = [".notdef", *programs]
    builder = FontBuilder(UPEM, isTTF=False)
    builder.setupGlyphOrder(order)
    builder.setupCharacterMap({})
    blank = {name: _charstring(None, ADVANCE) for name in order}
    builder.setupCFF("OutlineFixture", {"FullName": "Outline Fixture"}, blank, {})
    cff = builder.font["CFF "].cff
    top = cff.topDictIndex[0]
    private = top.Private
    private.Subrs = SubrsIndex()
    private.Subrs.append(T2CharString(program=[100, 0, "rlineto", "return"], private=private))
    cff.GlobalSubrs = GlobalSubrsIndex()
    cff.GlobalSubrs.append(T2CharString(program=[0, 100, "rlineto", "return"], private=private))
    top.GlobalSubrs = cff.GlobalSubrs
    for name, program in programs.items():
        top.CharStrings[name] = FixedT2CharString(
            program=program, private=private, globalSubrs=cff.GlobalSubrs
        )
    builder.setupHorizontalMetrics({name: (ADVANCE, 0) for name in order})
    builder.setupHorizontalHeader(ascent=800, descent=-200)
    builder.setupNameTable({"familyName": "Outline Fixture", "styleName": "Regular"})
    builder.setupOS2()
    builder.setupPost()
    _save(builder, path)


def write_outlines(directory: Path) -> None:
    """Write the fonts of hand-written charstrings into `directory`, which it empties first: the shapes font, and one font a refusal."""
    shutil.rmtree(directory, ignore_errors=True)
    directory.mkdir(parents=True)
    _program_font(directory / "shapes.otf", SHAPES)
    for name, program in REFUSED.items():
        _program_font(directory / f"{name}.otf", {name: program})


def write_golden() -> None:
    """Write `golden/`, the manifest and the shards the build makes of the inputs beside it."""
    from engine.test_review_corpus import golden_corpus, golden_inputs

    with tempfile.TemporaryDirectory(prefix="ams-review-corpus-golden-") as scratch:
        out = golden_corpus(golden_inputs(Path(scratch).resolve()))
        shutil.rmtree(OUT / "golden", ignore_errors=True)
        shutil.copytree(out / "units", OUT / "golden" / "units")
        shutil.copyfile(out / "manifest.json", OUT / "golden" / "manifest.json")


def _pack(path: Path, data: bytes) -> None:
    with open(path, "wb") as raw:
        with gzip.GzipFile(filename="", mode="wb", fileobj=raw, compresslevel=9, mtime=0) as packed:
            packed.write(data)


def _write_every_set(out: Path) -> dict:
    """Write the table for every combination of the stylistic sets into the build under `out` and, as a take lays it out, into the snapshot, and return the head of its windows rows."""
    build, held, name = out / "new", out / "snapshot", table.TABLE
    make_snapshot.write_table(build, after=False)
    settlement = table.settlement_path(build).read_bytes()
    rules = [line for line in settlement.splitlines()[2:] if line]
    for kind in ("settlement", "joins"):
        _pack(held / f"{kind}-{name}.tsv.gz", (build / f"{kind}-{name}.tsv").read_bytes())
    certificates = "".join(f'{{"rule":{rule},"text":null,"under":null}}\n' for rule in range(len(rules)))
    _pack(held / f"certificates-{name}.ndjson.gz", certificates.encode())
    (held / snapshot.WINDOWS_DIR).mkdir()
    for path in build.glob(f"windows-{name}.*"):
        shutil.copyfile(path, held / snapshot.WINDOWS_DIR / path.name)
    return json.loads(table.windows_head_path(build).read_text(encoding="utf-8"))


def write_inputs(out: Path) -> Path:
    """Write every input of the build under `out`, which holds none of them yet, and return `out`."""
    for directory in ("snapshot", "new", "static/sub"):
        (out / directory).mkdir(parents=True)
    write_font(out / "snapshot" / snapshot.FONT_NAME, taller=False)
    write_font(out / "new" / snapshot.FONT_NAME, taller=True)
    _pack(out / "snapshot" / snapshot.KERN_NAME, _table(OLD_KERN).encode())
    head = _write_every_set(out)
    (out / "new" / "kern.tsv").write_text(_table(NEW_KERN), encoding="utf-8")
    sides = ["qsPea", "qsTea", "qsDay", "qsKey", "exclam"]
    inventory = {
        "sides": [{"name": side} for side in sides],
        "pairs": [
            {"lead": 0, "follow": 1, "witness": 0},
            {"lead": 2, "follow": 3, "witness": None},
            {"lead": 4, "follow": 4, "witness": None},
        ],
        "texts": [{"cp": [0xE650, 0xE652, 0xE650], "config": 0, "glyphs": [0, 1]}],
        "configs": ["default"],
        "glyphs": [{"name": "qsA"}, {"name": "qsC"}],
    }
    (out / "new" / "kern-inventory.json").write_text(json.dumps(inventory, indent=1) + "\n", encoding="utf-8")
    (out / "static" / "app.js").write_text("// the app\n", encoding="utf-8")
    (out / "static" / "sub" / "style.css").write_text("/* a style */\n", encoding="utf-8")
    (out / "static" / ".hidden").write_text("left out\n", encoding="utf-8")
    files = {}
    tables = [f"{name}-{table.TABLE}.tsv.gz" for name in ("settlement", "joins")]
    certificates = f"certificates-{table.TABLE}.ndjson.gz"
    for name in (snapshot.FONT_NAME, snapshot.KERN_NAME, *tables, certificates):
        digest, length = content(out / "snapshot" / name)
        files[name] = {"sha256": digest, "bytes": length}
    record = {
        "format": snapshot.SNAPSHOT_FORMAT,
        "digest": None,
        "taken_at": "2026-12-01T00:00:00Z",
        "python": "3.15.2",
        "tables_stamp": head["stamps"]["inputs"],
        "source": "engine/out/build",
        "files": files,
        "windows": {table.TABLE: {"table_digest": head["stamps"]["table_digest"]}},
    }
    record["digest"] = record_digest(record)
    (out / "snapshot" / snapshot.RECORD_NAME).write_text(
        json.dumps(record, indent=1) + "\n", encoding="utf-8"
    )
    snapshot.load(out / "snapshot")
    return out


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Write the outline fonts of the review corpus fixtures.")
    parser.add_argument("--golden", action="store_true", help="write the golden corpus again too")
    args = parser.parse_args(argv)
    write_outlines(OUT / "outlines")
    if args.golden:
        write_golden()


if __name__ == "__main__":
    main()
