"""Compile Senior.

`build_senior` (and `build_font`, which returns its path alone) passes `font_assembly.build_font` a glyph-data dict of glyph records (`engine/pipeline/glyph_records.py`) and the rune FEA as `quikscript_fea=`. Quikscript glyphs are keyed `<name>.prop` so the Senior build uses them as its proportional glyphs, and `engine/pipeline/font_assembly.py` trims one pixel from the advance of every glyph whose name starts with `qs` or `uniE6` (the Senior tightening). `font_assembly.build_font` returns the unsaved TTFont without layout tables and prints nothing, and this module compiles the features into it, packs it and writes the OTF, the `.fea` sidecar and the layout-base record itself. Nothing redirects stdout around the call, because a redirect swaps `sys.stdout` for the whole process: run_build's table-only branch writes its `[t]` and `[phase]` lines from another thread while the font compiles, and `engine/tools/console.py` resolves `sys.stdout` when each line is written.

The non-Quikscript part of the font is optional, so the tests that compile a font from a few runes run the same code path as the build. Without `FontSources` the font holds the rune glyphs, `space` and `uni200C`, named by `METADATA`. With them (`load_font_sources`) it is the whole Senior Regular: the glyph records of every `fingerprint.font_data_paths` file, the angle parentheses and `space` among them, with the rune pipeline's records winning where both name a glyph (the namer dot pair, `space`, `uni200C`); the metadata of glyph_data/metadata.yaml, so the name table is the shipped Senior's; and the Latin `kern`, `ccmp` and `mark` features, which `font_assembly.assemble_fea` writes ahead of the rune FEA. A Latin kern rule may not name a Quikscript glyph (`_names_a_rune`), since the runes' `kern:` blocks own every kern between rune glyphs, so `load_font_sources` refuses one. `variation_sequences` adds a cmap format 14 subtable (`add_variation_sequences`), from the variation glyphs the glyph chain minted (the build crate's, `engine/build-rs/src/mint.rs`). A `bold_path` also writes Bold beside Regular: the overstruck outlines, with Regular's packed GDEF, GSUB and GPOS bytes and its `usMaxContext` (`font_assembly.CompiledSeniorOTL`), so the two fonts shape alike by construction and the layout is compiled and packed once. Read-back checks both (`verify_bold` in engine/build-rs/src/readback_bold.rs).

**The layout base.** The features are compiled in two parts, each through feaLib over the Latin features and one part of the rune FEA (`RuneFea`): GDEF and GSUB from the base text, which is the substitution text and the `curs` feature, and GPOS from the positioning text, which is the `curs` feature and the kern lookup. A caller with one hand-written text compiles both parts from it. So no kern record reaches GDEF or GSUB: their bytes follow from the glyph order, the base text, the toolchain and this repository's code. Every compile writes a record beside the font (`layout_base_path`) holding the key over the first three (`layout_base_digest`), the sha256 of the two tables as saved, and the `usMaxContext` the GSUB alone gives. A later compile handed that font as `reuse_layout` takes the two tables from it as bytes when the record carries its own key and still describes the font (`reusable_layout`), compiles GPOS alone, and writes the font a compile of everything writes, byte for byte, in a small part of the time: nearly all of a compile is building, packing and serializing the settlement lookup. `run_build.kern_only_run` is the caller that passes one, since its Stage A record vouches for the code. The positioning text has to stand alone, so the compile refuses a GPOS lookup that uses a mark filtering set, which names GDEF's sets by an index the base text assigns.

Packing must happen before the first save. `pack_gsub.pack_font`, called with `dispatch`, writes the settlement lookup on the in-memory font as a dispatch on the glyph after the input: an outer lookup and nested lookups, each packed into shared-ClassDef format-2 subtables; that module's docstring says why. With follower prefer slots on (`kernel_exec.FOLLOWER_PREFER_SLOTS_DEFAULT`), the settlement lookup as feaLib compiles it, one format-3 subtable per rule, can overflow its own uint16 subtable-offset array (at about 6,400 merged rules). fontTools' overflow resolution cannot fix an overflow of that array, so a font holding that lookup unpacked cannot be saved at all. `build_senior` dispatches on every compile that builds GSUB, so conform tests one code path. Read-back (engine/build-rs/src/readback.rs) checks the dispatch in the written bytes and reports a failure when the subtable-offset or the LookupList offset headroom is below its floor (`SUBTABLE_OFFSET_HEADROOM_FLOOR`) or the largest packed group passes its ceiling (`GROUP_RULE_BYTES_CEILING`).

Between the dispatch and the save, `build_senior` measures every format-2 chained-context subtable in GSUB, those of the outer and nested settlement lookups among them (`_check_group_sizes`), and raises `GroupTooLargeError` when one holds more than `GROUP_RULE_BYTES_LIMIT` bytes of rule tables and of the context ClassDef arrays the pack wrote into it (`pack_gsub.group_sizes`), which lie in the same 16-bit offset space, so a build that jumps past read-back's ceiling in one edit fails in seconds. fontTools serializes GSUB through hb.repack, which can split GSUB type-4 subtables and GPOS PairPos and MarkBasePos subtables but not a chained-context one. Past the limit hb.repack raises `RepackerError` and fontTools falls back to its own serializer, whose `splitTable` has no entry for GSUB types 6 and 7 either: it marks one subtable or promotes one lookup to Extension per pass and recompiles the whole GSUB each time, for tens of minutes on the settlement lookup, before it raises `OTLOffsetOverflowError`. fontTools' `USE_HARFBUZZ_REPACKER` option cannot cut that short, because `tryPackingHarfbuzz` falls back whatever the option says. The limit sits under the measured boundary: with harfbuzz 12.3.2 as uharfbuzz 0.53.3 bundles it, one group added to the settlement lookup packed as one lookup (`pack_gsub.pack_lookup`) serialized at 64,800 bytes of rules, and groups of 65,880 bytes and more raised `RepackerError`. How hb.repack lays out the rest of the table can move that boundary somewhat, which read-back's ceiling leaves room for.
"""

from __future__ import annotations

import hashlib
import io
import json
import platform
from dataclasses import dataclass, field
from importlib import metadata as package_metadata
from pathlib import Path
from typing import TYPE_CHECKING, Any, Mapping, Sequence, cast

from engine.pipeline import fingerprint, pack_gsub
from engine.pipeline.model import GlyphRecord

REPO_ROOT = Path(__file__).resolve().parents[2]

if TYPE_CHECKING:
    from engine.pipeline.glyph_records import GlyphData, GlyphDef

GROUP_RULE_BYTES_LIMIT = 64_000
LAYOUT_TABLES = ("GDEF", "GSUB", "GPOS")
# The layout tables no kern record reaches, which the compile makes from `RuneFea.base` and a later compile may take from the font on disk (the module docstring's layout base).
BASE_TABLES = ("GDEF", "GSUB")
LAYOUT_BASE_FORMAT = "ams-layout-base/1"
# The selectors of a Latin kern rule that name glyphs or glyph families; a rule with a `qs` name in one of them kerns a rune glyph by name (`_names_a_rune`).
KERN_NAME_SELECTORS = ("left", "right", "left_family", "right_family", "left_stance", "right_stance")

METADATA = {
    "font_name": "AbbotsMortonSpaceportSenior",
    "version": 1.0,
    "units_per_em": 550,
    "pixel_size": 50,
    "ascender": 550,
    "descender": -150,
    "cap_height": 400,
    "x_height": 300,
}


class GroupTooLargeError(Exception):
    pass


class FontSourceError(Exception):
    pass


@dataclass(frozen=True)
class RuneFea:
    """The rune FEA in the three parts the compile reads apart: `substitution`, the text `emit_gsub` writes; `cursive`, the `curs` feature (`emit_gpos.emit_curs`); and `kern`, the kern lookup (`emit_gpos.emit_kern`), empty when no pair is kerned. `base` is what GDEF and GSUB are compiled from, `positioning` what GPOS is compiled from, and `text` the whole rune FEA, which the `.fea` sidecar holds."""

    substitution: str
    cursive: str
    kern: str = ""

    @property
    def base(self) -> str:
        return self.substitution + "\n" + self.cursive

    @property
    def positioning(self) -> str:
        return self.cursive + ("\n" + self.kern if self.kern else "")

    @property
    def text(self) -> str:
        return self.substitution + "\n" + self.positioning


@dataclass(frozen=True)
class LayoutBase:
    """GDEF and GSUB as a compile packed and saved them, keyed by tag, with a table that compile did not produce left out, and the `usMaxContext` the GSUB alone gives."""

    tables: dict[str, bytes]
    gsub_max_context: int


@dataclass(frozen=True)
class BuiltSenior:
    """What `build_senior` wrote: Regular's path, and whether its GDEF and GSUB are the reused layout base's bytes instead of a compile's."""

    path: Path
    layout_reused: bool


@dataclass(frozen=True)
class FontSources:
    """The non-Quikscript part of the full font, as `load_font_sources` reads it: the metadata, the glyph records keyed as the YAML keys them (`<name>.prop` for a proportional record), and the Latin kern rules."""

    metadata: Mapping[str, Any]
    glyphs: Mapping[str, Any]
    kerning: Mapping[str, Any]
    postscript_names: Mapping[str, int] = field(default_factory=dict)

    def compiled_names(self) -> dict[str, str]:
        """Each record's glyph name in the proportional font, keyed by its YAML key: a `.prop` record takes its base name, and a plain record whose name a `.prop` record also takes is left out, as `glyph_records.prepare_proportional_glyphs` does."""
        from engine.pipeline.glyph_records import get_base_glyph_name, is_proportional_glyph

        proportional = {get_base_glyph_name(key) for key in self.glyphs if is_proportional_glyph(key)}
        names: dict[str, str] = {}
        for key in self.glyphs:
            if is_proportional_glyph(key):
                names[key] = get_base_glyph_name(key)
            elif key not in proportional:
                names[key] = key
        return names

    def midword_glyphs(self) -> tuple[str, ...]:
        """The glyphs after which a `·` is a mid-word middot and not a namer dot: every glyph whose code point is an ASCII or Latin letter or digit (`font_assembly._is_orthodox_letter_or_digit`), sorted. `emit_gsub`'s namer-dot stage reads them as its mid-word exception."""
        from engine.pipeline.font_assembly import _is_orthodox_letter_or_digit, _resolve_codepoint

        postscript = dict(self.postscript_names)
        return tuple(
            sorted(
                name
                for name in set(self.compiled_names().values())
                if _is_orthodox_letter_or_digit(_resolve_codepoint(name, postscript))
            )
        )


def _names_a_rune(rule: Mapping[str, Any]) -> bool:
    """Whether a Latin kern rule names a Quikscript glyph or family in one of `KERN_NAME_SELECTORS`, as `{left_family: [qsHe], …}` would name `qsHe`. A rule with no left side (`leave-space-for-j`) names none, though it kerns every glyph before its right side."""
    return any(str(name).startswith("qs") for key in KERN_NAME_SELECTORS for name in rule.get(key) or ())


def _unnamed_glyphs(glyphs: Mapping[str, Any], postscript_names: Mapping[str, int]) -> list[str]:
    """Return the keys of `glyphs` whose name reaches no code point: the name the proportional fonts give the record (`glyph_records.get_base_glyph_name`), less any further suffix (`periodcentered` for `periodcentered.lowered.prop`), resolved as the cmap resolves it (`font_assembly._resolve_codepoint`). The cmap and the glyph order read that code point, so a name that reaches none leaves its glyph untyped and unordered."""
    from engine.pipeline.font_assembly import _resolve_codepoint
    from engine.pipeline.glyph_records import get_base_glyph_name

    names = dict(postscript_names)
    return [
        key
        for key in glyphs
        if _resolve_codepoint(get_base_glyph_name(str(key)).split(".")[0], names) is None
    ]


def load_font_sources(root: Path = REPO_ROOT) -> FontSources:
    """Read the non-Quikscript part of the full font from `fingerprint.font_data_paths` in its order, merged as `font_assembly.load_glyph_data` merges a directory. Raises `FontSourceError` when a file carries a top-level key no build reads (`load_glyph_data` refuses it), a glyph's name reaches no code point (`_unnamed_glyphs`), or a Latin kern rule names a rune glyph (`_names_a_rune`)."""
    from engine.pipeline.font_assembly import load_glyph_data, load_postscript_glyph_names

    metadata: dict[str, Any] = {}
    glyphs: dict[str, Any] = {}
    kerning: dict[str, Any] = {}
    postscript_names = load_postscript_glyph_names()
    *glyph_files, _postscript = fingerprint.font_data_paths(root)
    for path in glyph_files:
        try:
            data = load_glyph_data(path)
        except ValueError as error:
            raise FontSourceError(str(error)) from error
        unnamed = _unnamed_glyphs(data.get("glyphs") or {}, postscript_names)
        if unnamed:
            raise FontSourceError(
                f"{path.relative_to(root)}: the glyph names {', '.join(unnamed)} reach no code point: each name, less `.prop` and any other suffix, is `uniXXXX`, `uXXXXX`, one character, or a name postscript_glyph_names.yaml maps to its code point, so add the name there or rename the glyph `uniXXXX`"
            )
        if data.get("metadata"):
            metadata = dict(data["metadata"])
        glyphs.update(data.get("glyphs") or {})
        kerning.update(data.get("kerning") or {})
    naming = sorted(tag for tag, rule in kerning.items() if _names_a_rune(rule))
    if naming:
        raise FontSourceError(
            f"the Latin kern rules {', '.join(naming)} name a Quikscript glyph; the runes' `kern:` blocks own every kern between rune glyphs"
        )
    return FontSources(metadata=metadata, glyphs=glyphs, kerning=kerning, postscript_names=postscript_names)


def _check_group_sizes(font: Any) -> None:
    """Raise `GroupTooLargeError` when a format-2 chained-context subtable of the in-memory GSUB holds more than `GROUP_RULE_BYTES_LIMIT` bytes of rule tables and context ClassDef arrays (`pack_gsub.group_sizes`), the size hb.repack cannot serialize in one subtable."""
    if "GSUB" not in font:
        return
    order = {glyph: index for index, glyph in enumerate(font.getGlyphOrder())}
    for index, lookup in enumerate(font["GSUB"].table.LookupList.Lookup):
        for subtable, rules, arrays in pack_gsub.group_sizes(lookup, order):
            if rules + arrays > GROUP_RULE_BYTES_LIMIT:
                raise GroupTooLargeError(
                    f"GSUB lookup {index} subtable {subtable} holds {rules:,} bytes of format-2 rules and {arrays:,} bytes of context ClassDef arrays, over the {GROUP_RULE_BYTES_LIMIT:,} bytes hb.repack can serialize in one chained-context subtable"
                )


def _rune_records(glyphs: Mapping) -> dict[str, GlyphDef | None]:
    records: dict[str, GlyphDef | None] = {}
    for record in glyphs.values():
        assert isinstance(record, GlyphRecord)
        key = f"{record.name}.prop" if record.name.startswith("qs") else record.name
        definition: GlyphDef = {}
        if record.bitmap:
            definition["bitmap"] = list(record.bitmap)
        if record.y_offset:
            definition["y_offset"] = record.y_offset
        if record.advance_width is not None:
            definition["advance_width"] = record.advance_width
            if not record.bitmap:
                definition["bitmap"] = []
        records[key] = definition
    if "space" not in records:
        records["space"] = {"bitmap": [], "advance_width": 7}
    if "uni200C" not in records:
        records["uni200C"] = {"bitmap": [], "advance_width": 0}
    return records


def _glyph_data(glyphs: Mapping, sources: FontSources | None = None) -> GlyphData:
    records = _rune_records(glyphs)
    metadata: dict[str, Any] = dict(METADATA)
    kerning: dict[str, Any] = {}
    if sources is not None:
        metadata = dict(sources.metadata)
        kerning = dict(sources.kerning)
        supplied = {key.removesuffix(".prop") for key in records}
        compiled = sources.compiled_names()
        latin = {key: sources.glyphs[key] for key, name in compiled.items() if name not in supplied}
        records = {**latin, **records}
    return {"metadata": metadata, "glyphs": records, "kerning": kerning}


def _cmap14(variation_sequences: Mapping[int, Mapping[int, str]]) -> Any:
    """The cmap format 14 subtable mapping each (base code point, selector) pair to its glyph, in code point order, or None when there is no sequence."""
    from fontTools.ttLib.tables._c_m_a_p import cmap_format_14

    uvs = {
        selector: sorted(mapping.items())
        for selector, mapping in sorted(variation_sequences.items())
        if mapping
    }
    if not uvs:
        return None
    subtable = cmap_format_14(14)
    subtable.platformID = 0  # pyright: ignore[reportAttributeAccessIssue]
    subtable.platEncID = 5  # pyright: ignore[reportAttributeAccessIssue]
    subtable.language = 0
    subtable.cmap = {}
    subtable.uvsDict = uvs
    return subtable


def add_variation_sequences(font: Any, variation_sequences: Mapping[int, Mapping[int, str]] | None) -> None:
    """Append the cmap format 14 subtable of `variation_sequences` (selector to base code point to glyph name) to the font's cmap, when there is a sequence. `build_family` adds Mono's and Junior's sequences through it too."""
    subtable = _cmap14(variation_sequences or {})
    if subtable is not None:
        font["cmap"].tables.append(subtable)


def _saved(font: Any) -> bytes:
    buffer = io.BytesIO()
    font.save(buffer)
    return buffer.getvalue()


def _layout_of(data: bytes) -> Any:
    """The packed layout tables of a saved font, as the bytes it holds them in, and its `usMaxContext`, in the form `font_assembly.build_font(senior_otl=…)` writes into another font."""
    from engine.pipeline.font_assembly import CompiledSeniorOTL
    from fontTools.ttLib import TTFont

    font = TTFont(io.BytesIO(data), lazy=True)
    try:
        reader = cast(Any, font.reader)
        tables = {tag: reader[tag] for tag in LAYOUT_TABLES if tag in reader}
        return CompiledSeniorOTL(
            tables, font["OS/2"].usMaxContext
        )  # pyright: ignore[reportAttributeAccessIssue]
    finally:
        font.close()


def layout_base_path(font_path: Path) -> Path:
    """Where the layout-base record of the font at `font_path` is kept: beside it, as `<stem>.layout-base.json`."""
    font_path = Path(font_path)
    return font_path.with_name(font_path.stem + ".layout-base.json")


def layout_base_digest(glyph_order: Sequence[str], base_code: str | None) -> str:
    """The key of a layout base: everything GDEF's and GSUB's bytes follow from but this repository's own code, which is the glyph order, the assembled feature text they are compiled from (the Latin features and `RuneFea.base`), and the Python, fontTools and uharfbuzz versions that compile and serialize them. A caller that reuses a base vouches for the code (`build_senior`)."""
    digest = hashlib.sha256()
    for part in (
        LAYOUT_BASE_FORMAT,
        platform.python_version(),
        package_metadata.version("fonttools"),
        package_metadata.version("uharfbuzz"),
        json.dumps(list(glyph_order)),
        base_code or "",
    ):
        data = part.encode()
        digest.update(len(data).to_bytes(8, "big"))
        digest.update(data)
    return digest.hexdigest()


def reusable_layout(prior: Path | None, digest: str) -> LayoutBase | None:
    """Return the layout base of the font at `prior` when the record beside it (`layout_base_path`) carries `digest` and the font holds exactly the tables the record names, each with the sha256 the record gives, and None otherwise. The record is written after its font, so a font replaced without its record fails the sha256 comparison unless its tables are the recorded ones anyway."""
    if prior is None:
        return None
    try:
        record = json.loads(layout_base_path(prior).read_text())
    except OSError, ValueError:
        return None
    if (
        not isinstance(record, dict)
        or record.get("format") != LAYOUT_BASE_FORMAT
        or record.get("digest") != digest
    ):
        return None
    hashes, context = record.get("tables"), record.get("gsub_max_context")
    if not isinstance(hashes, dict) or not isinstance(context, int) or not set(hashes) <= set(BASE_TABLES):
        return None
    from fontTools.ttLib import TTFont, TTLibError

    try:
        font = TTFont(str(prior), lazy=True)
    except OSError, TTLibError:
        return None
    try:
        reader = cast(Any, font.reader)
        if {tag for tag in BASE_TABLES if tag in reader} != set(hashes):
            return None
        tables = {tag: reader[tag] for tag in BASE_TABLES if tag in hashes}
    finally:
        font.close()
    if any(hashlib.sha256(data).hexdigest() != hashes[tag] for tag, data in tables.items()):
        return None
    return LayoutBase(tables, context)


def _fea_texts(fea: str | RuneFea) -> tuple[str, str, str]:
    """The whole rune FEA, the text GDEF and GSUB are compiled from, and the text GPOS is compiled from. A plain string is all three, so a caller with one hand-written text compiles every table from it."""
    if isinstance(fea, RuneFea):
        return fea.text, fea.base, fea.positioning
    return fea, fea, fea


def _compile_features(font: Any, code: str | None, tables: frozenset[str]) -> Any:
    """Compile `tables` from the feature text `code` into `font` through feaLib, and return the builder, or None when there is no text."""
    if code is None:
        return None
    from fontTools.feaLib.builder import Builder

    builder = Builder(font, io.StringIO(code))
    builder.build(tables=tables)
    return builder


def _install(font: Any, tag: str, data: bytes) -> None:
    from fontTools.ttLib.tables.DefaultTable import DefaultTable

    table = DefaultTable(tag)
    table.data = data
    font[tag] = table


def build_senior(
    glyphs: Mapping,
    fea: str | RuneFea,
    out_path: Path,
    sources: FontSources | None = None,
    variation_sequences: Mapping[int, Mapping[int, str]] | None = None,
    bold_path: Path | None = None,
    fea_path: Path | None = None,
    reuse_layout: Path | None = None,
) -> BuiltSenior:
    """Compile `glyphs` and the rune FEA `fea` into the OTF at `out_path`, its FEA sidecar at `fea_path` (by default `out_path` with a `.fea` suffix) and its layout-base record (`layout_base_path`), and Bold at `bold_path` when one is given. With `sources` the font is the whole Senior (the module docstring says what that adds); without them it holds the rune glyphs alone. `variation_sequences` maps each selector to its base code points' glyphs.

    `reuse_layout` names a font an earlier call wrote. When its layout base has this compile's key (`reusable_layout`), its GDEF and GSUB bytes go into the font as they are, and only GPOS is compiled; otherwise the call compiles everything, as it does with no `reuse_layout`. The key leaves out this repository's code, so only a caller that knows the code has not changed since that font was compiled passes one (`run_build.kern_only_run`, through its Stage A record).
    """
    from engine.pipeline import font_assembly as builder
    from engine.pipeline.glyph_records import CompiledGlyphSet, compile_glyph_records
    from fontTools.feaLib.builder import Builder

    text, base_text, positioning_text = _fea_texts(fea)
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    glyph_data = _glyph_data(glyphs, sources)
    compiled = CompiledGlyphSet(compile_glyph_records(glyph_data, "senior"))
    # An empty `senior_otl` leaves the font without layout tables and with a `usMaxContext` of 0, for the compiles below.
    font = builder.build_font(
        glyph_data,
        variant="senior",
        quikscript_fea=text,
        compiled=compiled,
        senior_otl=builder.CompiledSeniorOTL({}, 0),
    )

    try:
        latin = cast(str, getattr(font, "_latin_fea"))
        base_code = builder.assemble_fea(latin, base_text)
        positioning_code = builder.assemble_fea(latin, positioning_text)
        digest = layout_base_digest(font.getGlyphOrder(), base_code)
        base = reusable_layout(reuse_layout, digest)
        os2 = cast(Any, font["OS/2"])
        if base is None:
            _compile_features(font, base_code, Builder.supportedTables - {"GPOS"})
            # feaLib has set `usMaxContext` over the GSUB it built, and left the 0 when it built none.
            gsub_max_context = os2.usMaxContext
        else:
            if "GDEF" in base.tables:
                _install(font, "GDEF", base.tables["GDEF"])
            gsub_max_context = base.gsub_max_context
        positioned = _compile_features(font, positioning_code, frozenset({"GPOS"}))
        if positioned is not None and positioning_code != base_code and positioned.markFilterSets_:
            raise FontSourceError(
                "a GPOS lookup uses a mark filtering set, which it names by its index among GDEF's sets; GDEF is compiled from another text than GPOS (`RuneFea`), which may number the sets otherwise, so the compile refuses it"
            )
        # feaLib has set `usMaxContext` over the tables that are in the font as tables: both on a full compile, GPOS alone beside a reused base, whose GSUB goes in as bytes below.
        os2.usMaxContext = max(os2.usMaxContext, gsub_max_context)
        add_variation_sequences(font, variation_sequences)
        if base is None:
            pack_gsub.pack_font(font, dispatch=True)
            _check_group_sizes(font)
        elif "GSUB" in base.tables:
            _install(font, "GSUB", base.tables["GSUB"])
        regular = _saved(font)
        layout = _layout_of(regular)
        builder._write_if_changed(out_path, regular)
        fea_code = cast(str, getattr(font, "_fea_code"))
        builder._write_if_changed(fea_path or out_path.with_suffix(".fea"), (fea_code + "\n").encode())
        record = {
            "format": LAYOUT_BASE_FORMAT,
            "digest": digest,
            "gsub_max_context": gsub_max_context,
            "tables": {
                tag: hashlib.sha256(layout.tables[tag]).hexdigest()
                for tag in BASE_TABLES
                if tag in layout.tables
            },
        }
        builder._write_if_changed(layout_base_path(out_path), (json.dumps(record, indent=2) + "\n").encode())
    finally:
        font.close()

    if bold_path is not None:
        bold = builder.build_font(
            glyph_data,
            variant="senior",
            bold=True,
            quikscript_fea=text,
            compiled=compiled,
            senior_otl=layout,
        )
        try:
            add_variation_sequences(bold, variation_sequences)
            builder._write_if_changed(Path(bold_path), _saved(bold))
        finally:
            bold.close()

    return BuiltSenior(out_path, base is not None)


def build_font(
    glyphs: Mapping,
    fea: str | RuneFea,
    out_path: Path,
    sources: FontSources | None = None,
    variation_sequences: Mapping[int, Mapping[int, str]] | None = None,
    bold_path: Path | None = None,
    fea_path: Path | None = None,
) -> Path:
    """Compile the font as `build_senior` does with no layout base to reuse, and return `out_path`."""
    return build_senior(
        glyphs,
        fea,
        out_path,
        sources=sources,
        variation_sequences=variation_sequences,
        bold_path=bold_path,
        fea_path=fea_path,
    ).path
