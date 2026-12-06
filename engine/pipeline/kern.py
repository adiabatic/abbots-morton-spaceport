"""The kern stage: it resolves the runes' `kern:` records over the pairs of settled cells that do not join, and writes the coverage table `kern.tsv`. `emit_gpos.kern_plan` turns the resolution into the font's `kern` lookup, and the defect gates place each kerned break where the font draws it (`member_values`).

`run_build` calls `run_stage` once the tables exist and the cell glyphs are minted, before the defect gates. The resolution is the crate's: `resolve` hands the inputs below to one `resolve-kern` process (`kernel_exec.resolve_kern`) and decodes its answer into a `KernResolution`. That process collects the breaks (`engine/kernel-rs/src/kern_breaks.rs`), splits each rune's cells into sides (`engine/kernel-rs/src/kern_sides.rs`, **Sides.**), matches the records against the breaks and decides each break's value (`engine/kernel-rs/src/kern_records.rs`: **Matching and precedence.**, **Ligature inheritance.** and **Kern groups.**), and groups the breaks into facing pairs, raising the authoring errors (`engine/kernel-rs/src/kern_pairs.rs`, **Errors.**). Those modules' docs are the specification of each step. The stage's inputs:

- The spec's kern records (`model.KernBlock`), which `spec_load` parses and checks, and which the kernel's spec dump leaves out. A rune's `kern:` block sits beside its `policy:`, not in it, because policy shapes settlement and kerning reads settlement's result.
- The join tables of every settlement configuration, as the build parsed them from `joins-<config>.tsv`. The collection asserts over every row the invariant the design rests on (`kern_breaks::Collection::check_join_rows`): a row is a `break` exactly when its left cell has no live exit and its right cell has no live entry. A violation raises `KernInternalError` naming the row.
- The pairs a ZWNJ separates, which no join row records. Each configuration's windows head lists the cells settled immediately before a ZWNJ and the cells settled immediately after one (`table.DecisionTable.zwnj_before` and `zwnj_after`, from the crate's `fold::boundary_cells`), and every cell of the first set meets every cell of the second across a ZWNJ in some text, so the collection takes their product as that configuration's breaks (`kern_breaks::Collection::zwnj_breaks`). A cell after a ZWNJ is the `.locked` copy of a word-initial cell (or, for a rune with no entry on any stance, the word-initial cell itself), drawn and spaced as that cell is, so it lands on the following side its twin is on whenever both meet a break. A head that does not list the ZWNJ cells, or lists none on one side although the spec can settle a letter beside a ZWNJ (`kern_breaks::zwnj_reachable`), or a cell before a ZWNJ with a live exit or after one with a live entry, raises `KernInternalError`.
- The letters' ss10 copies (`run_build.mint_raw_glyphs`). Under the isolated overlay nothing forms or joins, so every ordered pair of letters is a break between their copies (`kern_breaks::Collection::ss10_breaks`). A copy is drawn from its letter's isolated cell (`geometry.isolated_cell`) with its anchors stripped, so the stage treats the copy as that cell: it is a member of the cell's sides, records match it as they match the cell, and its pairs carry each overlay configuration (`overlay_configs`). A copy whose isolated cell has a live exit would break that rule, and raises `KernInternalError`; no rune draws one.
- The realized glyph records, which give each cell its ink and its advance as `engine/pipeline/font_assembly.py` compiles them: the drawing's width plus `INK_X_OFFSET` blank pixels on each side, less the Senior tightening's pixel (`SENIOR_TIGHTENING`).

- The kern glyphs (`ResolvedSpec.kern_glyphs`): the punctuation marks the registry lists, each one cell of its own (`model.kern_glyph_cell`) with the drawing and the advance the loader gave it. The collection gives each its breaks with the letters (`kern_breaks::Collection::glyph_breaks`): the cells each configuration's windows head lists beside the run edge, since the font settles a letter beside a mark as it settles one there, or beside the namer dot for the dot's two glyphs, the cells beside a ZWNJ, and the overlay's source cells; and its breaks with the other marks, every one of which it meets in every configuration (`kern_breaks::mark_pairs`). A mark's own records live in its `KernGlyph.kern`, a record names one with `right.glyph`, and a mark is one side on each face, named by its glyph.
- The kern groups (`ResolvedSpec.kern_groups`): named sets of kern glyphs that share a kern list, which each member takes below its own (`engine/kernel-rs/src/kern_records.rs`).

**Side names** spell the keys a record would use, in brackets after the rune: `qsNo` for the rune as a whole, `qsNo[flipped]` for a stance, `qsGay[sole entry=baseline]` or `qsGay[sole exit=none]` for a state of a stance on the leading or the following side, and `qsTea[half exit=x-height bitmap=padded-left-1]` for a bound drawing (`Side.name`, and `kern_sides::Side::name` for the crate's messages and its order of the facing pairs). A side split off at the last level with no bound drawing keeps its state's name, so `qsOut_qsTea[sole entry=baseline]` beside `qsOut_qsTea[sole entry=baseline bitmap=low-bend]` is the state's cells less the bound ones.

**Facing pairs.** A facing pair is a leading side and a following side with at least one reachable break between their cells, in any settlement configuration, across a ZWNJ, or under the overlay. `resolve` keeps each one's configurations and its member cell pairs.

**`kern.tsv`** has a comment line, a column line, then one row per facing pair: the leading rune, the leading side's name, the following rune, the following side's name, `by` (0 when no record matches), the deciding record's provenance (empty when none, with ` (inherited)` after a record a ligature inherits, and comma-separated when one value comes from several records), the configurations that reach the pair (settlement configurations in table order, then the overlay), and which of the two sides is `mixed` (`leading`, `following`, both joined by a comma, or empty). Rows are sorted by the leading rune in code-point order with each ligature after its lead (`rune_order_key`), then the leading side's name, the following rune and the following side's name. The file is written only when its bytes change (`output_sink.write_output`).

**`kern-classes.json`** (`classes_document`, written by `write_classes` once read-back has passed) is the assignment the font was compiled from, in the form the conformance sweep reads: each glyph's leading side and following side by name, and every facing pair with its value, 0 included, as `[leading side, following side, by]`. The sweep checks every shaped break against it (`conform.KernSides`): a break between two glyphs whose sides form no facing pair there is a break the stage never reached, even when each glyph has its sides from other breaks.

`KernResolution` holds what a GPOS class assignment and the editor's inventory need: each settled cell's leading and following side, each `.ss10` copy's source cell, every facing pair with its value, deciders, configurations and members, the records `resolve` realized for overlay source cells no settlement reaches, and the breaks the crate collected (`Breaks`), whose by-reach maps the kern inventory reads. `glyph_sides` maps glyph names to sides, copies included, and `member_values` gives each member break of a kerned facing pair its value, which the defect gates place the pair at (`defects.run_gates`). `emit_gpos.kern_plan` builds the GPOS lookup's classes from them.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from engine.pipeline import geometry, kernel_exec, output_sink, surface
from engine.pipeline.model import (
    CellId,
    GlyphRecord,
    KernFollower,
    KernRecord,
    ResolvedSpec,
    cosmetic_copies,
    feature_config_token,
    is_kern_glyph_cell,
    kern_glyph_cell,
)
from engine.pipeline.settle import cell_label

KERN_TSV = "kern.tsv"
KERN_CLASSES_JSON = "kern-classes.json"
# The namer dot's two glyphs (`readback.NAMER_DOT_GLYPHS`): as kern glyphs they stand beside the cells settled beside the namer dot, where every other kern glyph stands beside the cells settled at the run edge (`kern_breaks::Collection::glyph_breaks`, whose `NAMER_DOT_GLYPH` and `NAMER_DOT_LOWERED_GLYPH` name them too).
NAMER_DOT_GLYPH = "periodcentered"
NAMER_DOT_LOWERED_GLYPH = "periodcentered.lowered"
# The predicate class whose runes the font lowers the namer dot before (`emit_gsub.emit_gsub`'s namer-dot stage, and the crate's `kern_breaks::SHORTS_CLASS`).
SHORTS_CLASS = "shorts"
KERN_CLASSES_FORMAT = "ams-kern-classes/2"
TSV_COMMENT = "# kern table: one row per facing pair (engine/pipeline/kern.py gives the columns)"
TSV_COLUMNS = ("leading", "leading_side", "following", "following_side", "by", "record", "configs", "mixed")

LEADING = "leading"
FOLLOWING = "following"
BREAK = "break"
INHERITED_MARK = " (inherited)"

INK_X_OFFSET = geometry.INK_X_OFFSET
# engine/pipeline/font_assembly.py trims this many pixels from a Quikscript letter's computed advance.
SENIOR_TIGHTENING = 1

Edge = tuple[tuple[int, int], ...]
CellPair = tuple[CellId, CellId]


class KernError(Exception):
    """The kern stage's authoring errors, `E-KERN-UNMATCHED`, `E-KERN-INCOMPARABLE` and `E-KERN-NARROWER`, collected over the whole spec. `issues` holds each one as a `(code, message)` pair, in the order they are reported."""

    def __init__(self, issues: Sequence[tuple[str, str]]):
        self.issues = tuple(issues)
        super().__init__("\n".join(f"{code}: {message}" for code, message in self.issues))


class KernInternalError(AssertionError):
    """An invariant the kern stage rests on does not hold: a join row that breaks while a facing side is live, or joins while one is not; a join row or a ZWNJ cell naming a cell no glyph was minted for; a windows head that lists no ZWNJ cells; a cell before a ZWNJ with a live exit or after one with a live entry; an ss10 copy drawn from a cell with a live side; or a crate whose break collection reads the overlay configurations otherwise than this module (`overlay_configs`). The crate checks each one and answers its message, which `resolve` raises as this."""


@dataclass(frozen=True)
class Side:
    """One side of a rune, as the crate splits a rune's cells into them (`kern_sides::refine`): its `facing` (`LEADING` or `FOLLOWING`) and the own-side keys that name it, each None where the side does not narrow it. `state` is the far-side state, the entry state of a leading side and the exit state of a following one. `mixed` marks a side whose cells differ in edge although no record can tell them apart."""

    rune: str
    facing: str
    stance: str | None = None
    state: str | None = None
    bitmap: str | None = None
    mixed: bool = field(default=False, compare=False)

    @property
    def name(self) -> str:
        keys = [] if self.stance is None else [self.stance]
        if self.state is not None:
            keys.append(f"{'entry' if self.facing == LEADING else 'exit'}={self.state}")
        if self.bitmap is not None:
            keys.append(f"bitmap={self.bitmap}")
        return f"{self.rune}[{' '.join(keys)}]" if keys else self.rune


@dataclass(frozen=True)
class Decider:
    """A record that decides a break's value, and whether the break's leading cell takes it from its ligature's trailing component."""

    record: KernRecord
    inherited: bool = False

    def __str__(self) -> str:
        return f"{self.record.provenance}{INHERITED_MARK if self.inherited else ''}"


@dataclass(frozen=True)
class FacingPair:
    """A leading side and a following side with at least one reachable break between their cells: the value its member breaks resolve to, the records that decide it (none when no record matches), the configurations that reach it, and its member cell pairs, sorted by label."""

    leading: Side
    following: Side
    by: int
    deciders: tuple[Decider, ...]
    configs: tuple[str, ...]
    members: tuple[CellPair, ...]

    @property
    def mixed(self) -> str:
        sides = [side.facing for side in (self.leading, self.following) if side.mixed]
        return ",".join(sides)


# How a break is reached: the two cells side by side in a text, across a ZWNJ, or under the overlay (the crate's `kern_breaks::Reach`). `Breaks.reached` keeps each reach's breaks, and the kern inventory names a facing pair's reaches with the same three words (`kern_inventory.REACHES`).
REACH_WORD = "word"
REACH_ZWNJ = "zwnj"
REACH_OVERLAY = "ss10"


@dataclass(frozen=True)
class Breaks:
    """The breaks the crate collects for `resolve` (`kern_breaks::Collection::collect`): every cell pair the stage resolves records over, with the configurations that reach it in the order they first do, in the order the crate found them (`merged`); the same breaks by how each is reached (`reached`, keyed by `REACH_WORD`, `REACH_ZWNJ` and `REACH_OVERLAY`), which the kern inventory reads; each ss10 copy's source cell by the copy's glyph name; and the glyph records realized for the source cells no settlement minted."""

    merged: Mapping[CellPair, Sequence[str]]
    reached: Mapping[str, Mapping[CellPair, Sequence[str]]]
    ss10_sources: Mapping[str, CellId]
    realized: Mapping[CellId, GlyphRecord]


@dataclass(frozen=True)
class KernResolution:
    """The stage's result: each cell's leading and following side (a cell is on a side only when it meets a break from that side), each overlay copy's source cell by the copy's glyph name, each cosmetic copy's source cell likewise (`model.cosmetic_copies`), every facing pair in `kern.tsv` order, and the breaks the crate collected (`breaks`, None for a resolution built otherwise), which the kern inventory reads for the same tables (`kern_inventory.find_witnesses`)."""

    leading: Mapping[CellId, Side]
    following: Mapping[CellId, Side]
    ss10_sources: Mapping[str, CellId]
    pairs: tuple[FacingPair, ...]
    realized: Mapping[CellId, GlyphRecord] = field(default_factory=dict)
    cosmetic_sources: Mapping[str, CellId] = field(default_factory=dict)
    breaks: Breaks | None = field(default=None, compare=False, repr=False)

    def glyph_sides(self, glyphs: Mapping[CellId, GlyphRecord]) -> tuple[dict[str, Side], dict[str, Side]]:
        """Return each glyph name's leading side and following side: the settled cells' glyphs under `glyphs`, each kern glyph under its own name, and each `.ss10` copy and each cosmetic copy under the sides of the cell it copies, so a copy kerns exactly as its cell does."""
        names = {cell: glyphs[cell].name for cell in glyphs}
        for cell in (*self.leading, *self.following):
            if is_kern_glyph_cell(cell):
                names[cell] = cell.rune
        leading = {names[cell]: side for cell, side in self.leading.items() if cell in names}
        following = {names[cell]: side for cell, side in self.following.items() if cell in names}
        for copy, source in (*self.ss10_sources.items(), *self.cosmetic_sources.items()):
            if source in self.leading:
                leading[copy] = self.leading[source]
            if source in self.following:
                following[copy] = self.following[source]
        return leading, following

    def member_values(self) -> dict[CellPair, int]:
        """Return each member break of every facing pair whose value is not 0, with that value."""
        return {member: pair.by for pair in self.pairs if pair.by for member in pair.members}


def _ink_rows(record: GlyphRecord) -> list[tuple[int, int, int]]:
    """Return (y, leftmost ink x, rightmost ink x) for each bitmap row of the record that has ink, in glyph-space y."""
    rows = []
    height = len(record.bitmap)
    for index, row in enumerate(record.bitmap):
        columns = [x for x, cell in enumerate(row) if cell == "#"]
        if columns:
            rows.append((record.y_offset + height - 1 - index, min(columns), max(columns)))
    return sorted(rows)


def advance(record: GlyphRecord) -> int:
    """Return the record's compiled advance in pixels: what engine/pipeline/font_assembly.py gives a Quikscript letter with no explicit advance, its widest row plus `INK_X_OFFSET` blank pixels on each side, less `SENIOR_TIGHTENING`. Settled cells never carry an explicit advance; a kern glyph's record does, the one the loader computed for it (`spec_load._load_kern_glyphs`), and its drawing sits `INK_X_OFFSET` pixels in as a letter's does."""
    if record.advance_width is not None:
        return record.advance_width
    width = max((len(row) for row in record.bitmap), default=0)
    return width + 2 * INK_X_OFFSET - SENIOR_TIGHTENING


def leading_edge(record: GlyphRecord) -> Edge:
    """Return the record's right-hand edge as a leading cell: for each row with ink, the pixels from its rightmost ink to the advance."""
    width = advance(record)
    return tuple((y, width - (INK_X_OFFSET + right + 1)) for y, _left, right in _ink_rows(record))


def following_edge(record: GlyphRecord) -> Edge:
    """Return the record's left-hand edge as a following cell: for each row with ink, the x of its leftmost ink, left bearing included."""
    return tuple((y, INK_X_OFFSET + left) for y, left, _right in _ink_rows(record))


def _rows(joins: object) -> Iterable:
    return getattr(joins, "rows", ())


def _joins_of(entry: object) -> object:
    return entry[1] if isinstance(entry, (tuple, list)) else entry


def _decision_of(entry: object) -> object | None:
    return entry[0] if isinstance(entry, (tuple, list)) else None


def _crate_inputs(
    spec: ResolvedSpec,
    tables: Mapping[str, object],
    glyphs: Mapping[CellId, GlyphRecord],
    ss10_copies: Mapping[str, str] | None,
) -> tuple[dict[str, CellId], dict[CellId, GlyphRecord], tuple]:
    """Return what the crate's kern subcommands read beside the spec: each ss10 copy's source cell, the glyph records realized for the sources no settlement minted, and the four request arguments `kernel_exec.resolve_kern` takes after the spec (the minted cells, the realized ones, each configuration's join rows and decision table, and each copy with its source cell's index)."""
    copies = ss10_copies or {}
    sources: dict[str, CellId] = {}
    for rune in spec.runes:
        copy = copies.get(rune)
        if copy is not None:
            sources[copy] = geometry.isolated_cell(spec, rune)
    realized: dict[CellId, GlyphRecord] = {}
    for source in sources.values():
        if source not in glyphs and source not in realized:
            realized[source] = geometry.realize(
                spec, surface.resolve_cell(spec, source), name=cell_label(spec, source)
            )
    position = {cell: index for index, cell in enumerate(glyphs)}
    position.update({cell: len(glyphs) + index for index, cell in enumerate(realized)})
    inputs = (
        list(glyphs.items()),
        list(realized.items()),
        [(config, _rows(_joins_of(entry)), _decision_of(entry)) for config, entry in tables.items()],
        [(copy, position[source]) for copy, source in sources.items()],
    )
    return sources, realized, inputs


def _check_configs(spec: ResolvedSpec, tables: Mapping[str, object], configs: Sequence[str]) -> None:
    """Raise `KernInternalError` unless the crate names the configurations this module names: the tables', then each overlay configuration not among them."""
    expected = tuple(dict.fromkeys([*tables, *overlay_configs(spec)]))
    if tuple(configs) != expected:
        raise KernInternalError(
            f"the crate's break collection names the configurations {', '.join(configs)} where the stage names {', '.join(expected)}; the two read the overlay configurations differently"
        )


def _breaks_of(
    answer: kernel_exec.KernBreaks, sources: Mapping[str, CellId], realized: Mapping[CellId, GlyphRecord]
) -> Breaks:
    return Breaks(
        merged=answer.merged,
        reached={REACH_WORD: answer.word, REACH_ZWNJ: answer.zwnj, REACH_OVERLAY: answer.overlay},
        ss10_sources=sources,
        realized=realized,
    )


def overlay_configs(spec: ResolvedSpec) -> tuple[str, ...]:
    """Return the configuration token of each feature the registry marks `overlay: isolated` (`model.isolated_overlay_active`), sorted: the configurations under which every pair of letters is a break between their ss10 copies. `conform.OVERLAY_CONFIGS` restates the same set, and `engine/test_conform.py` checks it against the registry; the crate's break collection reads the registry the same way (`kern_breaks::overlay_configs`), and `resolve` checks that the two agree."""
    return tuple(
        sorted(
            feature_config_token({tag})
            for tag, info in spec.registry.features.items()
            if info.overlay == "isolated"
        )
    )


def describe(record: KernRecord) -> str:
    """Return the record as one flow mapping in its keys' order, `by` last and `why` left out: the form the review server's kern routes show beside a value (`engine/review/kern_routes.py`), and the one the crate's errors quote a record in (`kern_records::describe`)."""

    def follower(atom: KernFollower) -> str:
        keys = []
        if atom.glyph:
            keys.append(
                f"glyph: {atom.glyph[0] if len(atom.glyph) == 1 else '[' + ', '.join(atom.glyph) + ']'}"
            )
        if atom.family:
            keys.append(
                f"family: {atom.family[0] if len(atom.family) == 1 else '[' + ', '.join(atom.family) + ']'}"
            )
        for key, value in (
            ("class", atom.klass),
            ("stance", atom.stance),
            ("exit", atom.exit),
            ("bitmap", atom.bitmap),
        ):
            if value is not None:
                keys.append(f"{key}: {value}")
        if atom.except_:
            keys.append(f"except: [{', '.join(follower(item) for item in atom.except_)}]")
        return "{" + ", ".join(keys) + "}"

    keys = [
        f"{key}: {value}"
        for key, value in (("stance", record.stance), ("entry", record.entry), ("bitmap", record.bitmap))
        if value is not None
    ]
    keys += [f"right: {follower(record.right)}", f"by: {record.by}"]
    return "{" + ", ".join(keys) + "}"


def rune_order_key(spec: ResolvedSpec, rune: str) -> tuple[int, ...]:
    """Return the code points of the rune's components, so the runes sort in code-point order with each ligature after the bare letter it leads. A component with no code point sorts after every one that has one, and a kern glyph after every rune, in the registry's order. The crate orders the facing pairs by the same key (`kern_pairs::rune_order_key`)."""
    if rune in spec.kern_glyphs:
        return (0x110000, list(spec.kern_glyphs).index(rune))
    sequence = spec.runes[rune].sequence if rune in spec.runes else None
    names = sequence or (rune,)
    key = []
    for name in names:
        info = spec.registry.families.get(name)
        codepoint = info.codepoint if info is not None else None
        if codepoint is None and name in spec.runes:
            codepoint = spec.runes[name].codepoint
        key.append(codepoint if codepoint is not None else 0x110000)
    return tuple(key)


def resolve(
    spec: ResolvedSpec,
    tables: Mapping[str, object],
    glyphs: Mapping[CellId, GlyphRecord],
    ss10_copies: Mapping[str, str] | None = None,
    *,
    cargo: bool = True,
) -> KernResolution:
    """Resolve the spec's kern records over the breaks of `tables` (the join rows' breaks and the pairs a ZWNJ separates), the overlay's pairs of `ss10_copies` and the kern glyphs' breaks, as the module docstring says, through the crate's `resolve-kern` (`kernel_exec.resolve_kern`), which collects the breaks and resolves the records in one process, and decode its answer into a `KernResolution` (`_resolution_of`). `tables` maps a configuration to its join table or to its `(decision, joins)` pair, as `run_build.build_tables` returns them, and a configuration handed a join table alone contributes no break beside a boundary; `glyphs` are the minted cells' glyph records, whose names are the labels the tables name cells by. Each letter `ss10_copies` maps to a copy has its isolated cell (`geometry.isolated_cell`) as the copy's source cell, realized here when no settlement minted it. With `cargo` false the crate binary a build left runs and cargo never does, as the review server's kern routes ask. Raises `KernError` with the authoring errors the crate reports, none of them on a narrowed spec (`engine/kernel-rs/src/kern_pairs.rs`'s **Errors.**), and `KernInternalError` with the crate's message when an invariant the stage rests on fails."""
    sources, realized, inputs = _crate_inputs(spec, tables, glyphs, ss10_copies)
    answer = kernel_exec.resolve_kern(spec, *inputs, cargo=cargo)
    return _resolution_of(spec, tables, glyphs, answer, sources, realized)


def _resolution_of(
    spec: ResolvedSpec,
    tables: Mapping[str, object],
    glyphs: Mapping[CellId, GlyphRecord],
    answer: kernel_exec.ResolvedKern,
    sources: Mapping[str, CellId],
    realized: Mapping[CellId, GlyphRecord],
) -> KernResolution:
    """Decode a `resolve-kern` answer into a `KernResolution`, raising in this order: an internal error, then configurations the crate names otherwise than this module (`_check_configs`), then the authoring errors. Each side becomes one `Side`, shared by every cell and pair that names it; each decider's record is the record at its position in `_all_records` order, which holds a record equal to the one the crate read; and the overlay sources, the realized records and the cosmetic copies' sources are this module's own."""
    if answer.internal is not None:
        raise KernInternalError(answer.internal)
    _check_configs(spec, tables, answer.breaks.configs)
    if answer.issues is not None:
        raise KernError(answer.issues)
    sides = [
        Side(rune, facing, stance, state, bitmap, mixed)
        for rune, facing, stance, state, bitmap, mixed in answer.sides
    ]
    records = _all_records(spec)
    every: dict[CellId, GlyphRecord] = dict(realized)
    for name, glyph in spec.kern_glyphs.items():
        every[kern_glyph_cell(name)] = glyph.record
    return KernResolution(
        leading={cell: sides[side] for cell, side in answer.leading},
        following={cell: sides[side] for cell, side in answer.following},
        ss10_sources=dict(sources),
        pairs=tuple(
            FacingPair(
                leading=sides[pair.leading],
                following=sides[pair.following],
                by=pair.by,
                deciders=tuple(Decider(records[record], inherited) for record, inherited in pair.deciders),
                configs=pair.configs,
                members=pair.members,
            )
            for pair in answer.pairs
        ),
        realized=every,
        cosmetic_sources=_cosmetic_sources(spec, glyphs),
        breaks=_breaks_of(answer.breaks, sources, realized),
    )


def _cosmetic_sources(spec: ResolvedSpec, glyphs: Mapping[CellId, GlyphRecord]) -> dict[str, CellId]:
    """Each cosmetic copy's source cell by the copy's glyph name (`model.cosmetic_copies`)."""
    return {
        copy: cell
        for copy, (cell, _record) in cosmetic_copies(
            spec, {cell: record.name for cell, record in glyphs.items()}
        ).items()
    }


def _all_records(spec: ResolvedSpec) -> list[KernRecord]:
    """Every kern record of the spec in the order the crate counts them (`kern_records::Records`), which a decider's record position indexes: each rune's block in the spec's order, then each kern glyph's in the registry's order, then each kern group's in the glyph file's order."""
    return [
        *(record for rune in spec.runes.values() for record in rune.kern.records),
        *(record for glyph in spec.kern_glyphs.values() for record in glyph.kern.records),
        *(record for group in spec.kern_groups.values() for record in group.kern.records),
    ]


def kern_tsv(resolution: KernResolution) -> str:
    """Return `kern.tsv`'s text, laid out as the module docstring says."""
    lines = [TSV_COMMENT, "\t".join(TSV_COLUMNS)]
    for pair in resolution.pairs:
        lines.append(
            "\t".join(
                (
                    pair.leading.rune,
                    pair.leading.name,
                    pair.following.rune,
                    pair.following.name,
                    str(pair.by),
                    ", ".join(str(decider) for decider in pair.deciders),
                    ",".join(pair.configs),
                    pair.mixed,
                )
            )
        )
    return "\n".join(lines) + "\n"


def classes_document(resolution: KernResolution, glyphs: Mapping[CellId, GlyphRecord]) -> dict:
    """Return `kern-classes.json`'s document, as the module docstring says, over the settled cells' glyphs `glyphs` and the `.ss10` copies."""
    leading, following = resolution.glyph_sides(glyphs)
    return {
        "format": KERN_CLASSES_FORMAT,
        "leading": {name: side.name for name, side in sorted(leading.items())},
        "following": {name: side.name for name, side in sorted(following.items())},
        "values": [[pair.leading.name, pair.following.name, pair.by] for pair in resolution.pairs],
    }


def write_classes(resolution: KernResolution, glyphs: Mapping[CellId, GlyphRecord], out_dir: Path) -> None:
    """Write `kern-classes.json` under `out_dir`, leaving the file in place when its bytes come out the same."""
    text = json.dumps(classes_document(resolution, glyphs), indent=1) + "\n"
    output_sink.write_output(Path(out_dir) / KERN_CLASSES_JSON, text, keep_if_equal=True)


def run_stage(
    spec: ResolvedSpec,
    tables: Mapping[str, object],
    glyphs: Mapping[CellId, GlyphRecord],
    out_dir: Path,
    ss10_copies: Mapping[str, str] | None = None,
) -> KernResolution:
    """Resolve the kern records (`resolve`) and write `kern.tsv` under `out_dir`, leaving the file in place when its bytes come out the same. Raises before writing anything when `resolve` does."""
    resolution = resolve(spec, tables, glyphs, ss10_copies)
    output_sink.write_output(Path(out_dir) / KERN_TSV, kern_tsv(resolution), keep_if_equal=True)
    return resolution
