"""Hold the build crate's font compile (`ams-build compile`, `engine/build-rs/src/compile.rs`, whose module docs specify the request and the answer) to the fontTools build of the same inputs, table by table.

`request_document` writes the compile request from Python's glyph records, with the layout the crate compiles from the feature files `compiled_layout` names, another font's layout copied, or none; `run_compile` runs the binary over it under the watchdog (`watched`); and `compare` reads two fonts through fontTools and returns where they differ by table and field, split into the differences the compiler intends (`Comparison.intended`) and any other (`Comparison.differences`). What it compares: the table set; the glyph order; every glyph's drawn path as a `RecordingPen` records it, its charstring width and its `hmtx` metrics; every cmap subtable's mappings, the format-14 sequences among them; every field of `head`, `hhea`, `maxp`, `OS/2` (`usMaxContext` among them) and `post` and `gasp`; the name records; the CFF's font name, its top DICT's and Private DICT's values as fontTools resolves them, and its global subroutines; and the layout tables' parsed content (`_compare_layout`), their bytes left aside, since the two serializers lay out and share objects each its own way. For GDEF that is every field as fontTools decompiles it, the glyph classes, mark attachment classes and mark glyph sets by glyph name among them. For GSUB and GPOS it is the script, language-system and feature records in their order with their indices, then every lookup's type, flag, mark filtering set and subtables in order, each subtable as fontTools parses it (`_plain`), a positioning's values and anchors among it, and for each chained-context lookup the formats of its subtables' Coverage and ClassDef tables as the bytes give them (`_context_formats`), which fontTools drops as it decompiles. So the settlement lookup's dispatch is held to `pack_gsub`'s structure exactly: the same outer and nested lookups at the same indices, the same subtables in the same order, the same rule sets, classes and coverages, and arrays where it writes arrays. A table either font holds that `COMPARED` does not name is a difference. The intended differences, as `INTENDED` lists them, each filed as intended only where the candidate holds exactly the decided value: `OS/2`'s version, 4 where the reference's is 3; `fsSelection` with bit 7 set and every other bit the reference's; the cmap's (0, 4) record, format 12 and mapping exactly what (3, 10) maps; the reference's (0, 4) name ID 19 record, whose text the candidate holds in its Windows record of name ID 19 alone, and the reference's `ltag` table, which holds the one tag `en` for that record; and `head`'s checksum adjustment, which must be the one the candidate's own bytes call for. The candidate is held to the decided values on its own too, so one that matches a reference in a field it is meant to differ in is a difference: an `OS/2` version other than 4, `fsSelection` bit 7 clear, a (3, 10) record without the (0, 4) one, any (0, 4) name record, and a wrong checksum adjustment. No difference in a layout table is intended: the two compilers' tables parse alike on the build's fonts, on the fixtures and on `pack_parity`'s generated rule sets.

`rendering_differences` holds the two fonts' outlines equal again through another reader: HarfBuzz draws each glyph, and its filled area is sampled at the centers of a grid of a quarter pixel (25 units), so Bold's half-pixel overstrike falls between samples.

The engine suite reads no live artifact (`engine/conftest.py`), so the comparison over the build is this module's command, run by hand: `uv run python -m engine.tools.compile_parity --build <dir> --out <dir>` runs the glyph chain over the build's tables with the emission (`emit_exec`, writing nothing under the build), compiles Senior Regular and Bold whole in the crate, their layout from the emission's three texts, and compares the feature file it writes with the build's `Senior.fea` byte for byte and each font with the build's; it rebuilds the fontTools fonts from the same records too (`python_reference`), which must be the build's bytes, so the inputs are the ones the build compiled. It then reads both builds' fonts back through the crate's read-back with the emission's plan, whose two summaries must be equal but for the font paths and GSUB's length in bytes, the offset budget's other figures among them, and compares their rendering. `--sweep <ams-sweep>` adds shaping, through `ams-sweep shape` in every acceptance configuration, one child at a time, its output written to a file and compared line by line: every text over the alphabet up to `--max-length` symbols (3 by default), every one- and two-code-point text over the cmap with each letter it maps followed by every ordered pair of its combining marks, and `--random` texts of 5 to 8 symbols from a seeded generator; and the pin checker over the checkout's pages (`ams-sweep check-pins`), each beside the build's font. `--junior` compiles Junior Regular and Bold the same way, their layout from `build_family.junior_fea`'s text, against a fontTools build of Junior into `--out`, with the same shaping under `--sweep`, and `--no-senior` leaves Senior out. `--measure` times a child process that compiles the same request's fonts through `compile_font.build_senior`, whole and then over its layout base, and reads its resident peak, beside the crate's compile and its `--timings`. Every child that reads a font this compiles runs under the watchdog, which kills it at `WATCHDOG_RESIDENT` resident or `WATCHDOG_SECONDS` and reports the kill as a difference. It exits 1 on any difference.

`engine/test_compile_parity.py` runs the comparison over the pipeline's mini fixture compiled as the build compiles it, and `engine/tools/pack_parity.py` holds the crate's dispatch of the settlement lookup to `pack_gsub.py`'s on generated rule sets through `compare`. These modules and their tests are the parity harness of the font compiler's steps beside Python, which its cutover deletes.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast

from engine.pipeline import build_exec
from engine.tools.peak_rss import ReapedPeaks, format_gb, reap_peaks_bytes, resident_bytes

REQUEST_FORMAT = "ams-compile-request/1"
ANSWER_FORMAT = "ams-compile/1"
LAYOUT_TAGS = ("GDEF", "GSUB", "GPOS")
# The watchdog's limits on a child that reads a font this compiles, a resident set in bytes and a wall time, and how often it polls the child. They bound a test campaign's children, not a build's, so they are no width term (`engine/tools/fanouts.py`).
WATCHDOG_RESIDENT = 2 << 30
WATCHDOG_SECONDS = 120.0
WATCHDOG_POLL_SECONDS = 0.02
# The intended differences between the crate's compile and the fontTools build, each a label `compare` files a difference under.
INTENDED = (
    "OS/2 version 4",
    "OS/2 fsSelection bit 7",
    "cmap (0, 4) record",
    "name (0, 4) record of name ID 19",
    "ltag table",
    "head checkSumAdjustment",
)
# The tables `compare` compares; any other table either font holds is a difference, but the reference's `ltag` as `compare` says.
COMPARED = frozenset(
    {"CFF ", "head", "hhea", "hmtx", "maxp", "OS/2", "post", "gasp", "cmap", "name", "GDEF", "GSUB", "GPOS"}
)
# The sample grid of `rendering_differences`, in font units: a quarter of the 50-unit pixel.
SAMPLE_UNITS = 25


@dataclass
class Watched:
    """A child run under the watchdog: its exit status, output, resident peak (the larger of the polled peak and the one its reap reports), wall time, and why the watchdog killed it, or None."""

    returncode: int
    stdout: bytes
    stderr: bytes
    peak_resident: int
    seconds: float
    killed: str | None = None


def watched(
    argv: Sequence[str],
    *,
    limit_bytes: int = WATCHDOG_RESIDENT,
    limit_seconds: float = WATCHDOG_SECONDS,
    stdout: Path | None = None,
) -> Watched:
    """Run `argv` with its resident set polled every `WATCHDOG_POLL_SECONDS`, killing the process itself at `limit_bytes` resident or after `limit_seconds`. The child is reaped only once it has exited (`peak_rss.reap_peaks_bytes`), so its own resident peak is read too. With `stdout`, the child's output goes to that file and `Watched.stdout` is empty, for an output too large to hold."""
    start = time.monotonic()
    with (
        tempfile.TemporaryFile() if stdout is None else stdout.open("w+b") as out,
        tempfile.TemporaryFile() as err,
    ):
        process = subprocess.Popen(list(argv), stdin=subprocess.DEVNULL, stdout=out, stderr=err)
        peak, killed = 0, None
        while os.waitid(os.P_PID, process.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT) is None:
            resident = resident_bytes(process.pid) or 0
            peak = max(peak, resident)
            if resident > limit_bytes:
                killed = f"killed at {format_gb(resident)} GB resident"
            elif time.monotonic() - start > limit_seconds:
                killed = f"killed after {limit_seconds:.0f} s"
            if killed is not None:
                process.kill()
                break
            time.sleep(WATCHDOG_POLL_SECONDS)
        peaks = reap_peaks_bytes(process)
        seconds = time.monotonic() - start
        out.seek(0)
        err.seek(0)
        returncode = process.returncode if process.returncode is not None else process.wait()
        held = out.read() if stdout is None else b""
        return Watched(returncode, held, err.read(), max(peak, peaks.resident or 0), seconds, killed)


def glyph_entries(records: Iterable[Any]) -> list[dict[str, Any]]:
    """The request's `glyphs` from glyph records (`model.GlyphRecord`), in their order."""
    return [
        {
            "name": record.name,
            "bitmap": list(record.bitmap),
            "y_offset": record.y_offset,
            "advance_width": record.advance_width,
        }
        for record in records
    ]


def request_document(
    variant: str,
    glyphs: list[dict[str, Any]],
    *,
    variation_sequences: Mapping[int, Mapping[int, str]] | None,
    glyph_files: Sequence[Path] | None,
    glyph_names: Path,
    layout: Path | Mapping[str, Any] | None,
    regular: Path,
    bold: Path | None,
) -> dict[str, Any]:
    """The compile request `compile.rs` specifies. `layout` is None for no layout tables, a font's path for that font's tables copied, or the request's `layout` as it stands (`compiled_layout` writes the one that compiles)."""
    return {
        "format": REQUEST_FORMAT,
        "variant": variant,
        "glyphs": glyphs,
        "variation_sequences": [
            [selector, [[base, glyph] for base, glyph in mapping.items()]]
            for selector, mapping in (variation_sequences or {}).items()
        ],
        "glyph_files": None if glyph_files is None else [str(path) for path in glyph_files],
        "glyph_names": str(glyph_names),
        "layout": (
            None if layout is None else {"copy": str(layout)} if isinstance(layout, Path) else dict(layout)
        ),
        "outputs": {"regular": str(regular), "bold": None if bold is None else str(bold)},
    }


def compiled_layout(features: Path | Mapping[str, Path | None] | None, fea: Path | None) -> dict[str, Any]:
    """The request's `layout` for a layout the crate compiles: `features` is None for no Quikscript feature code, one file's path, or the emission's three texts' paths under `substitution`, `cursive` and `kern` (None for no kern text); `fea` is where the feature file is written, or None."""
    if isinstance(features, Mapping):
        named: Any = {key: None if path is None else str(path) for key, path in features.items()}
    else:
        named = None if features is None else str(features)
    return {"compile": {"features": named, "fea": None if fea is None else str(fea)}}


def rune_feature_files(directory: Path, texts: Mapping[str, str]) -> dict[str, Path | None]:
    """Write the emission's `substitution`, `cursive` and `kern` texts under `directory` and return their paths as `compiled_layout` takes them, the kern's None when that text is empty."""
    found: dict[str, Path | None] = {}
    for name in ("substitution", "cursive", "kern"):
        if name == "kern" and not texts[name]:
            found[name] = None
            continue
        path = directory / f"{name}.fea"
        path.write_text(texts[name])
        found[name] = path
    return found


def font_data(root: Path) -> tuple[list[Path], Path]:
    """The glyph files and the glyph-name map the compile reads (`fingerprint.font_data_paths`)."""
    from engine.pipeline import fingerprint

    *glyph_files, names = fingerprint.font_data_paths(root)
    return glyph_files, names


@dataclass
class CompileRun:
    """One run of the crate's compile: its decoded answer and the watched child."""

    answer: dict[str, Any] | None
    child: Watched


def run_compile(request: Mapping[str, Any], *, timings: bool = False) -> CompileRun:
    """Run `ams-build compile` over `request` under the watchdog; the answer is None when it failed."""
    build_exec.ensure_built()
    with tempfile.TemporaryDirectory() as scratch:
        path = Path(scratch) / "request.json"
        path.write_text(json.dumps(request) + "\n")
        argv = [str(build_exec.BINARY), "compile", str(path), *(["--timings"] if timings else [])]
        child = watched(argv)
    answer = None
    if child.returncode == 0 and child.killed is None:
        answer = json.loads(child.stdout)
        if answer.get("format") != ANSWER_FORMAT:
            raise build_exec.RunError(f"compile answered another format: {child.stdout[:200]!r}")
    return CompileRun(answer, child)


@dataclass
class Comparison:
    """Where two fonts differ: the differences the compiler intends, each `<label>: <detail>`, and every other."""

    differences: list[str] = field(default_factory=list)
    intended: list[str] = field(default_factory=list)

    def note(self, label: str | None, text: str) -> None:
        if label is not None:
            self.intended.append(f"{label}: {text}")
        else:
            self.differences.append(text)


def _fields(table: Any) -> dict[str, Any]:
    fields = {
        key: value for key, value in vars(table).items() if not key.startswith("_") and key != "tableTag"
    }
    if "panose" in fields:
        fields["panose"] = dict(vars(fields["panose"]))
    return fields


def _cmaps(font: Any) -> dict[tuple[int, int], tuple[int, Any]]:
    found: dict[tuple[int, int], tuple[int, Any]] = {}
    for table in font["cmap"].tables:
        if table.format == 14:
            content: Any = {selector: sorted(pairs) for selector, pairs in sorted(table.uvsDict.items())}
        else:
            content = dict(sorted(table.cmap.items()))
        found[(table.platformID, table.platEncID)] = (table.format, content)
    return found


def _names(font: Any) -> dict[tuple[int, int, int, int], str]:
    return {
        (record.platformID, record.platEncID, record.langID, record.nameID): record.toUnicode()
        for record in font["name"].names
    }


def _cff(font: Any) -> tuple[Any, Any]:
    cff = font["CFF "].cff
    return cff, cff.topDictIndex[0]


def _dict_values(dictionary: Any, skip: Iterable[str] = ()) -> dict[str, Any]:
    skipped = set(skip)
    return {key: getattr(dictionary, key, None) for key in dictionary.order if key not in skipped}


def _glyphs(font: Any) -> dict[str, tuple[Any, ...]]:
    """Each glyph's drawn path, charstring width and `hmtx` metrics."""
    from fontTools.pens.recordingPen import RecordingPen

    glyph_set = font.getGlyphSet()
    _cff_font, top = _cff(font)
    found: dict[str, tuple[Any, ...]] = {}
    for name in font.getGlyphOrder():
        pen = RecordingPen()
        glyph_set[name].draw(pen)
        charstring = top.CharStrings[name]
        charstring.draw(RecordingPen())
        found[name] = (pen.value, charstring.width, tuple(font["hmtx"][name]))
    return found


def _checksum_adjustment(path: Path, head_offset: int) -> int:
    """The `head.checkSumAdjustment` a font file's bytes call for: 0xB1B0AFBA less the sum of the file as big-endian 32-bit words with that field taken as 0 (the OpenType specification's "Calculating checksums")."""
    data = bytearray(Path(path).read_bytes())
    data[head_offset + 8 : head_offset + 12] = b"\0\0\0\0"
    data.extend(b"\0" * (-len(data) % 4))
    total = sum(int.from_bytes(data[at : at + 4], "big") for at in range(0, len(data), 4))
    return (0xB1B0AFBA - total) % (1 << 32)


def compare(reference: Path, candidate: Path) -> Comparison:
    """Every difference between the font at `reference` (the fontTools build) and the one at `candidate` (the crate's), as the module docstring lists what is compared and what is intended. A table either font holds that `COMPARED` does not name is a difference, but `ltag` in the reference alone, as the docstring says."""
    from fontTools.ttLib import TTFont

    found = Comparison()
    ref, cand = TTFont(str(reference)), TTFont(str(candidate))
    ref_reader, cand_reader = cast(Any, ref.reader), cast(Any, cand.reader)
    try:
        ref_tags, cand_tags = set(ref_reader.keys()), set(cand_reader.keys())
        for tag in sorted(ref_tags | cand_tags):
            if tag in COMPARED:
                if tag not in cand_tags:
                    found.note(None, f"tables: {tag} only in the reference")
                elif tag not in ref_tags:
                    found.note(None, f"tables: {tag} only in the candidate")
            elif tag == "ltag" and tag not in cand_tags and _ltag_serves_name_19(ref, cand):
                found.note(
                    "ltag table",
                    "the reference's `ltag` table, holding `en` for its (0, 4) name ID 19 record",
                )
            else:
                where = (
                    "both fonts"
                    if tag in ref_tags and tag in cand_tags
                    else "the reference" if tag in ref_tags else "the candidate"
                )
                found.note(
                    None, f"tables: {tag}, in {where}, is a table this comparison neither compares nor waives"
                )
        if ref.sfntVersion != cand.sfntVersion:
            found.note(None, f"sfnt version: {ref.sfntVersion!r} vs {cand.sfntVersion!r}")
        if not {"CFF ", "hmtx"} <= ref_tags & cand_tags:
            return found
        ref_order, cand_order = ref.getGlyphOrder(), cand.getGlyphOrder()
        if ref_order != cand_order:
            at = next(
                (index for index, (a, b) in enumerate(zip(ref_order, cand_order)) if a != b),
                min(len(ref_order), len(cand_order)),
            )
            found.note(
                None, f"glyph order: {len(ref_order)} vs {len(cand_order)} glyphs, first differing at {at}"
            )
        else:
            ref_glyphs, cand_glyphs = _glyphs(ref), _glyphs(cand)
            for name in ref_order:
                ref_path, ref_width, ref_metric = ref_glyphs[name]
                cand_path, cand_width, cand_metric = cand_glyphs[name]
                if ref_path != cand_path:
                    found.note(None, f"CFF {name}: path {ref_path} vs {cand_path}")
                if ref_width != cand_width:
                    found.note(None, f"CFF {name}: charstring width {ref_width} vs {cand_width}")
                if ref_metric != cand_metric:
                    found.note(None, f"hmtx {name}: {ref_metric} vs {cand_metric}")
        _compare_cff(ref, cand, found)
        for tag in ("head", "hhea", "maxp", "OS/2", "post", "gasp"):
            if tag in ref_tags and tag in cand_tags:
                _compare_fields(tag, _fields(ref[tag]), _fields(cand[tag]), found)
        if "head" in cand_tags:
            held = cast(Any, cand["head"]).checkSumAdjustment
            due = _checksum_adjustment(candidate, cand_reader.tables["head"].offset)
            if held != due:
                found.note(
                    None,
                    f"head checkSumAdjustment: the candidate holds {held:#010x}, where its bytes call for {due:#010x}",
                )
        if "OS/2" in cand_tags:
            os2 = cast(Any, cand["OS/2"])
            if os2.version != 4:
                found.note(None, f"OS/2 version: the candidate's is {os2.version}, not 4")
            if not os2.fsSelection & 0x80:
                found.note(None, "OS/2 fsSelection: the candidate's leaves bit 7 (USE_TYPO_METRICS) clear")
        if "cmap" in ref_tags and "cmap" in cand_tags:
            _compare_cmap(ref, cand, found)
        if "name" in ref_tags and "name" in cand_tags:
            _compare_names(ref, cand, found)
        for tag in LAYOUT_TAGS:
            if tag in ref_tags and tag in cand_tags and ref_reader[tag] != cand_reader[tag]:
                _compare_layout(tag, ref, cand, ref_reader[tag], cand_reader[tag], found)
    finally:
        ref.close()
        cand.close()
    return found


def layout_tables(path: Path) -> dict[str, bytes]:
    """A font's layout tables as the bytes it holds them in, by tag."""
    from fontTools.ttLib import TTFont

    with TTFont(str(path), lazy=True) as font:
        reader = cast(Any, font.reader)
        return {tag: reader[tag] for tag in LAYOUT_TAGS if tag in reader}


def _ltag_serves_name_19(ref: Any, cand: Any) -> bool:
    """Whether the reference's `ltag` is the one fontTools adds for a sample text Mac Roman cannot encode: it holds the one tag `en`, which the reference's (0, 4) name ID 19 record names, and the candidate holds that text in its Windows record of name ID 19."""
    if "name" not in ref or "name" not in cand or list(ref["ltag"].tags) != ["en"]:
        return False
    sample = _names(ref).get((0, 4, 0, 19))
    return sample is not None and _names(cand).get((3, 1, 0x409, 19)) == sample


def _compare_fields(tag: str, ref: Mapping[str, Any], cand: Mapping[str, Any], found: Comparison) -> None:
    for key in sorted(set(ref) | set(cand)):
        a, b = ref.get(key), cand.get(key)
        if a == b:
            continue
        label = None
        if tag == "head" and key == "checkSumAdjustment":
            label = "head checkSumAdjustment"
        elif tag == "OS/2" and key == "version" and (a, b) == (3, 4):
            label = "OS/2 version 4"
        elif (
            tag == "OS/2" and key == "fsSelection" and isinstance(a, int) and a & 0x80 == 0 and b == a | 0x80
        ):
            label = "OS/2 fsSelection bit 7"
        found.note(label, f"{tag} {key}: {a!r} vs {b!r}")


def _compare_cff(ref: Any, cand: Any, found: Comparison) -> None:
    ref_cff, ref_top = _cff(ref)
    cand_cff, cand_top = _cff(cand)
    if ref_cff.fontNames != cand_cff.fontNames:
        found.note(None, f"CFF font names: {ref_cff.fontNames} vs {cand_cff.fontNames}")
    skip = ("CharStrings", "Private", "charset")
    _compare_fields("CFF top DICT", _dict_values(ref_top, skip), _dict_values(cand_top, skip), found)
    _compare_fields("CFF Private DICT", _dict_values(ref_top.Private), _dict_values(cand_top.Private), found)
    if len(ref_cff.GlobalSubrs) != len(cand_cff.GlobalSubrs):
        found.note(None, f"CFF global subroutines: {len(ref_cff.GlobalSubrs)} vs {len(cand_cff.GlobalSubrs)}")
    if list(ref_top.charset) != list(cand_top.charset):
        found.note(None, "CFF charset: the names differ")


def _compare_cmap(ref: Any, cand: Any, found: Comparison) -> None:
    """Each subtable's mappings by record. The candidate's (0, 4) record is intended where it is format 12 and maps exactly what its (3, 10) record maps, and missing where a (3, 10) record has none beside it, as write-fonts writes the two together."""
    ref_maps, cand_maps = _cmaps(ref), _cmaps(cand)
    if (3, 10) in cand_maps and (0, 4) not in cand_maps:
        found.note(None, "cmap (0, 4): the candidate has no format-12 record beside its (3, 10) one")
    for key in sorted(set(ref_maps) | set(cand_maps)):
        if key not in cand_maps:
            found.note(None, f"cmap {key}: only in the reference")
        elif key not in ref_maps:
            extra = cand_maps[key]
            if key == (0, 4) and extra[0] == 12 and extra == cand_maps.get((3, 10)):
                found.note("cmap (0, 4) record", "a format-12 record mapping what (3, 10) maps")
            else:
                found.note(None, f"cmap {key}: only in the candidate")
        elif ref_maps[key] != cand_maps[key]:
            (ref_format, ref_map), (cand_format, cand_map) = ref_maps[key], cand_maps[key]
            if ref_format != cand_format:
                found.note(None, f"cmap {key}: format {ref_format} vs {cand_format}")
            else:
                found.note(None, f"cmap {key} format {ref_format}: the mappings differ")


def _compare_names(ref: Any, cand: Any, found: Comparison) -> None:
    """Every record by platform, encoding, language and name ID. The reference's (0, 4) name ID 19 record is intended to be missing where the candidate holds its text in its Windows record of name ID 19; the candidate holds no (0, 4) record at all."""
    ref_names, cand_names = _names(ref), _names(cand)
    for key in sorted(set(ref_names) | set(cand_names)):
        if key not in cand_names:
            moved = key == (0, 4, 0, 19) and cand_names.get((3, 1, 0x409, 19)) == ref_names[key]
            found.note(
                "name (0, 4) record of name ID 19" if moved else None, f"name {key}: only in the reference"
            )
        elif key not in ref_names:
            found.note(None, f"name {key}: only in the candidate")
        elif ref_names[key] != cand_names[key]:
            found.note(None, f"name {key}: {ref_names[key]!r} vs {cand_names[key]!r}")
    for key in sorted(key for key in cand_names if key[:2] == (0, 4)):
        found.note(None, f"name {key}: the candidate holds a (0, 4) record, which the compile writes none of")


def _plain(value: Any) -> Any:
    """A layout object as fontTools decompiles it, as plain data: a table as its type's name and its fields, a mapping by key, a sequence in order. fontTools reads a Coverage as its glyph names, a ClassDef as its classes by glyph name, and a single, multiple, alternate or ligature substitution as its mapping, whatever format each is written in, so two tables that differ only in those encodings are equal here."""
    from fontTools.ttLib.tables import otBase

    if isinstance(value, otBase.BaseTable):
        value.ensureDecompiled()
    if isinstance(value, (otBase.BaseTable, otBase.ValueRecord)):
        return (
            type(value).__name__,
            {key: _plain(held) for key, held in vars(value).items() if not key.startswith("_")},
        )
    if isinstance(value, dict):
        return {key: _plain(held) for key, held in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(held) for held in value]
    return value


def _where(a: Any, b: Any, path: str = "") -> str:
    """Where two plain values first differ, as a path and the two values there, cut short."""
    if type(a) is type(b):
        if isinstance(a, tuple) and len(a) == 2 and isinstance(a[1], dict) and a[0] == b[0]:
            return _where(a[1], b[1], f"{path}<{a[0]}>")
        if isinstance(a, dict):
            for key in sorted(set(a) | set(b), key=str):
                if key not in a or key not in b:
                    return f"{path}.{key}: only in the {'reference' if key in a else 'candidate'}"
                if a[key] != b[key]:
                    return _where(a[key], b[key], f"{path}.{key}")
        if isinstance(a, list):
            if len(a) != len(b):
                return f"{path}: {len(a)} vs {len(b)} items"
            for index, (x, y) in enumerate(zip(a, b)):
                if x != y:
                    return _where(x, y, f"{path}[{index}]")
    return f"{path}: {str(a)[:80]} vs {str(b)[:80]}"


def _language_system(system: Any) -> Any:
    return None if system is None else (system.ReqFeatureIndex, list(system.FeatureIndex))


def _registrations(table: Any) -> dict[str, Any]:
    """A GSUB's or GPOS's script, language-system and feature records, in their order: each script's default language system and its others by tag, each a required feature's index and the feature indices; and each feature's tag, lookup indices and parameters."""
    scripts = [
        (
            record.ScriptTag,
            _language_system(record.Script.DefaultLangSys),
            [(system.LangSysTag, _language_system(system.LangSys)) for system in record.Script.LangSysRecord],
        )
        for record in (table.ScriptList.ScriptRecord if table.ScriptList is not None else [])
    ]
    features = [
        (record.FeatureTag, list(record.Feature.LookupListIndex), _plain(record.Feature.FeatureParams))
        for record in (table.FeatureList.FeatureRecord if table.FeatureList is not None else [])
    ]
    return {
        "version": table.Version,
        "scripts": scripts,
        "features": features,
        "feature variations": _plain(getattr(table, "FeatureVariations", None)),
    }


def _uint16(data: bytes, at: int) -> int:
    return int.from_bytes(data[at : at + 2], "big")


def _context_formats(data: bytes, chained: int, extension: int) -> list[list[tuple[Any, ...]] | None]:
    """For each lookup of a GSUB's or GPOS's bytes, None when it is no chained-context lookup (type `chained`, or type `extension` wrapping it), else each subtable's format with the formats of the Coverage and ClassDef tables it points at, read from the bytes, since fontTools keeps neither once it has decompiled them: a format-1 subtable's Coverage; a format-2 subtable's Coverage and its backtrack, input and lookahead ClassDefs; a format-3 subtable's Coverages, backtrack, input and lookahead."""
    lookup_list = _uint16(data, 8)
    found: list[list[tuple[Any, ...]] | None] = []
    for index in range(_uint16(data, lookup_list)):
        lookup = lookup_list + _uint16(data, lookup_list + 2 + 2 * index)
        kind = _uint16(data, lookup)
        formats: list[tuple[Any, ...]] | None = []
        for sub in range(_uint16(data, lookup + 4)):
            at = lookup + _uint16(data, lookup + 6 + 2 * sub)
            inner = kind
            if kind == extension:
                inner = _uint16(data, at + 2)
                at += int.from_bytes(data[at + 4 : at + 8], "big")
            if inner != chained:
                formats = None
                break
            assert formats is not None
            form = _uint16(data, at)

            def pointed(offsets: Iterable[int], at: int = at) -> tuple[int | None, ...]:
                return tuple(None if offset == 0 else _uint16(data, at + offset) for offset in offsets)

            if form == 1:
                formats.append((1, pointed([_uint16(data, at + 2)])))
            elif form == 2:
                formats.append((2, pointed(_uint16(data, at + 2 + 2 * part) for part in range(4))))
            elif form == 3:
                cursor = at + 2
                parts = []
                for _side in range(3):
                    count = _uint16(data, cursor)
                    parts.append(pointed(_uint16(data, cursor + 2 + 2 * slot) for slot in range(count)))
                    cursor += 2 + 2 * count
                formats.append((3, *parts))
            else:
                formats.append((form,))
        found.append(formats)
    return found


def _compare_layout(
    tag: str, ref: Any, cand: Any, ref_data: bytes, cand_data: bytes, found: Comparison
) -> None:
    """A layout table's parsed content, the bytes left aside. GDEF: every field as fontTools decompiles it, the glyph classes, mark attachment classes and mark glyph sets by glyph name among them. GSUB and GPOS: the script, language-system and feature records in their order with their indices (`_registrations`); then every lookup's type, flag, mark filtering set and subtables, each subtable's parsed content (`_plain`), a positioning's values and anchors among it; and, for each chained-context lookup, the formats of its subtables' Coverage and ClassDef tables as the bytes give them (`_context_formats`), so the settlement dispatch's lookups are held to the reference's subtable by subtable, rule set by rule set, down to which ClassDefs are arrays."""
    ref_table, cand_table = ref[tag].table, cand[tag].table
    if tag == "GDEF":
        a, b = _plain(ref_table), _plain(cand_table)
        if a != b:
            found.note(None, f"GDEF{_where(a, b)}")
        return
    a, b = _registrations(ref_table), _registrations(cand_table)
    for key in a:
        if a[key] != b[key]:
            found.note(None, f"{tag} {key}{_where(a[key], b[key])}")
    ref_lookups = ref_table.LookupList.Lookup if ref_table.LookupList is not None else []
    cand_lookups = cand_table.LookupList.Lookup if cand_table.LookupList is not None else []
    if len(ref_lookups) != len(cand_lookups):
        found.note(None, f"{tag} lookups: {len(ref_lookups)} vs {len(cand_lookups)}")
        return
    for index, (ref_lookup, cand_lookup) in enumerate(zip(ref_lookups, cand_lookups)):
        for field_name in ("LookupType", "LookupFlag", "MarkFilteringSet"):
            x, y = getattr(ref_lookup, field_name, None), getattr(cand_lookup, field_name, None)
            if x != y:
                found.note(None, f"{tag} lookup {index} {field_name}: {x} vs {y}")
        if len(ref_lookup.SubTable) != len(cand_lookup.SubTable):
            found.note(
                None,
                f"{tag} lookup {index}: {len(ref_lookup.SubTable)} vs {len(cand_lookup.SubTable)} subtables",
            )
            continue
        for sub, (ref_sub, cand_sub) in enumerate(zip(ref_lookup.SubTable, cand_lookup.SubTable)):
            x, y = _plain(ref_sub), _plain(cand_sub)
            if x != y:
                found.note(None, f"{tag} lookup {index} subtable {sub}{_where(x, y)}")
                break
    chained, extension = (6, 7) if tag == "GSUB" else (8, 9)
    ref_formats = _context_formats(ref_data, chained, extension)
    cand_formats = _context_formats(cand_data, chained, extension)
    for index, (x, y) in enumerate(zip(ref_formats, cand_formats)):
        if x != y:
            at = next(
                (sub for sub, (p, q) in enumerate(zip(x or [], y or [])) if p != q),
                min(len(x or []), len(y or [])),
            )
            shown = (None if not x or at >= len(x) else x[at], None if not y or at >= len(y) else y[at])
            found.note(
                None,
                f"{tag} lookup {index} subtable {at}: the chained-context subtable's format and its Coverage and ClassDef formats are {shown[0]} vs {shown[1]}",
            )


def _filled_samples(font: Any, glyph: int) -> frozenset[tuple[int, int]]:
    """The sample points (the grid of `SAMPLE_UNITS`, sampled at cell centers) a glyph's outline fills by the nonzero rule, as HarfBuzz draws it."""
    from fontTools.pens.recordingPen import RecordingPen

    pen = RecordingPen()
    font.draw_glyph_with_pen(glyph, pen)
    edges: list[tuple[float, float, float, float]] = []
    start: tuple[float, float] = (0.0, 0.0)
    current = start
    for operator, points in pen.value:
        if operator == "moveTo":
            start = current = (points[0][0], points[0][1])
        elif operator == "lineTo":
            edges.append((current[0], current[1], points[0][0], points[0][1]))
            current = (points[0][0], points[0][1])
        elif operator in ("closePath", "endPath"):
            if current != start:
                edges.append((current[0], current[1], start[0], start[1]))
            current = start
        else:
            raise ValueError(f"glyph {glyph} draws a {operator}")
    if not edges:
        return frozenset()
    xs = [x for edge in edges for x in (edge[0], edge[2])]
    ys = [y for edge in edges for y in (edge[1], edge[3])]
    filled: set[tuple[int, int]] = set()
    half = SAMPLE_UNITS / 2
    for j in range(int(min(ys) // SAMPLE_UNITS), int(max(ys) // SAMPLE_UNITS) + 1):
        y = j * SAMPLE_UNITS + half
        for i in range(int(min(xs) // SAMPLE_UNITS), int(max(xs) // SAMPLE_UNITS) + 1):
            x = i * SAMPLE_UNITS + half
            winding = 0
            for x0, y0, x1, y1 in edges:
                if (y0 <= y) != (y1 <= y):
                    crossing = x0 + (y - y0) * (x1 - x0) / (y1 - y0)
                    if crossing > x:
                        winding += 1 if y1 > y0 else -1
            if winding:
                filled.add((i, j))
    return frozenset(filled)


def rendering_differences(reference: Path, candidate: Path) -> list[str]:
    """The glyphs whose filled area, sampled as `_filled_samples` samples it through HarfBuzz, differs between the two fonts, and a difference in glyph count."""
    import uharfbuzz

    hb = cast(Any, uharfbuzz)
    fonts = [hb.Font(hb.Face(hb.Blob(Path(path).read_bytes()))) for path in (reference, candidate)]
    counts = [font.face.glyph_count for font in fonts]
    if counts[0] != counts[1]:
        return [f"rendering: {counts[0]} vs {counts[1]} glyphs"]
    return [
        f"rendering: glyph {glyph} fills different samples"
        for glyph in range(counts[0])
        if _filled_samples(fonts[0], glyph) != _filled_samples(fonts[1], glyph)
    ]


def python_reference(
    glyphs: Mapping[Any, Any],
    sources: Any,
    variation_sequences: Mapping[int, Mapping[int, str]] | None,
    layout: Path,
    regular: Path,
    bold: Path | None,
) -> None:
    """The fontTools build of Senior from `glyphs` and `sources`, as `compile_font.build_senior` builds it, but with the layout tables and `usMaxContext` of the font at `layout` in place of compiled ones."""
    from engine.pipeline import compile_font, font_assembly
    from engine.pipeline.glyph_records import CompiledGlyphSet, compile_glyph_records

    glyph_data = compile_font._glyph_data(glyphs, sources)
    compiled = CompiledGlyphSet(compile_glyph_records(glyph_data, "senior"))
    otl = compile_font._layout_of(Path(layout).read_bytes())
    for path, is_bold in ((regular, False), (bold, True)):
        if path is None:
            continue
        font = font_assembly.build_font(
            glyph_data,
            variant="senior",
            bold=is_bold,
            quikscript_fea="# the layout of another font",
            compiled=compiled,
            senior_otl=otl,
        )
        try:
            compile_font.add_variation_sequences(font, variation_sequences)
            Path(path).write_bytes(compile_font._saved(font))
        finally:
            font.close()


def _records(request: Mapping[str, Any]) -> dict[int, Any]:
    from engine.pipeline.model import GlyphRecord

    return {
        index: GlyphRecord(
            name=entry["name"],
            bitmap=tuple(entry["bitmap"]),
            y_offset=entry["y_offset"],
            advance_width=entry["advance_width"],
        )
        for index, entry in enumerate(request["glyphs"])
    }


def python_compile(request_path: Path, out_dir: Path) -> None:
    """The fontTools side of `--measure`: Senior Regular and Bold compiled whole from the request's glyphs, glyph files and feature files through `compile_font.build_senior`, written under `out_dir`; then the same again over that font's layout base (`reuse_layout`), the path a `--kern-only` pass takes. It prints the seconds each took, after its imports."""
    from engine.pipeline import compile_font

    request = json.loads(request_path.read_text())
    sources = compile_font.load_font_sources() if request["glyph_files"] is not None else None
    sequences = {
        selector: {base: glyph for base, glyph in pairs} for selector, pairs in request["variation_sequences"]
    }
    features = request["layout"]["compile"]["features"]
    fea = compile_font.RuneFea(
        Path(features["substitution"]).read_text(),
        Path(features["cursive"]).read_text(),
        "" if features["kern"] is None else Path(features["kern"]).read_text(),
    )
    seconds = []
    for reuse in (None, out_dir / "Regular.otf"):
        start = time.perf_counter()
        built = compile_font.build_senior(
            _records(request),
            fea,
            out_dir / "Regular.otf",
            sources=sources,
            variation_sequences=sequences,
            bold_path=out_dir / "Bold.otf",
            reuse_layout=reuse,
        )
        assert built.layout_reused == (reuse is not None)
        seconds.append(time.perf_counter() - start)
    print(f"{seconds[0]:.3f} {seconds[1]:.3f}")


@dataclass
class Report:
    """What a command run found: each check's line and every difference."""

    lines: list[str] = field(default_factory=list)
    differences: list[str] = field(default_factory=list)

    def compared(self, what: str, comparison: Comparison) -> None:
        self.lines.append(
            f"{what}: {len(comparison.differences)} differences, intended: {sorted({line.split(':')[0] for line in comparison.intended})}"
        )
        self.differences.extend(f"{what}: {line}" for line in comparison.differences)


def _compare_child(reference: Path, candidate: Path) -> tuple[Comparison, list[str]]:
    """`compare` and `rendering_differences` in a child process under the watchdog, since the candidate is a font this compiles."""
    child = watched(
        [sys.executable, "-m", "engine.tools.compile_parity", "compare", str(reference), str(candidate)]
    )
    if child.returncode != 0 or child.killed:
        failure = f"the comparison failed: {child.killed or child.stderr.decode(errors='replace')[-400:]}"
        return Comparison(differences=[failure]), []
    document = json.loads(child.stdout)
    return Comparison(document["differences"], document["intended"]), document["rendering"]


def _alphabet_texts(spec: Any, path: Path, max_length: int) -> int:
    from itertools import product

    from engine.pipeline.labels import spec_alphabet

    alphabet = [f"{ord(symbol):X}" for symbol in spec_alphabet(spec)]
    count = 0
    with path.open("w") as out:
        for length in range(1, max_length + 1):
            for text in product(alphabet, repeat=length):
                out.write(" ".join(text) + "\n")
                count += 1
    return count


def _random_texts(spec: Any, path: Path, count: int, seed: int = 1) -> int:
    """`count` texts of 5 to 8 symbols drawn evenly from the alphabet by a seeded generator, so a run can be repeated."""
    import random

    from engine.pipeline.labels import spec_alphabet

    alphabet = [f"{ord(symbol):X}" for symbol in spec_alphabet(spec)]
    generator = random.Random(seed)
    with path.open("w") as out:
        for _text in range(count):
            out.write(" ".join(generator.choices(alphabet, k=generator.randint(5, 8))) + "\n")
    return count


def _cmap_texts(font: Path, path: Path) -> int:
    """Every one- and two-code-point text over the font's cmap, and each letter it maps with every ordered pair of the combining marks it maps."""
    import unicodedata

    from fontTools.ttLib import TTFont

    with TTFont(str(font)) as opened:
        codes = sorted(opened.getBestCmap() or {})
    letters = [code for code in codes if unicodedata.category(chr(code)).startswith("L")]
    marks = [code for code in codes if unicodedata.category(chr(code)) == "Mn"]
    count = 0
    with path.open("w") as out:
        for first in codes:
            out.write(f"{first:X}\n")
            count += 1
            for second in codes:
                out.write(f"{first:X} {second:X}\n")
                count += 1
        for letter in letters:
            for one in marks:
                for two in marks:
                    out.write(f"{letter:X} {one:X} {two:X}\n")
                    count += 1
    return count


def _differing_lines(a: Path, b: Path) -> int:
    """How many lines of two files differ, read side by side without holding either: 0 for equal files, a missing line counted as differing."""
    from itertools import zip_longest

    chunk = 1 << 20
    with a.open("rb") as one, b.open("rb") as other:
        while True:
            x, y = one.read(chunk), other.read(chunk)
            if x != y:
                break
            if not x:
                return 0
    with a.open("rb") as one, b.open("rb") as other:
        return sum(1 for x, y in zip_longest(one, other) if x != y)


@dataclass
class Shaped:
    """What `shaping_differences` found: each configuration whose output differs or whose shaping failed, and the seconds and the resident peak of the longest and the largest `ams-sweep` child."""

    differences: list[str] = field(default_factory=list)
    seconds: float = 0.0
    longest: float = 0.0
    peak_resident: int = 0


def shaping_differences(
    sweep: Path, reference: Path, candidate: Path, texts: Path, configs: Sequence[str], scratch: Path
) -> Shaped:
    """Shape `texts` in both fonts with `ams-sweep shape` under each configuration's features, one child at a time under the watchdog, each child's output written under `scratch` and compared line by line without holding it, and name each configuration whose output differs with the count of texts that do."""
    from engine.pipeline.labels import features_for_config

    found = Shaped()
    for config in configs:
        features = ",".join(sorted(features_for_config(config)))
        flag = [f"--features={features}"] if features else []
        outputs = [scratch / "shaped-reference.txt", scratch / "shaped-candidate.txt"]
        failed = False
        for font, output in zip((reference, candidate), outputs):
            child = watched([str(sweep), "shape", str(font), str(texts), *flag], stdout=output)
            found.seconds += child.seconds
            found.longest = max(found.longest, child.seconds)
            found.peak_resident = max(found.peak_resident, child.peak_resident)
            if child.returncode != 0 or child.killed:
                failed = True
                found.differences.append(
                    f"shaping {config} over {font.name}: {child.killed or child.stderr.decode(errors='replace')[:300]}"
                )
        if not failed:
            differing = _differing_lines(*outputs)
            if differing:
                found.differences.append(f"shaping {config} over {texts.name}: {differing} texts differ")
        for output in outputs:
            output.unlink(missing_ok=True)
    return found


def pin_differences(
    sweep: Path, root: Path, facts: Path, reference: Path, candidate: Path
) -> tuple[list[str], int]:
    """Run the pin checker over the checkout's pages against each font and compare its output byte for byte; also the output's size."""
    outputs = []
    found = []
    for font in (reference, candidate):
        child = watched([str(sweep), "check-pins", str(root), f"--senior={font}", f"--glyph-facts={facts}"])
        if child.returncode != 0 or child.killed:
            found.append(
                f"pins over {font.name}: {child.killed or child.stderr.decode(errors='replace')[:300]}"
            )
        outputs.append(child.stdout)
    if outputs[0] != outputs[1]:
        found.append("pins: the checker's output differs")
    return found, len(outputs[0])


def _shape(
    report: Report, args: argparse.Namespace, name: str, pairs: Sequence[tuple[str, Path, Path]], spec: Any
) -> None:
    """The `--sweep` comparisons of each (style, reference, candidate) pair: the alphabet's texts to `--max-length`, the cmap's texts, and `--random` longer texts, each in every acceptance configuration."""
    from engine.pipeline import conform

    out: Path = args.out
    corpora = [
        (out / "alphabet-texts.txt", _alphabet_texts(spec, out / "alphabet-texts.txt", args.max_length))
    ]
    corpora.append((out / "cmap-texts.txt", _cmap_texts(pairs[0][1], out / "cmap-texts.txt")))
    if args.random:
        corpora.append((out / "random-texts.txt", _random_texts(spec, out / "random-texts.txt", args.random)))
    for style, reference, candidate in pairs:
        for corpus, size in corpora:
            shaped = shaping_differences(
                args.sweep, reference, candidate, corpus, conform.ACCEPTANCE_CONFIGS, out
            )
            report.lines.append(
                f"shaping {name} {style}, {size} texts of {corpus.name} in each of {len(conform.ACCEPTANCE_CONFIGS)} configurations, both fonts: {len(shaped.differences)} configurations differ; {shaped.seconds:.0f} s in all, the longest child {shaped.longest:.1f} s, the largest {format_gb(shaped.peak_resident)} GB resident"
            )
            report.differences.extend(shaped.differences)
    for corpus, _size in corpora:
        corpus.unlink(missing_ok=True)


def _senior(args: argparse.Namespace, report: Report) -> None:
    from engine.pipeline import (
        compile_font,
        conform,
        emit_exec,
        glyph_chain_exec,
        readback_exec,
        run_build,
        spec_load,
    )
    from engine.pipeline import table as table_module
    from engine.pipeline.defects import read_allow

    build: Path = args.build
    out: Path = args.out
    spec = spec_load.load_default_spec()
    sources = compile_font.load_font_sources()
    stamps = {
        table_module.read_windows_head(build, config, cells_only=True)[0]
        for config in conform.SETTLEMENT_CONFIGS
    }
    if len(stamps) != 1:
        raise SystemExit(f"the heads under {build} carry the stamps {sorted(stamps)}, not one")
    request = glyph_chain_exec.request_document(
        spec,
        build,
        conform.SETTLEMENT_CONFIGS,
        stamps.pop(),
        namer_dots=run_build.namer_dot_glyphs(),
        allow=read_allow(run_build.CONTACT_ALLOW_YAML),
        answered=["glyph_facts"],
    )
    request["emit"] = emit_exec.emit_field(
        sources.midword_glyphs(), answered=["substitution", "cursive", "kern", "plan"]
    )
    ran = emit_exec.run(spec, request)
    assert ran.emission is not None and ran.emission.refused is None
    groups = ran.chain.glyphs
    glyphs = {
        **groups["cells"],
        **groups["bare"],
        **groups["copies"],
        **groups["cosmetic"],
        **groups["variation"],
        **groups["dots"],
    }
    sequences = ran.chain.variation_sequences
    live_regular, live_bold = build / "Senior-Regular.otf", build / run_build.BOLD_FONT
    out.mkdir(parents=True, exist_ok=True)

    python_reference(
        glyphs, sources, sequences, live_regular, out / "Python-Regular.otf", out / "Python-Bold.otf"
    )
    for style, live in (("Regular", live_regular), ("Bold", live_bold)):
        same = live.read_bytes() == (out / f"Python-{style}.otf").read_bytes()
        report.lines.append(
            f"the fontTools rebuild of Senior {style}: {'byte-identical to' if same else 'DIFFERENT from'} the build's"
        )
        if not same:
            report.differences.append(f"the fontTools rebuild of Senior {style} is not the build's bytes")

    glyph_files, names = font_data(spec_load.REPO_ROOT)
    regular, bold = out / "Senior-Regular.otf", out / "Senior-Bold.otf"
    compile_request = request_document(
        "senior",
        glyph_entries(glyphs.values()),
        variation_sequences=sequences,
        glyph_files=glyph_files,
        glyph_names=names,
        layout=compiled_layout(rune_feature_files(out, ran.emission.texts), out / "Senior.fea"),
        regular=regular,
        bold=bold,
    )
    (out / "senior-request.json").write_text(json.dumps(compile_request) + "\n")
    ran_compile = run_compile(compile_request, timings=True)
    if ran_compile.answer is None:
        report.differences.append(
            f"the compile failed: {ran_compile.child.killed or ran_compile.child.stderr.decode(errors='replace')}"
        )
        return
    child = ran_compile.child
    report.lines.append(
        f"the crate's compile of Senior Regular and Bold, layout and all: {child.seconds:.2f} s, {format_gb(child.peak_resident)} GB resident ; {' ; '.join(child.stderr.decode().split(chr(10))).strip(' ;')}"
    )
    for entry in ran_compile.answer["fonts"]:
        sizes = dict(entry["tables"])
        report.lines.append(
            f"  {entry['style']}: {entry['bytes']} bytes; "
            + ", ".join(f"{tag} {sizes.get(tag)}" for tag in ("CFF ", *LAYOUT_TAGS))
        )
    same_text = (out / "Senior.fea").read_bytes() == (build / "Senior.fea").read_bytes()
    report.lines.append(
        f"the feature file of Senior: {'byte-identical to' if same_text else 'DIFFERENT from'} the build's Senior.fea ({(out / 'Senior.fea').stat().st_size} bytes)"
    )
    if not same_text:
        report.differences.append("the crate's feature file of Senior is not the build's Senior.fea")
    for style, live in (("Regular", live_regular), ("Bold", live_bold)):
        comparison, rendered = _compare_child(live, out / f"Senior-{style}.otf")
        report.compared(f"the crate's Senior {style} against the build's", comparison)
        report.lines.append(f"rendering of Senior {style}: {len(rendered)} glyphs differ")
        report.differences.extend(rendered)

    summaries: list[dict[str, Any]] = []
    table_bytes: list[Any] = []
    plan_path = out / "plan.json"
    plan_path.write_text(ran.emission.texts["plan"])
    (out / "glyph-facts.json").write_text(ran.chain.texts["glyph_facts"])
    for name, fonts in (
        ("the build's Senior", (live_regular, live_bold)),
        ("the crate's Senior", (regular, bold)),
    ):
        readback_request = readback_exec.request_document(
            fonts[0],
            plan_path,
            bold=fonts[1],
            variation_sequences=sequences,
            coverage=(ran.chain.texts["glyph_facts"], list(spec.runes)),
        )
        request_path = out / "readback-request.json"
        request_path.write_text(json.dumps(readback_request) + "\n")
        child = watched([str(build_exec.BINARY), "readback", str(request_path)])
        if child.returncode != 0 or child.killed:
            report.differences.append(
                f"read-back of {name}: {child.killed or child.stderr.decode(errors='replace')}"
            )
            continue
        answer = readback_exec.decode(child.stdout, ReapedPeaks(None, None))
        summary = json.loads(answer.summary)
        summary.pop("font", None)
        summary.pop("bold", None)
        # The table's length is the serializer's, which lays out and shares objects its own way; every other figure of the budget is held equal.
        table_bytes.append(summary.get("checked", {}).get("gsub_budget", {}).pop("gsub_bytes", None))
        summaries.append(summary)
        report.lines.append(
            f"read-back of {name}: pass={answer.report['pass']}, divergences={answer.report['divergence_count']}, coverage={answer.coverage!r}, budget={json.dumps(summary.get('checked', {}).get('gsub_budget'))}, GSUB {table_bytes[-1]} bytes"
        )
        if not answer.report["pass"] or answer.coverage is not None:
            report.differences.append(f"read-back does not pass on {name}")
    if len(summaries) == 2:
        (out / "readback-summaries.json").write_text(json.dumps(summaries, indent=1) + "\n")
        if summaries[0] != summaries[1]:
            report.differences.append(
                "read-back's summaries of the two fonts differ past the font paths and GSUB's length"
            )
        else:
            report.lines.append(
                "read-back's summaries of the two fonts: equal but for the font paths and GSUB's length"
            )

    if args.sweep is not None:
        _shape(
            report,
            args,
            "Senior",
            [("Regular", live_regular, regular), ("Bold", live_bold, bold)],
            spec,
        )
        found, size = pin_differences(
            args.sweep, spec_load.REPO_ROOT, build / "Senior.glyph-facts.json", live_regular, regular
        )
        report.lines.append(
            f"pin checker over the crate's Senior: {size} bytes of output, {'identical' if not found else 'different'}"
        )
        report.differences.extend(found)

    if args.measure:
        python_out = out / "measure"
        python_out.mkdir(exist_ok=True)
        python = watched(
            [
                sys.executable,
                "-m",
                "engine.tools.compile_parity",
                "python-compile",
                str(out / "senior-request.json"),
                str(python_out),
            ]
        )
        report.lines.append(
            f"the Python compile, Regular and Bold, whole and then over its layout base: {python.stdout.decode().strip()} s after its imports, {python.seconds:.2f} s wall for the child, {format_gb(python.peak_resident)} GB resident{', ' + python.killed if python.killed else ''}"
        )


def _junior(args: argparse.Namespace, report: Report) -> None:
    from engine.pipeline import build_family, compile_font, spec_load

    out: Path = args.out / "junior"
    out.mkdir(parents=True, exist_ok=True)
    reference = out / "fonttools"
    written = build_family.build_mono_and_junior(reference, fonts=("junior",))
    regular_ref, bold_ref = written
    spec = build_family.load_family_spec()
    family = build_family.family_glyphs(spec)
    sources = compile_font.load_font_sources()
    (out / "junior-code.fea").write_text(build_family.junior_fea(spec, family, sources.midword_glyphs()))
    glyph_files, names = font_data(spec_load.REPO_ROOT)
    regular, bold = out / "Junior-Regular.otf", out / "Junior-Bold.otf"
    request = request_document(
        "junior",
        [
            {
                "name": key,
                "bitmap": list(record["bitmap"]),
                "y_offset": record.get("y_offset", 0),
                "advance_width": record.get("advance_width"),
            }
            for key, record in family.records.items()
        ],
        variation_sequences=family.sequences["junior"],
        glyph_files=glyph_files,
        glyph_names=names,
        layout=compiled_layout(out / "junior-code.fea", out / "Junior.fea"),
        regular=regular,
        bold=bold,
    )
    (out / "junior-request.json").write_text(json.dumps(request) + "\n")
    ran = run_compile(request, timings=True)
    if ran.answer is None:
        report.differences.append(
            f"the Junior compile failed: {ran.child.killed or ran.child.stderr.decode(errors='replace')}"
        )
        return
    report.lines.append(
        f"the crate's compile of Junior Regular and Bold, layout and all: {ran.child.seconds:.2f} s, {format_gb(ran.child.peak_resident)} GB resident"
    )
    for style, ref in (("Regular", regular_ref), ("Bold", bold_ref)):
        same_text = (out / "Junior.fea").read_bytes() == ref.with_suffix(".fea").read_bytes()
        report.lines.append(
            f"the feature file of Junior against the fontTools build's {style}: {'byte-identical' if same_text else 'DIFFERENT'}"
        )
        if not same_text:
            report.differences.append(
                f"the crate's feature file of Junior is not the fontTools build's {style}"
            )
    for style, ref, cand in (("Regular", regular_ref, regular), ("Bold", bold_ref, bold)):
        comparison, rendered = _compare_child(ref, cand)
        report.compared(f"the crate's Junior {style} against the fontTools build", comparison)
        report.lines.append(f"rendering of Junior {style}: {len(rendered)} glyphs differ")
        report.differences.extend(rendered)
    if args.sweep is not None:
        _shape(report, args, "Junior", [("Regular", regular_ref, regular), ("Bold", bold_ref, bold)], spec)


def main(argv: list[str] | None = None) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    if arguments[:1] == ["compare"] and len(arguments) == 3:
        reference, candidate = Path(arguments[1]), Path(arguments[2])
        comparison = compare(reference, candidate)
        rendering = rendering_differences(reference, candidate)
        print(
            json.dumps(
                {
                    "differences": comparison.differences,
                    "intended": comparison.intended,
                    "rendering": rendering,
                }
            )
        )
        return 0
    if arguments[:1] == ["python-compile"] and len(arguments) == 3:
        python_compile(Path(arguments[1]), Path(arguments[2]))
        return 0
    from engine.pipeline import run_build

    parser = argparse.ArgumentParser(
        description="Hold the crate's font compile over a build to the fontTools build of the same inputs."
    )
    parser.add_argument("--build", type=Path, default=run_build.OUT_DIR)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--sweep", type=Path, help="an ams-sweep binary, to compare shaping and the pins")
    parser.add_argument(
        "--max-length", type=int, default=3, help="the longest alphabet text `--sweep` shapes (default 3)"
    )
    parser.add_argument(
        "--random", type=int, default=0, help="how many random texts of 5 to 8 symbols `--sweep` shapes too"
    )
    parser.add_argument("--no-senior", action="store_true", help="compare Junior alone, with `--junior`")
    parser.add_argument("--junior", action="store_true")
    parser.add_argument("--measure", action="store_true")
    args = parser.parse_args(arguments)
    report = Report()
    if not args.no_senior:
        _senior(args, report)
    if args.junior:
        _junior(args, report)
    for line in report.lines:
        print(line)
    for line in report.differences:
        print(f"DIFFERENT: {line}")
    return 1 if report.differences else 0


if __name__ == "__main__":
    sys.exit(main())
