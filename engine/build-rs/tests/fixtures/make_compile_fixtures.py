"""Write the font compile's command-line cases and their goldens (`engine/build-rs/tests/compile.rs`): each case's request, the crate's fonts as golden bytes, and what the fontTools build of the same inputs holds as fontTools reads it, which the command-line test holds the crate's fonts to through read-fonts.

The inputs, under `fixtures/compile/`: `glyph_data/`, a small glyph-file store (metadata with a copyright year and a sample text Mac Roman cannot encode; a letter with a mark anchor, a spacing accent whose bitmap a combining mark aliases with an adjustment for that letter, their composite, a letter past U+FFFF, `space`, a Latin kern rule and a `kern_groups` block), and `postscript_glyph_names.yaml`, its glyph-name map; and `RUNES`, the rune records below, a ligature, a stance, a Deep letter, the namer dot's two glyphs and a variation glyph among them. The cases (`CASES`), each Regular and Bold:

- `runes`: Senior of the rune records alone, named by `compile_font.METADATA`, with no layout tables.
- `full`: Senior of the rune records and the glyph files, with a variation sequence and no layout tables.
- `junior`: Junior of the glyph files and Junior's records of the same drawings (`<name>.prop` and the plain Mono drawing), with the layout tables of the fontTools build's Junior Regular, which is kept as `fixtures/compile/junior-layout.otf`.

The fontTools build of each case is `font_assembly.build_font` over the same records, keyed as `compile_font._glyph_data` and `build_family._glyph_data` key them, with the fixture's glyph-name map in place of the checkout's; it is held to the crate's fonts through the parity harness's `compare` (`engine/tools/compile_parity.py`), which must find only the differences the compiler intends. The goldens, under `golden/compile/`: `<case>-<Style>.otf`, the crate's fonts; and `<case>.json`, each style's glyph order, each glyph's advance, left side bearing and contours, the cmap and its variation sequences, the name records, and the fields of `head`, `hhea`, `OS/2` and `post` and the CFF's names and DICT values the command-line test reads back, as fontTools reads the fontTools build.

Run it from the repository root: `uv run python engine/build-rs/tests/fixtures/make_compile_fixtures.py` writes the cases, the layout font and the goldens, building the crate first; `--check` writes them to a scratch directory and exits 1 when any differs from the checked-in files. `engine/test_compile_parity.py` runs the check; the compiler's cutover deletes this writer with that test and the parity harness, and keeps the goldens as the crate's own.
"""

from __future__ import annotations

import argparse
import json
import logging
import shutil
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import Any, cast
from unittest import mock

HERE = Path(__file__).resolve().parent
CRATE = HERE.parents[1]
ROOT = HERE.parents[3]
sys.path.insert(0, str(ROOT))

from engine.pipeline import compile_font, font_assembly  # noqa: E402
from engine.pipeline.glyph_records import CompiledGlyphSet, compile_glyph_records  # noqa: E402
from engine.pipeline.model import GlyphRecord  # noqa: E402
from engine.tools import compile_parity  # noqa: E402

INPUTS = HERE / "compile"
GOLDEN = CRATE / "tests" / "golden" / "compile"
LAYOUT_FONT = INPUTS / "junior-layout.otf"
SIX = ("#  ", "#  ", "#  ", "###", "  #", "  #")
NINE = ("###", "# #", "# #", "###", "  #", "  #", "  #", "  #", "  #")
# The rune records: the drawings the glyph chain would mint, with a ligature, a stance, a Deep letter set three pixels down, an advance-only glyph and the namer dot's two glyphs.
RUNES = (
    ("qsPea", SIX, 0, None),
    ("qsTea", ("###", " # ", " # ", " # ", " # ", " # "), 0, None),
    ("qsTea.half", ("## ", " # ", " # ", " # ", " # ", " # "), 0, None),
    ("qsTea_qsOy", ("####", " # #", " # #", " # #", " ###", " #  "), 0, None),
    ("qsOy", NINE, -3, None),
    ("qsPea.wide", (), 0, 4),
    ("periodcentered", ("#",), 3, None),
    ("periodcentered.lowered", ("#",), 2, None),
)
SEQUENCES = {0xFE01: {0xE652: "qsTea.half"}}
CASES = ("runes", "full", "junior")
STYLES = (("Regular", False), ("Bold", True))


def _records() -> dict[int, GlyphRecord]:
    return {
        index: GlyphRecord(name=name, bitmap=tuple(rows), y_offset=y_offset, advance_width=advance)
        for index, (name, rows, y_offset, advance) in enumerate(RUNES)
    }


def _junior_records() -> dict[str, dict[str, Any]]:
    """Junior's records of the rune drawings, keyed as `build_family.family_glyphs` keys them: each letter's Mono drawing under its name and its Junior drawing as `<name>.prop`."""
    records: dict[str, dict[str, Any]] = {}
    for name, rows, y_offset, advance in RUNES:
        if not rows or not name.startswith("qs") or "_" in name:
            continue
        record: dict[str, Any] = {"bitmap": list(rows)}
        if y_offset:
            record["y_offset"] = y_offset
        if advance is not None:
            record["advance_width"] = advance
        records[f"{name}.prop"] = record
        if "." not in name and len(rows[0]) == 3:
            records[name] = {
                "bitmap": [row + "  " for row in rows],
                **({"y_offset": y_offset} if y_offset else {}),
            }
    return records


@contextmanager
def _fixture_names():
    """The fixture's glyph-name map in place of the checkout's."""
    names = font_assembly.yaml.safe_load((INPUTS / "postscript_glyph_names.yaml").read_text())
    with mock.patch.object(font_assembly, "load_postscript_glyph_names", lambda: dict(names)):
        yield


def _sources() -> compile_font.FontSources:
    with _fixture_names():
        return compile_font.load_font_sources(INPUTS)


def _relative(path: Path) -> str:
    return str(path.relative_to(CRATE))


def requests(out: Path) -> dict[str, dict[str, Any]]:
    """Each case's request, its paths relative to the crate's directory, with its fonts written under `out`."""
    glyph_files, names = compile_parity.font_data(INPUTS)
    found = {}
    for case in CASES:
        if case == "junior":
            glyphs = [
                {
                    "name": key,
                    "bitmap": record["bitmap"],
                    "y_offset": record.get("y_offset", 0),
                    "advance_width": record.get("advance_width"),
                }
                for key, record in _junior_records().items()
            ]
        else:
            glyphs = compile_parity.glyph_entries(_records().values())
        request = compile_parity.request_document(
            "junior" if case == "junior" else "senior",
            glyphs,
            variation_sequences=None if case == "runes" else SEQUENCES,
            glyph_files=None if case == "runes" else glyph_files,
            glyph_names=names,
            layout=LAYOUT_FONT if case == "junior" else None,
            regular=out / f"{case}-Regular.otf",
            bold=out / f"{case}-Bold.otf",
        )
        request["glyph_files"] = (
            None if case == "runes" else [_relative(Path(path)) for path in request["glyph_files"]]
        )
        request["glyph_names"] = _relative(Path(request["glyph_names"]))
        if request["layout"] is not None:
            request["layout"]["copy"] = _relative(Path(request["layout"]["copy"]))
        request["outputs"] = {style: _relative(Path(path)) for style, path in request["outputs"].items()}
        found[case] = request
    return found


def fonttools_build(case: str, out: Path) -> dict[str, Path]:
    """The fontTools build of a case's Regular and Bold under `out`."""
    sources = None if case == "runes" else _sources()
    paths = {}
    with _fixture_names():
        if case == "junior":
            assert sources is not None
            glyph_data: Any = {
                "metadata": dict(sources.metadata),
                "glyphs": {**sources.glyphs, **_junior_records()},
                "kerning": dict(sources.kerning),
            }
            compiled = CompiledGlyphSet(compile_glyph_records(glyph_data, "junior"))
            build = {"variant": "junior", "compiled": compiled}
        else:
            glyph_data = compile_font._glyph_data(_records(), sources)
            compiled = CompiledGlyphSet(compile_glyph_records(glyph_data, "senior"))
            build = {
                "variant": "senior",
                "compiled": compiled,
                "senior_otl": font_assembly.CompiledSeniorOTL({}, 0),
            }
        for style, bold in STYLES:
            font = font_assembly.build_font(glyph_data, bold=bold, **build)
            try:
                compile_font.add_variation_sequences(font, None if case == "runes" else SEQUENCES)
                paths[style] = out / f"fonttools-{case}-{style}.otf"
                paths[style].write_bytes(compile_font._saved(font))
            finally:
                font.close()
    return paths


def content(path: Path) -> dict[str, Any]:
    """What the command-line test reads back of a font, as fontTools reads it."""
    from fontTools.pens.recordingPen import RecordingPen
    from fontTools.ttLib import TTFont

    with TTFont(str(path)) as font:
        glyph_set = font.getGlyphSet()
        glyphs = {}
        for name in font.getGlyphOrder():
            pen = RecordingPen()
            glyph_set[name].draw(pen)
            contours: list[list[list[int]]] = []
            for operator, points in pen.value:
                if operator == "moveTo":
                    contours.append([list(points[0])])
                elif operator == "lineTo":
                    contours[-1].append(list(points[0]))
                elif operator != "closePath":
                    raise ValueError(f"{path}: {name} draws {operator}")
            advance, lsb = font["hmtx"][name]
            glyphs[name] = {"advance": advance, "lsb": lsb, "contours": contours}
        cmap = {f"{code:X}": name for code, name in sorted((font.getBestCmap() or {}).items())}
        uvs = [
            [selector, base, name]
            for table in font["cmap"].tables
            if table.format == 14
            for selector, pairs in sorted(table.uvsDict.items())
            for base, name in sorted(pairs)
        ]
        names = sorted(
            [record.platformID, record.platEncID, record.langID, record.nameID, record.toUnicode()]
            for record in font["name"].names
        )
        head, hhea, os2, post = (cast(Any, font[tag]) for tag in ("head", "hhea", "OS/2", "post"))
        top = font["CFF "].cff.topDictIndex[0]
        return {
            "glyph_order": font.getGlyphOrder(),
            "glyphs": glyphs,
            "cmap": cmap,
            "uvs": uvs,
            "names": names,
            "head": {
                key: getattr(head, key)
                for key in (
                    "unitsPerEm",
                    "xMin",
                    "yMin",
                    "xMax",
                    "yMax",
                    "macStyle",
                    "flags",
                    "lowestRecPPEM",
                )
            }
            | {"fontRevision": round(head.fontRevision * 65536)},
            "hhea": {
                key: getattr(hhea, key)
                for key in (
                    "ascent",
                    "descent",
                    "lineGap",
                    "advanceWidthMax",
                    "minLeftSideBearing",
                    "minRightSideBearing",
                    "xMaxExtent",
                    "numberOfHMetrics",
                )
            },
            "os2": {
                key: getattr(os2, key)
                for key in (
                    "version",
                    "xAvgCharWidth",
                    "usWeightClass",
                    "fsType",
                    "fsSelection",
                    "ulUnicodeRange1",
                    "ulUnicodeRange2",
                    "ulUnicodeRange3",
                    "ulUnicodeRange4",
                    "usFirstCharIndex",
                    "usLastCharIndex",
                    "sTypoAscender",
                    "sTypoDescender",
                    "sTypoLineGap",
                    "usWinAscent",
                    "usWinDescent",
                    "sxHeight",
                    "sCapHeight",
                    "usDefaultChar",
                    "usBreakChar",
                    "usMaxContext",
                )
            },
            "post": {
                key: getattr(post, key) for key in ("isFixedPitch", "underlinePosition", "underlineThickness")
            },
            "cff": {
                "font_name": font["CFF "].cff.fontNames[0],
                "full_name": top.FullName,
                "family_name": top.FamilyName,
                "font_bbox": list(top.FontBBox),
            },
        }


def write(out: Path) -> list[str]:
    """Write the cases, the layout font and the goldens under `out` (the crate's directory when writing them in place); return the differences the comparison finds beyond the intended ones."""
    inputs, golden = out / INPUTS.relative_to(CRATE), out / GOLDEN.relative_to(CRATE)
    inputs.mkdir(parents=True, exist_ok=True)
    golden.mkdir(parents=True, exist_ok=True)
    problems: list[str] = []
    with tempfile.TemporaryDirectory() as scratch_name:
        scratch = Path(scratch_name)
        references = {case: fonttools_build(case, scratch) for case in CASES}
        shutil.copyfile(references["junior"]["Regular"], inputs / LAYOUT_FONT.name)
        cases = requests(GOLDEN)
        (inputs / "cases.json").write_text(json.dumps(cases, indent=1) + "\n")
        for case, request in cases.items():
            absolute = json.loads(json.dumps(request))
            absolute["glyph_files"] = (
                None
                if request["glyph_files"] is None
                else [str(CRATE / path) for path in request["glyph_files"]]
            )
            absolute["glyph_names"] = str(CRATE / request["glyph_names"])
            if request["layout"] is not None:
                absolute["layout"]["copy"] = str(inputs / LAYOUT_FONT.name)
            absolute["outputs"] = {
                style.lower(): str(golden / f"{case}-{style}.otf") for style, _bold in STYLES
            }
            ran = compile_parity.run_compile(absolute)
            if ran.answer is None:
                problems.append(
                    f"{case}: the compile failed: {ran.child.killed or ran.child.stderr.decode()}"
                )
                continue
            expected = {}
            for style, _bold in STYLES:
                comparison = compile_parity.compare(references[case][style], golden / f"{case}-{style}.otf")
                problems.extend(f"{case} {style}: {line}" for line in comparison.differences)
                expected[style] = content(references[case][style])
            (golden / f"{case}.json").write_text(json.dumps(expected, indent=1, ensure_ascii=False) + "\n")
    return problems


def main(argv: list[str] | None = None) -> int:
    # fontTools warns of the `created` and `modified` times of 0 the compile writes as it reads each font.
    logging.getLogger("fontTools.ttLib.tables._h_e_a_d").setLevel(logging.ERROR)
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n", 1)[0])
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)
    if not args.check:
        problems = write(CRATE)
        for line in problems:
            print(f"DIFFERENT: {line}")
        return 1 if problems else 0
    return check()


def check() -> int:
    """Write everything to a scratch directory and compare it with the checked-in files."""
    with tempfile.TemporaryDirectory() as scratch_name:
        scratch = Path(scratch_name)
        problems = write(scratch)
        written = [
            *(scratch / INPUTS.relative_to(CRATE)).glob("cases.json"),
            scratch / INPUTS.relative_to(CRATE) / LAYOUT_FONT.name,
            *sorted((scratch / GOLDEN.relative_to(CRATE)).iterdir()),
        ]
        for path in written:
            relative = path.relative_to(scratch)
            held = CRATE / relative
            if not held.is_file() or held.read_bytes() != path.read_bytes():
                problems.append(f"{relative} differs from what the writer writes")
    for line in problems:
        print(f"DIFFERENT: {line}")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
