"""Build Mono and Junior, Regular and Bold, from the rune files and the non-Quikscript glyph files (`build_mono_and_junior`). The command that publishes the six shipped fonts into site/, engine/tools/build_fonts.py (`make all`), builds these two through it and takes Senior from run_build's build.

Mono and Junior read the spec (`load_family_spec`), the font's non-Quikscript part (the glyph files `compile_exec.font_data` names) and, for Mono, Departure Mono's glyphs and layout tables, and nothing else: no settlement table, so they build while the tables are stale or absent. `family_glyphs` turns the runes into glyph records beside the non-Quikscript ones, and `ams-build` compiles each font, Regular and Bold, in one request (`compile_exec.run`, `engine/build-blood/compile.blood`). A record keyed by a bare glyph name is a Mono drawing and one keyed `<name>.prop` a Junior drawing, as in the glyph files, so Junior takes a bare record only where no `.prop` record has its name.

- Each letter's Mono drawing is its rune's `mono:` block, and its Junior drawing its isolated cell (`geometry.isolated_cell`), drawn as the glyph chain draws Senior's raw cmap glyph (`engine/build-blood/mint.blood`). A ligature forms only in Senior, so neither font holds a ligature glyph, nor any glyph no text reaches.
- A variation sequence reaches the fonts its registry record's `fonts:` names (`model.ScriptRegistry.variation_sequences`) as a cmap format 14 entry. Its Junior glyph is drawn and named as Senior's (`surface.variation_plan`, `settle.cell_label`), and its Mono glyph, under the same name, is the stance's base bitmap, which must be `MONO_COLUMNS` wide.
- A letter whose unjoined cell a cosmetic set (`overlay: cosmetic`, ss06) redraws in Senior has its cosmetic copy in Junior, under the name Senior gives the copy of that cell (`model.cosmetic_copy_name`).

The registry decides each font's features. Mono carries none of its own: it takes Departure Mono's layout tables, remapped to its glyph order (`engine/build-blood/departure.blood`). Junior carries the registry's overlay sets, the cosmetic sets first and the isolated overlay (ss10) after them so that it wins: a cosmetic set substitutes each letter by its copy, and the isolated overlay every Junior glyph that is not a bare letter by its letter. Then the namer dot lowers before a Junior glyph of a rune in the `shorts` predicate class, except before a ZWNJ and after a mid-word glyph with no ZWNJ between them, by the rule shape Senior's emitter writes. Last come the runes' and the marks' kern records (`junior_kern`): no letter joins in Junior, so each stands as Senior sets its unjoined copy under ss10. `ams-build` writes that feature code from the parts `compile_exec.junior_features` gives it (`engine/build-blood/junior.blood`), after the Latin `kern`, `ccmp` and `mark` features.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from engine.pipeline import compile_exec, geometry, kern, kernel_exec, spec_load, surface
from engine.pipeline.model import (
    COSMETIC_OVERLAY,
    CellId,
    GlyphRecord,
    ResolvedSpec,
    cosmetic_copy_name,
    cosmetic_features,
    cosmetic_record,
)
from engine.pipeline.settle import cell_label
from engine.pipeline.table import BESIDE_KEYS, TABLE, Combinations, DecisionTable, JoinTable

REPO_ROOT = Path(__file__).resolve().parents[2]
FILE_PREFIXES = {
    "mono": "AbbotsMortonSpaceportMono",
    "junior": "AbbotsMortonSpaceportSansJunior",
    "senior": "AbbotsMortonSpaceportSansSenior",
}
STYLES = (("Regular", False), ("Bold", True))
MONO_COLUMNS = 5
ISOLATED_OVERLAY = "isolated"
SHORTS_CLASS = "shorts"


class FamilyBuildError(Exception):
    pass


def font_file_name(font: str, style: str) -> str:
    """The shipped file name of one font (`mono`, `junior` or `senior`) and style, `AbbotsMortonSpaceportSansJunior-Bold.otf` for Junior Bold."""
    return f"{FILE_PREFIXES[font]}-{style}.otf"


def load_family_spec(root: Path = REPO_ROOT) -> ResolvedSpec:
    """Load the rune files, the registry and the schemas under `root`. It refuses while the alphabet switch (`spec_load.RUNES_ENV`) is set, since the shipped fonts hold every rune."""
    if spec_load.switch_runes() is not None:
        raise FamilyBuildError(
            f"the alphabet switch ({spec_load.RUNES_ENV}) narrows the spec, and the shipped fonts hold every rune"
        )
    root = Path(root)
    return spec_load.load_spec(
        root / spec_load.DEFAULT_RUNES_DIR.relative_to(spec_load.REPO_ROOT),
        root / spec_load.DEFAULT_REGISTRY_PATH.relative_to(spec_load.REPO_ROOT),
        root / spec_load.DEFAULT_SCHEMA_DIR.relative_to(spec_load.REPO_ROOT),
    )


@dataclass(frozen=True)
class FamilyGlyphs:
    """What `family_glyphs` makes of the runes for Mono and Junior: the glyph records (`records`, keyed as the module docstring says), the letter each Junior Quikscript glyph draws (`letters`, where a bare letter names itself), each cosmetic set's substitutions from letter to copy (`cosmetic`), each font's variation sequences from selector to base code point to glyph (`sequences`), the unjoined cell that each letter and each cosmetic copy is kerned as in Junior (`cells`), and the drawing of each of those cells, named by its letter (`drawn`)."""

    records: Mapping[str, Mapping[str, Any]]
    letters: Mapping[str, str]
    cosmetic: Mapping[str, Mapping[str, str]]
    sequences: Mapping[str, Mapping[int, Mapping[int, str]]]
    cells: Mapping[str, CellId]
    drawn: Mapping[CellId, GlyphRecord]


def _glyph_record(rows: Iterable[str], y_offset: int) -> dict[str, Any]:
    record: dict[str, Any] = {"bitmap": list(rows)}
    if y_offset:
        record["y_offset"] = y_offset
    return record


def _drawn(record: GlyphRecord) -> dict[str, Any]:
    """A realized cell's glyph record: its bitmap and `y_offset`, without the anchors, which neither Mono nor Junior carries."""
    return _glyph_record(record.bitmap, record.y_offset)


def family_glyphs(spec: ResolvedSpec) -> FamilyGlyphs:
    """Turn the runes into Mono's and Junior's Quikscript glyphs, as the module docstring describes. Raises `FamilyBuildError` for a letter without a `mono:` drawing, for an alternate whose base bitmap Mono cannot draw in `MONO_COLUMNS`, and for a selector that reaches Mono but not Junior, whose Mono record Junior would take."""
    records: dict[str, dict[str, Any]] = {}
    letters: dict[str, str] = {}
    cosmetic: dict[str, dict[str, str]] = {}
    cells: dict[str, CellId] = {}
    drawn: dict[CellId, GlyphRecord] = {}
    every_cosmetic = cosmetic_features(spec)
    for name, rune in spec.runes.items():
        if rune.sequence or rune.codepoint is None:
            continue
        if rune.mono is None:
            raise FamilyBuildError(f"{name} has no `mono:` drawing for Mono")
        records[name] = _glyph_record(rune.mono.rows, rune.mono.y_offset)
        cell = cells[name] = geometry.isolated_cell(spec, name)
        drawn[cell] = geometry.realize(spec, surface.resolve_cell(spec, cell), name=name)
        records[f"{name}.prop"] = _drawn(drawn[cell])
        letters[name] = name
        unjoined = CellId(name, rune.default_stance, None, None, ())
        redrawn = cosmetic_record(spec, unjoined, every_cosmetic)
        if redrawn is not None:
            copy = cosmetic_copy_name(cell_label(spec, unjoined), redrawn.feature)
            records[f"{copy}.prop"] = _glyph_record(redrawn.bitmap.rows, redrawn.bitmap.y_offset)
            cosmetic.setdefault(redrawn.feature, {})[name] = copy
            letters[copy] = name
            cells[copy] = cell

    sequences: dict[str, dict[int, dict[int, str]]] = {"mono": {}, "junior": {}}
    for selector, entry in sorted(spec.registry.variation_sequences.items()):
        fonts = [font for font in sequences if font in entry.fonts]
        if not fonts:
            continue
        if "junior" not in fonts:
            raise FamilyBuildError(
                f"U+{selector:04X} reaches Mono but not Junior, and Junior would take its Mono glyphs as its own"
            )
        for rune_name, stance in entry.runes.items():
            rune = spec.runes[rune_name]
            assert rune.codepoint is not None, rune_name
            cell = CellId(rune_name, stance, None, None, ())
            glyph = cell_label(spec, cell)
            if "mono" in fonts:
                bitmap = rune.stances[stance].bitmap
                widths = sorted({len(row) for row in bitmap.rows})
                if widths != [MONO_COLUMNS]:
                    raise FamilyBuildError(
                        f"U+{selector:04X} selects {rune_name}'s {stance!r} in Mono, which draws it from the stance's base bitmap, but its rows are {', '.join(map(str, widths))} columns wide, not {MONO_COLUMNS}"
                    )
                records[glyph] = _glyph_record(bitmap.rows, bitmap.y_offset)
            plan, _drawing = surface.variation_plan(spec, cell)
            records[f"{glyph}.prop"] = _drawn(geometry.realize(spec, plan, name=glyph))
            letters[glyph] = rune_name
            for font in fonts:
                sequences[font].setdefault(selector, {})[rune.codepoint] = glyph
    return FamilyGlyphs(records, letters, cosmetic, sequences, cells, drawn)


def junior_kern(spec: ResolvedSpec, family: FamilyGlyphs) -> dict[str, Any]:
    """The resolution of the spec's kern records over Junior's glyphs, as a kern request carries it (`kern.lookup_document`): every letter and cosmetic copy beside every other and beside the kern glyphs, in the values Senior has between its unjoined copies under ss10. A glyph that a variation sequence selects is kerned before the word space alone, as in Senior, so it leads on a side of its own.

    The kernel resolves the records over a table's breaks (`kern.resolve`). Junior has no settlement table, so the one given here has no join row and lists every drawn cell beside every boundary, which makes each pair of them a break. The spec is given as narrowed, since most records are for joined forms and ligatures that Junior lacks, and a record that matches nothing is an error otherwise.

    On a narrowed spec the kernel reports no record that matches nothing and no two that conflict: Senior's build does. Where two records match the same pairs of Junior's and neither is written as the narrower, the first listed decides, which could be another than Senior's choice, so test/test_latin_letter_spacing.py holds Junior's spacing to Senior's. Raises `FamilyBuildError` for a resolution that breaks an invariant of the stage and for a kernel that does not build or cannot answer.
    """
    labels = frozenset(record.name for record in family.drawn.values())
    beside: dict[str, Any] = {key: labels for key in BESIDE_KEYS}
    masks = Combinations((), beside={key: (1,) * len(labels) for key in BESIDE_KEYS})
    table = DecisionTable(TABLE, combinations=masks, **beside), JoinTable(TABLE)
    try:
        resolution = kern.resolve(replace(spec, narrowed=True), table, family.drawn)
    except (kern.KernError, kern.KernInternalError) as error:
        raise FamilyBuildError(f"Junior's kerning does not resolve: {error}") from error
    except (kernel_exec.KernelBuildError, kernel_exec.KernelRunError) as error:
        raise FamilyBuildError(f"the kernel, which resolves Junior's kerning, failed: {error}") from error
    document = kern.lookup_document(resolution, family.drawn)
    for face, sides in (("leading", resolution.leading), ("following", resolution.following)):
        marks = {name: name for name in document["classes"][face] if name in spec.kern_glyphs}
        letters = {glyph: sides[cell].name for glyph, cell in family.cells.items()}
        document["classes"][face] = marks | letters
    selected = [glyph for glyph in family.letters if glyph not in family.cells]
    document["classes"]["leading"] |= {glyph: glyph for glyph in selected}
    return document


def build_mono_and_junior(
    out_dir: Path, fonts: Sequence[str] = ("mono", "junior"), root: Path = REPO_ROOT
) -> list[Path]:
    """Build the fonts `fonts` names of Mono and Junior, Regular and Bold, from the runes and glyph files under `root` into `out_dir` under their shipped file names, one compile request a font, and return the font paths. A font whose bytes are already on disk is left alone (`write_files` in `engine/build-blood/compile.blood`). Each request replaces its font's Regular and Bold together or not at all, but the fonts are compiled one after another, so a refusal of a later font leaves an earlier font's new files written. Raises `FamilyBuildError` for what `family_glyphs` and `junior_kern` refuse, `compile_exec.FontCompileError` for what the compile refuses, and `build_exec.RunError` for a binary that cannot answer."""
    if not fonts:
        return []
    out_dir, root = Path(out_dir), Path(root)
    out_dir.mkdir(parents=True, exist_ok=True)
    spec = load_family_spec(root)
    family = family_glyphs(spec)
    glyph_files, names = compile_exec.font_data(root)
    glyphs = compile_exec.family_entries(family.records)
    written: list[Path] = []
    for font in fonts:
        regular, bold = (out_dir / font_file_name(font, style) for style, _bold in STYLES)
        layout = (
            compile_exec.departure_layout(root)
            if font == "mono"
            else compile_exec.compiled_layout(compile_exec.junior_features(spec, family))
        )
        compile_exec.run(
            compile_exec.request_document(
                font,
                glyphs,
                variation_sequences=family.sequences[font],
                glyph_files=glyph_files,
                glyph_names=names,
                layout=layout,
                regular=regular,
                bold=bold,
            )
        )
        written += [regular, bold]
    return written
