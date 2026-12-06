"""The kern stage: it resolves the runes' `kern:` records over the pairs of settled cells that do not join, and writes the coverage table `kern.tsv`. `emit_gpos.kern_plan` turns the resolution into the font's `kern` lookup, and the defect gates place each kerned break where the font draws it (`member_values`).

`run_build` calls `run_stage` once the tables exist and the cell glyphs are minted, before the defect gates. The crate collects the breaks from the inputs below (`collect_breaks`, through `kernel_exec.kern_breaks` and the crate's `kern_breaks` module), and this module resolves the records over them. Its inputs:

- The spec's kern records (`model.KernBlock`), which `spec_load` parses and checks, and which the kernel's spec dump leaves out. A rune's `kern:` block sits beside its `policy:`, not in it, because policy shapes settlement and kerning reads settlement's result.
- The join tables of every settlement configuration, as the build parsed them from `joins-<config>.tsv`. The collection asserts over every row the invariant the design rests on (`kern_breaks::Collection::check_join_rows`): a row is a `break` exactly when its left cell has no live exit and its right cell has no live entry. A violation raises `KernInternalError` naming the row.
- The pairs a ZWNJ separates, which no join row records. Each configuration's windows head lists the cells settled immediately before a ZWNJ and the cells settled immediately after one (`table.DecisionTable.zwnj_before` and `zwnj_after`, from the crate's `fold::boundary_cells`), and every cell of the first set meets every cell of the second across a ZWNJ in some text, so the collection takes their product as that configuration's breaks (`kern_breaks::Collection::zwnj_breaks`). A cell after a ZWNJ is the `.locked` copy of a word-initial cell (or, for a rune with no entry on any stance, the word-initial cell itself), drawn and spaced as that cell is, so it lands on the following side its twin is on whenever both meet a break. A head that does not list the ZWNJ cells, or lists none on one side although the spec can settle a letter beside a ZWNJ (`kern_breaks::zwnj_reachable`), or a cell before a ZWNJ with a live exit or after one with a live entry, raises `KernInternalError`.
- The letters' ss10 copies (`run_build.mint_raw_glyphs`). Under the isolated overlay nothing forms or joins, so every ordered pair of letters is a break between their copies (`kern_breaks::Collection::ss10_breaks`). A copy is drawn from its letter's isolated cell (`geometry.isolated_cell`) with its anchors stripped, so the stage treats the copy as that cell: it is a member of the cell's sides, records match it as they match the cell, and its pairs carry each overlay configuration (`overlay_configs`). A copy whose isolated cell has a live exit would break that rule, and raises `KernInternalError`; no rune draws one.
- The realized glyph records, which give each cell its ink and its advance as `engine/pipeline/font_assembly.py` compiles them: the drawing's width plus `INK_X_OFFSET` blank pixels on each side, less the Senior tightening's pixel (`SENIOR_TIGHTENING`).

- The kern glyphs (`ResolvedSpec.kern_glyphs`): the punctuation marks the registry lists, each one cell of its own (`model.kern_glyph_cell`) with the drawing and the advance the loader gave it. The collection gives each its breaks with the letters (`kern_breaks::Collection::glyph_breaks`): the cells each configuration's windows head lists beside the run edge, since the font settles a letter beside a mark as it settles one there, or beside the namer dot for the dot's two glyphs, the cells beside a ZWNJ, and the overlay's source cells; and its breaks with the other marks, every one of which it meets in every configuration (`kern_breaks::mark_pairs`). A mark's own records live in its `KernGlyph.kern`, a record names one with `right.glyph`, and a mark is one side on each face, named by its glyph.
- The kern groups (`ResolvedSpec.kern_groups`): named sets of kern glyphs that share a kern list, which each member takes below its own (**Kern groups.**).

**Sides.** A rune's leading cells are those on the left of some break, and its following cells those on the right of one. A leading cell's facing edge is, for each bitmap row with ink, the distance from its rightmost ink to its advance edge; a following cell's is, for each such row, the x of its leftmost ink, left bearing included (`leading_edge`, `following_edge`). `refine_sides` splits one rune's cells on one side top down, so every side is named by the record grammar: when every cell has one edge, the rune is one side; otherwise each stance whose cells share an edge is a side; otherwise each far-side state of the stance (the entry state for a leading cell, the exit state for a following cell, a height or `none`) whose cells share an edge is a side; otherwise each bound drawing of that state (the drawing the cell's last `bind` adjustment names, a `padded-left-N` copy among them, or none) is a side. A side whose cells still differ after the last split differs only in an extension, contraction or trim amount, which no record can name, and is flagged `mixed`. On a narrowed spec a rune's cells are also split where a record tells them apart (**Errors.**).

**Side names** spell the keys a record would use, in brackets after the rune: `qsNo` for the rune as a whole, `qsNo[flipped]` for a stance, `qsGay[sole entry=baseline]` or `qsGay[sole exit=none]` for a state of a stance on the leading or the following side, and `qsTea[half exit=x-height bitmap=padded-left-1]` for a bound drawing. A side split off at the last level with no bound drawing keeps its state's name, so `qsOut_qsTea[sole entry=baseline]` beside `qsOut_qsTea[sole entry=baseline bitmap=low-bend]` is the state's cells less the bound ones.

**Facing pairs.** A facing pair is a leading side and a following side with at least one reachable break between their cells, in any settlement configuration, across a ZWNJ, or under the overlay. `resolve` keeps each one's configurations and its member cell pairs.

**Matching and precedence.** A record in rune R's block matches a break when the left cell is R's and fits the record's `stance`, `entry` and `bitmap`, and the right cell fits `right`: its `family` and `class` (a predicate class, or a group of the record's own rune, by the loader's resolved membership), its settled `stance`, its `exit` state and its bound drawing, and none of its `except` entries. A right-facing family is literal, so a ligature follower is named explicitly. A `right.glyph` matches the kern glyphs it names and nothing else, and a `right` without one matches no kern glyph. A record's match set is every break it matches, the breaks it reaches through an inheriting ligature included. Among the records that match a break, the one whose match set lies inside every other's decides, and values never add. Two matching records with different values whose match sets are equal, or neither of which lies inside the other, are `E-KERN-INCOMPARABLE`; two with one value never conflict, and either may be reported as the decider. A narrowed spec's breaks are not the whole alphabet's. It lacks some, so two records whose breaks nest over the whole alphabet can match the same breaks over a small alphabet that lacks the runes or the cells only the broader one matches. It can also reach breaks the whole alphabet never does: an alphabet that keeps two letters and leaves out their ligature settles them side by side, so its breaks can stop nesting two records, or nest them the other way round. So on a narrowed spec a record also takes precedence over another when its keys put its match set inside the other's (`_Matcher.keys_inside`). The keys compare a cell's values only with the values they name, so every cell any alphabet settles fits two records as one of the cells their keys tell apart does, and a record whose match set lies inside another's over those cells has its breaks inside or level with the other's over the whole alphabet: the narrowed spec picks the record the whole alphabet picks wherever that build kerns the break. Two records whose keys do not nest are ordered over the whole alphabet only by which cells it settles, which a narrowed spec cannot know. It orders them by its own breaks, as the whole alphabet does wherever its breaks are among the whole alphabet's, and when its breaks do not nest them either, the record listed first decides, with every other record left that gives its value. So a narrowed spec kerns a break unlike the whole alphabet only through two records whose keys do not nest, where its own breaks order them the other way round, which takes a break the whole alphabet never reaches, or do not order them and the whole alphabet's pick is not listed first.

**Ligature inheritance.** A ligature stance in its `KernBlock.inherits` (the stances `outgoing.stance` maps, explicitly or by default) takes the kern records of the trailing component that name that component stance or no stance and set neither `entry` nor `bitmap`. They apply to the ligature stance's own leading cells and keep their `right`. Every record of the ligature's own block outranks every inherited one: inherited records are consulted at a break only when no own record matches it. A stance that opts out with `outgoing: {exception: …}` inherits nothing. The trailing component's own block is the one read, so a ligature does not pass on what it inherits.

**Kern groups.** A kern glyph takes the records of every group that holds it (`model.KernGroup`), each matched against the breaks the glyph leads as its own records are. Its own records outrank every group's, and a narrower group's outrank a broader one's (`_group_tiers`; the loader makes two groups that share a mark nest): a tier's records are consulted at a break only when no record of an earlier tier matches it, as a ligature's inherited records are. A group record's match set is every break it matches under any member, so it is `E-KERN-UNMATCHED` only when it matches none.

**Errors.** A record that matches no break is `E-KERN-UNMATCHED`, unless none of the runes its `right` can name is in the spec (`_Matcher.nameable`), or the spec is narrowed. A spec holding the whole store holds every family a record can name, so on it the first exemption covers only a record whose `class` has no member among its families, or no member at all when it names none. On a narrowed spec (`model.ResolvedSpec.narrowed`) the stage reports no record unmatched: a small alphabet can lack a cell a record names, or the letters that bring two named cells to one break, and the whole alphabet's build is the one that reports a stale record. `spec_load.load_spec` builds every spec with `narrowed` false, and a full-alphabet build runs on the spec it builds, so a full-alphabet build never takes that exemption. `E-KERN-UNMATCHED` and `E-KERN-INCOMPARABLE` are collected and raised together as one `KernError`. A facing pair whose member cell pairs resolve to different values is `E-KERN-NARROWER`, raised as a `KernError` of its own once those two are clear: a record that tells apart cells sharing one facing edge is narrower than a facing pair, which no record may be. A narrowed spec's sides can be coarser than the whole alphabet's, because the split reads the edges of only the cells its alphabet reaches: ·See's curled-over and normal stances share their left edge, so in an alphabet without the letters its straighter and straightest stances exit toward, ·See is one following side, and a record that names its curled-over stance, a side of the whole alphabet, gives that one side two values. So on a narrowed spec the stage first splits each side whose cells some facing pair's breaks take different values across one level further down the top-down split, as though their edges differed, and again until no facing pair's breaks differ (`_narrowed_sides`). Split down to its bound drawings, a side holds no two cells a record can tell apart, so on a narrowed spec no record is reported narrower, and the whole alphabet's build is the one that reports one. Nor does a narrowed spec report two records incomparable: its precedence (**Matching and precedence**) decides every break, and the whole alphabet's build is the one that reports two records its breaks do not order. So the stage raises no `KernError` on a narrowed spec, and every record error is the whole alphabet's build to report.

**`kern.tsv`** has a comment line, a column line, then one row per facing pair: the leading rune, the leading side's name, the following rune, the following side's name, `by` (0 when no record matches), the deciding record's provenance (empty when none, with ` (inherited)` after a record a ligature inherits, and comma-separated when one value comes from several records), the configurations that reach the pair (settlement configurations in table order, then the overlay), and which of the two sides is `mixed` (`leading`, `following`, both joined by a comma, or empty). Rows are sorted by the leading rune in code-point order with each ligature after its lead (`rune_order_key`), then the leading side's name, the following rune and the following side's name. The file is written only when its bytes change (`output_sink.write_output`).

**`kern-classes.json`** (`classes_document`, written by `write_classes` once read-back has passed) is the assignment the font was compiled from, in the form the conformance sweep reads: each glyph's leading side and following side by name, and every facing pair with its value, 0 included, as `[leading side, following side, by]`. The sweep checks every shaped break against it (`conform.KernSides`): a break between two glyphs whose sides form no facing pair there is a break the stage never reached, even when each glyph has its sides from other breaks.

`KernResolution` holds what a GPOS class assignment and the editor's inventory need: each settled cell's leading and following side, each `.ss10` copy's source cell, every facing pair with its value, deciders, configurations and members, the records `resolve` realized for overlay source cells no settlement reaches, and the breaks it collected (`Breaks`), whose by-reach maps the kern inventory reads. `glyph_sides` maps glyph names to sides, copies included, and `member_values` gives each member break of a kerned facing pair its value, which the defect gates place the pair at (`defects.run_gates`). `emit_gpos.kern_plan` builds the GPOS lookup's classes from them.

`resolve_by_crate` resolves the same records through the crate's `resolve-kern` (`kernel_exec.resolve_kern`, `engine/kernel-rs/src/kern_pairs.rs`), which collects the breaks and resolves the records in one process, and decodes its answer into the same `KernResolution`. No stage calls it: `engine/pipeline/kern_parity.py` runs it beside `resolve` over the engine suite's kern scenarios and over a build's tables, and holds the two results equal field for field.
"""

from __future__ import annotations

import itertools
import json
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from engine.pipeline import geometry, kernel_exec, output_sink, surface
from engine.pipeline.model import (
    NONE_STATE,
    CellId,
    GlyphRecord,
    KernBlock,
    KernFollower,
    KernRecord,
    ResolvedSpec,
    cosmetic_copies,
    feature_config_token,
    is_kern_glyph_cell,
    kern_glyph_cell,
    parse_adjustment,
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
# A record's own-side keys, which narrow the cells it leads from.
OWN_KEYS = ("stance", "entry", "bitmap")
# The value `_Matcher.keys_inside` gives a cell for whatever the two records it compares leave unnamed: a family, stance, exit state, bound drawing or kern glyph neither names. Every rune, stance, height, drawing and glyph name starts with a letter, so none is named so.
UNNAMED = "*unnamed"

INK_X_OFFSET = geometry.INK_X_OFFSET
# engine/pipeline/font_assembly.py trims this many pixels from a Quikscript letter's computed advance.
SENIOR_TIGHTENING = 1

Edge = tuple[tuple[int, int], ...]
CellPair = tuple[CellId, CellId]
# A group of one rune's cells on one face, named by the keys `refine_sides` splits it out by: `()` for the rune whole, `(stance,)` for a stance, `(stance, state)` for a far-side state of one.
Group = tuple[str | None, ...]


class KernError(Exception):
    """The kern stage's authoring errors, `E-KERN-UNMATCHED`, `E-KERN-INCOMPARABLE` and `E-KERN-NARROWER`, collected over the whole spec. `issues` holds each one as a `(code, message)` pair, in the order they are reported."""

    def __init__(self, issues: Sequence[tuple[str, str]]):
        self.issues = tuple(issues)
        super().__init__("\n".join(f"{code}: {message}" for code, message in self.issues))


class KernInternalError(AssertionError):
    """An invariant the kern stage rests on does not hold: a join row that breaks while a facing side is live, or joins while one is not; a join row or a ZWNJ cell naming a cell no glyph was minted for; a windows head that lists no ZWNJ cells; a cell before a ZWNJ with a live exit or after one with a live entry; an ss10 copy drawn from a cell with a live side; or a crate whose break collection reads the overlay configurations otherwise than this module (`collect_breaks`)."""


@dataclass(frozen=True)
class Side:
    """One side of a rune (`refine_sides`): its `facing` (`LEADING` or `FOLLOWING`) and the own-side keys that name it, each None where the side does not narrow it. `state` is the far-side state, the entry state of a leading side and the exit state of a following one. `mixed` marks a side whose cells differ in edge although no record can tell them apart."""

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
    """The breaks `collect_breaks` gathers: every cell pair the stage resolves records over, with the configurations that reach it in the order they first do, in the order the crate found them (`merged`); the same breaks by how each is reached (`reached`, keyed by `REACH_WORD`, `REACH_ZWNJ` and `REACH_OVERLAY`), which the kern inventory reads; each ss10 copy's source cell by the copy's glyph name; and the glyph records realized for the source cells no settlement minted."""

    merged: Mapping[CellPair, Sequence[str]]
    reached: Mapping[str, Mapping[CellPair, Sequence[str]]]
    ss10_sources: Mapping[str, CellId]
    realized: Mapping[CellId, GlyphRecord]


@dataclass(frozen=True)
class KernResolution:
    """The stage's result: each cell's leading and following side (a cell is on a side only when it meets a break from that side), each overlay copy's source cell by the copy's glyph name, each cosmetic copy's source cell likewise (`model.cosmetic_copies`), every facing pair in `kern.tsv` order, and the breaks `resolve` collected (`breaks`, None for a resolution built otherwise), which the kern inventory reads for the same tables instead of collecting its own (`kern_inventory.find_witnesses`)."""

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


def bound_drawing(cell: CellId) -> str | None:
    """Return the drawing the cell's last `bind` adjustment names (a `bitmaps:` sibling, or a `padded-left-N` copy), or None when it has none."""
    bound = None
    for token in cell.adjustments:
        parsed = parse_adjustment(token)
        if parsed[0] == "bind":
            bound = parsed[2]
    return bound


def far_state(cell: CellId, facing: str) -> str:
    """Return the state of the cell's far side: its entry for a leading cell and its exit for a following one, a height or `none`."""
    height = cell.entry if facing == LEADING else cell.exit
    return NONE_STATE if height is None else height


def _grouped(cells: Iterable[CellId], key: Callable[[CellId], str | None]) -> dict[str | None, list[CellId]]:
    groups: dict[str | None, list[CellId]] = {}
    for cell in cells:
        groups.setdefault(key(cell), []).append(cell)
    return groups


def refine_sides(
    rune: str, facing: str, edges: Mapping[CellId, Edge], split: Collection[Group] = ()
) -> dict[CellId, Side]:
    """Split one rune's cells on one side (`edges` maps each to its facing edge) into sides, top down as the module docstring says, and return each cell's side. A group `split` names is split on whatever its edges say, as a group whose cells differ in edge is; only a narrowed spec's sides are split past their edges (`_narrowed_sides`)."""
    cells = sorted(edges, key=_cell_key)

    def uniform(group: list[CellId]) -> bool:
        return len({edges[cell] for cell in group}) == 1

    def stops(group: list[CellId], keys: Group) -> bool:
        return keys not in split and uniform(group)

    if stops(cells, ()):
        return {cell: Side(rune, facing) for cell in cells}
    sides: dict[CellId, Side] = {}
    for stance, stance_cells in _grouped(cells, lambda cell: cell.stance).items():
        if stops(stance_cells, (stance,)):
            sides.update({cell: Side(rune, facing, stance) for cell in stance_cells})
            continue
        for state, state_cells in _grouped(stance_cells, lambda cell: far_state(cell, facing)).items():
            if stops(state_cells, (stance, state)):
                sides.update({cell: Side(rune, facing, stance, state) for cell in state_cells})
                continue
            for bitmap, leaf in _grouped(state_cells, bound_drawing).items():
                side = Side(rune, facing, stance, state, bitmap, mixed=not uniform(leaf))
                sides.update({cell: side for cell in leaf})
    return sides


def _cell_key(cell: CellId) -> tuple:
    return (cell.rune, cell.stance, cell.entry or "", cell.exit or "", cell.adjustments)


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
    """Return what the crate's kern subcommands read beside the spec: each ss10 copy's source cell, the glyph records realized for the sources no settlement minted, and the four request arguments `kernel_exec.kern_breaks` and `kernel_exec.resolve_kern` take after the spec (the minted cells, the realized ones, each configuration's join rows and decision table, and each copy with its source cell's index)."""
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


def collect_breaks(
    spec: ResolvedSpec,
    tables: Mapping[str, object],
    glyphs: Mapping[CellId, GlyphRecord],
    ss10_copies: Mapping[str, str] | None = None,
    *,
    cargo: bool = True,
) -> Breaks:
    """Collect the breaks of `tables` (the join rows' breaks and the pairs a ZWNJ separates), the overlay's pairs of `ss10_copies` and the kern glyphs' breaks, as the module docstring says, through the crate (`kernel_exec.kern_breaks`). `tables` maps a configuration to its join table or to its `(decision, joins)` pair, as `run_build.build_tables` returns them, and a configuration handed a join table alone contributes no break beside a boundary; `glyphs` are the minted cells' glyph records, whose names are the labels the tables name cells by. Each letter `ss10_copies` maps to a copy has its isolated cell (`geometry.isolated_cell`) as the copy's source cell, realized here when no settlement minted it. With `cargo` false the crate binary a build left runs and cargo never does (`kernel_exec.kern_breaks`). Raises `KernInternalError` when an invariant the stage rests on fails, with the crate's message."""
    sources, realized, inputs = _crate_inputs(spec, tables, glyphs, ss10_copies)
    answer = kernel_exec.kern_breaks(spec, *inputs, cargo=cargo)
    if answer.internal is not None:
        raise KernInternalError(answer.internal)
    _check_configs(spec, tables, answer.configs)
    return _breaks_of(answer, sources, realized)


def overlay_configs(spec: ResolvedSpec) -> tuple[str, ...]:
    """Return the configuration token of each feature the registry marks `overlay: isolated` (`model.isolated_overlay_active`), sorted: the configurations under which every pair of letters is a break between their ss10 copies. `conform.OVERLAY_CONFIGS` restates the same set, and `engine/test_conform.py` checks it against the registry; the crate's break collection reads the registry the same way (`kern_breaks::overlay_configs`), and `collect_breaks` checks that the two agree."""
    return tuple(
        sorted(
            feature_config_token({tag})
            for tag, info in spec.registry.features.items()
            if info.overlay == "isolated"
        )
    )


class _Matcher:
    """Decides whether a kern record fits a cell pair, with class membership as the loader resolved it."""

    def __init__(self, spec: ResolvedSpec):
        self.spec = spec
        self.runes = frozenset(spec.runes)
        self.known = self.runes | frozenset(spec.kern_glyphs)

    def members(self, record: KernRecord, klass: str) -> frozenset[str]:
        members = self.spec.registry.predicate_classes.get(klass)
        if members is None:
            owner = self.spec.runes.get(record.rune)
            members = owner.policy.groups.get(klass) if owner is not None else None
        return members or frozenset()

    def _atom_fits(self, record: KernRecord, follower: KernFollower, cell: CellId) -> bool:
        if follower.glyph or is_kern_glyph_cell(cell):
            return is_kern_glyph_cell(cell) and cell.rune in follower.glyph
        if follower.family and cell.rune not in follower.family:
            return False
        if follower.klass is not None and cell.rune not in self.members(record, follower.klass):
            return False
        if follower.stance is not None and cell.stance != follower.stance:
            return False
        if follower.exit is not None and far_state(cell, FOLLOWING) != follower.exit:
            return False
        return follower.bitmap is None or bound_drawing(cell) == follower.bitmap

    def right_fits(self, record: KernRecord, cell: CellId) -> bool:
        right = record.right
        return self._atom_fits(record, right, cell) and not any(
            self._atom_fits(record, atom, cell) for atom in right.except_
        )

    def own_fits(self, record: KernRecord, cell: CellId) -> bool:
        if record.stance is not None and cell.stance != record.stance:
            return False
        if record.entry is not None and far_state(cell, LEADING) != record.entry:
            return False
        return record.bitmap is None or bound_drawing(cell) == record.bitmap

    def nameable(self, record: KernRecord) -> frozenset[str]:
        """The runes the record's `right` can name: its families, the members of its class, or every rune when it names neither; for a `glyph` follower, the kern glyphs it names."""
        if record.right.glyph:
            return frozenset(record.right.glyph)
        named = self.runes if not record.right.family else frozenset(record.right.family)
        if record.right.klass is not None:
            named = named & self.members(record, record.right.klass)
        return named

    def keys_inside(self, narrow: KernRecord, broad: KernRecord) -> bool:
        """Return whether `narrow`'s match set lies strictly inside `broad`'s by the two records' keys alone, over the cells the keys can tell apart, so on every alphabet: the precedence a narrowed spec reads first (the module docstring's **Matching and precedence** paragraph). The two are records of one block, so they lead from the same cells. A record's match set over those cells is the leading cells its own-side keys fit against the followers its `right` fits (`_key_cells`), and the second set holds the first exactly when each own-side key of `broad` is unset or is `narrow`'s and every follower `narrow`'s `right` fits, `broad`'s does. A ligature stance inherits a record exactly when the record sets neither `entry` nor `bitmap` and names the component stance the ligature stance maps to or none, so own-side keys that nest also nest the breaks the two records reach through a ligature."""
        if not _own_keys_inside(narrow, broad):
            return False
        cells = self._key_cells((narrow, broad))
        inner = {cell for cell in cells if self.right_fits(narrow, cell)}
        outer = {cell for cell in cells if self.right_fits(broad, cell)}
        return inner <= outer and (inner != outer or not _own_keys_inside(broad, narrow))

    def _key_cells(self, records: Iterable[KernRecord]) -> set[CellId]:
        """Return a following cell for each combination of the values the records' `right` and `except` entries name: each family they list or their classes hold, stance, exit state and bound drawing, with `UNNAMED` (and no exit and no bound drawing) for whatever they leave unnamed, and each kern glyph they name beside an `UNNAMED` one. A record's keys compare a follower's values with the values they name, so every follower any alphabet settles fits a record exactly as one of these cells does."""
        families, stances = {UNNAMED}, {UNNAMED}
        exits: set[str | None] = {None, UNNAMED}
        bitmaps: set[str | None] = {None, UNNAMED}
        glyphs = {UNNAMED}
        for record in records:
            for atom in (record.right, *record.right.except_):
                families.update(atom.family)
                if atom.klass is not None:
                    families.update(self.members(record, atom.klass))
                if atom.stance is not None:
                    stances.add(atom.stance)
                if atom.exit is not None:
                    exits.add(None if atom.exit == NONE_STATE else atom.exit)
                if atom.bitmap is not None:
                    bitmaps.add(atom.bitmap)
                glyphs.update(atom.glyph)
        cells = {kern_glyph_cell(glyph) for glyph in glyphs}
        for family, stance, exit, bitmap in itertools.product(families, stances, exits, bitmaps):
            cells.add(CellId(family, stance, None, exit, () if bitmap is None else (f"ex-bind-{bitmap}",)))
        return cells


def _own_keys_inside(narrow: KernRecord, broad: KernRecord) -> bool:
    """Return whether every leading cell `narrow`'s own-side keys fit, `broad`'s fit: each of `broad`'s is unset or is `narrow`'s."""
    return all(getattr(broad, key) in (None, getattr(narrow, key)) for key in OWN_KEYS)


def describe(record: KernRecord) -> str:
    """Return the record as one flow mapping in its keys' order, `by` last and `why` left out: the form the stage's errors quote and the review server's kern routes show beside a value (`engine/review/kern_routes.py`)."""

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
    """Return the code points of the rune's components, so the runes sort in code-point order with each ligature after the bare letter it leads. A component with no code point sorts after every one that has one, and a kern glyph after every rune, in the registry's order."""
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
    """Resolve the spec's kern records over the breaks of `tables` (the join rows' breaks and the pairs a ZWNJ separates), the overlay's pairs of `ss10_copies` and the kern glyphs' breaks, which `collect_breaks` gathers, as the module docstring says, and return the sides and facing pairs. With `cargo` false the crate binary a build left collects the breaks and cargo never runs, as the review server's kern routes ask. Raises `KernError` with every `E-KERN-UNMATCHED` and `E-KERN-INCOMPARABLE` found, or with every `E-KERN-NARROWER` once those are clear, and none of them on a narrowed spec, whose sides are first split where a record tells their cells apart and whose precedence decides every break (the module docstring's **Errors.** paragraph); raises `KernInternalError` when an invariant fails."""
    collected = collect_breaks(spec, tables, glyphs, ss10_copies, cargo=cargo)
    breaks = collected.merged
    records_by_cell = dict(glyphs)
    realized: dict[CellId, GlyphRecord] = dict(collected.realized)
    records_by_cell.update(realized)
    for name, glyph in spec.kern_glyphs.items():
        realized[kern_glyph_cell(name)] = records_by_cell[kern_glyph_cell(name)] = glyph.record

    leading, following = _sides(breaks, records_by_cell)
    ordered = sorted(breaks, key=lambda pair: (cell_label(spec, pair[0]), cell_label(spec, pair[1])))
    values, issues = _resolve_breaks(spec, ordered, breaks)
    if issues:
        raise KernError(issues)
    if spec.narrowed:
        leading, following = _narrowed_sides(breaks, records_by_cell, ordered, values, (leading, following))
    config_order = list(dict.fromkeys([*tables, *overlay_configs(spec)]))
    return KernResolution(
        leading=leading,
        following=following,
        ss10_sources=collected.ss10_sources,
        pairs=_facing_pairs(spec, ordered, breaks, leading, following, values, config_order),
        realized=realized,
        cosmetic_sources=_cosmetic_sources(spec, glyphs),
        breaks=collected,
    )


def resolve_by_crate(
    spec: ResolvedSpec,
    tables: Mapping[str, object],
    glyphs: Mapping[CellId, GlyphRecord],
    ss10_copies: Mapping[str, str] | None = None,
    *,
    cargo: bool = True,
) -> KernResolution:
    """Resolve the spec's kern records as `resolve` does, over the same arguments, through the crate's `resolve-kern` (`kernel_exec.resolve_kern`), which collects the breaks and resolves the records in one process, and decode its answer into a `KernResolution` (`_resolution_of`). No stage calls it; `engine/pipeline/kern_parity.py` holds its result to `resolve`'s. Raises `KernError` and `KernInternalError` as `resolve` does, with the crate's messages."""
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
    """Decode a `resolve-kern` answer into the `KernResolution` `resolve` returns, raising what `resolve` raises in its order: an internal error, then configurations the crate names otherwise than this module, then the authoring errors. Each side becomes one `Side`, shared by every cell and pair that names it; each decider's record is the record at its position in `_all_records` order, which holds a record equal to the one the crate read; and the overlay sources, the realized records and the cosmetic copies' sources are this module's own, as `resolve` computes them."""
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


def _sides(
    breaks: Mapping[CellPair, Sequence[str]],
    records: Mapping[CellId, GlyphRecord],
    split: Mapping[tuple[str, str], Collection[Group]] | None = None,
) -> tuple[dict[CellId, Side], dict[CellId, Side]]:
    """Return each cell's leading side and following side, each rune's cells on each face split by `refine_sides`, past their edges in the groups `split` lists for the face and the rune."""
    split = split or {}
    leading_edges: dict[str, dict[CellId, Edge]] = {}
    following_edges: dict[str, dict[CellId, Edge]] = {}
    # A cell meets many breaks, so each cell's edge is measured once.
    for left, right in breaks:
        lead = leading_edges.setdefault(left.rune, {})
        if left not in lead:
            lead[left] = leading_edge(records[left])
        follow = following_edges.setdefault(right.rune, {})
        if right not in follow:
            follow[right] = following_edge(records[right])
    leading: dict[CellId, Side] = {}
    following: dict[CellId, Side] = {}
    for rune, edges in leading_edges.items():
        leading.update(refine_sides(rune, LEADING, edges, split.get((LEADING, rune), ())))
    for rune, edges in following_edges.items():
        following.update(refine_sides(rune, FOLLOWING, edges, split.get((FOLLOWING, rune), ())))
    return leading, following


def _members(
    ordered: Sequence[CellPair], leading: Mapping[CellId, Side], following: Mapping[CellId, Side]
) -> dict[tuple[Side, Side], list[CellPair]]:
    """Group the breaks into facing pairs: each leading side and following side with the breaks between their cells, in `ordered`'s order."""
    grouped: dict[tuple[Side, Side], list[CellPair]] = {}
    for pair in ordered:
        grouped.setdefault((leading[pair[0]], following[pair[1]]), []).append(pair)
    return grouped


def _told_apart(members: Sequence[CellPair], values: Mapping[CellPair, _Value]) -> tuple[str, ...]:
    """Return the faces whose cells a facing pair's member breaks take different values across: `FOLLOWING` when one leading cell meets two following cells at two values, `LEADING` when one following cell meets two leading cells so, and both when the values differ only between breaks that share no cell."""
    by_left: dict[CellId, set[int]] = {}
    by_right: dict[CellId, set[int]] = {}
    for pair in members:
        by_left.setdefault(pair[0], set()).add(values[pair].by)
        by_right.setdefault(pair[1], set()).add(values[pair].by)
    faces = tuple(
        face
        for face, found in ((LEADING, by_right), (FOLLOWING, by_left))
        if any(len(seen) > 1 for seen in found.values())
    )
    return faces or (LEADING, FOLLOWING)


def _narrowed_sides(
    breaks: Mapping[CellPair, Sequence[str]],
    records: Mapping[CellId, GlyphRecord],
    ordered: Sequence[CellPair],
    values: Mapping[CellPair, _Value],
    sides: tuple[dict[CellId, Side], dict[CellId, Side]],
) -> tuple[dict[CellId, Side], dict[CellId, Side]]:
    """Split a narrowed spec's sides past their edges where a record tells their cells apart, as the module docstring's **Errors.** paragraph says, and return the sides. Each round splits one level further down every side whose cells a facing pair's member breaks take different values across (`_told_apart`), and the rounds end when none does or every such side is split down to its bound drawings. A kern glyph is one cell, and its side is never split."""
    split: dict[tuple[str, str], set[Group]] = {}
    leading, following = sides
    while True:
        grew = False
        for members in _members(ordered, leading, following).values():
            if len({values[pair].by for pair in members}) < 2:
                continue
            for face in _told_apart(members, values):
                cell = members[0][0] if face == LEADING else members[0][1]
                side = (leading if face == LEADING else following)[cell]
                group = _group(side)
                if group is None or is_kern_glyph_cell(cell):
                    continue
                groups = split.setdefault((face, side.rune), set())
                if group not in groups:
                    groups.add(group)
                    grew = True
        if not grew:
            return leading, following
        leading, following = _sides(breaks, records, split)


def _group(side: Side) -> Group | None:
    """Return the group of cells `side` holds, as `refine_sides` names one, or None for a side split down to a bound drawing, which no split goes past. A side of the last level that no bound drawing names reads as its state's group, which its edges already split, so listing it splits nothing; no record tells such a side's cells apart."""
    if side.bitmap is not None:
        return None
    return tuple(key for key in (side.stance, side.state) if key is not None)


@dataclass
class _Value:
    by: int = 0
    deciders: tuple[Decider, ...] = ()


def _resolve_breaks(
    spec: ResolvedSpec, ordered: Sequence[CellPair], breaks: Mapping[CellPair, Sequence[str]]
) -> tuple[dict[CellPair, _Value], list[tuple[str, str]]]:
    """Match every record against every break and resolve each break's value, by the precedence the module docstring's **Matching and precedence** paragraph gives the spec. Returns the values and the errors found, `E-KERN-INCOMPARABLE` first, each kind in a stable order, and none on a narrowed spec."""
    matcher = _Matcher(spec)
    order = {record: position for position, record in enumerate(_all_records(spec))}
    matches: dict[KernRecord, set[CellPair]] = {record: set() for record in order}
    # Each break's matching records by tier, in precedence order, with whether the tier is a ligature's inherited one: the leading cell's own block, then what a ligature stance inherits or, for a kern glyph, each of its groups from the narrowest out.
    tiers: dict[CellPair, list[tuple[list[KernRecord], bool]]] = {}
    taken: dict[tuple[str, str], list[KernRecord]] = {}
    grouped = _group_tiers(spec)
    for pair in ordered:
        left, right = pair
        block = _block_of(spec, left)
        if block is None:
            continue
        lower: list[tuple[Sequence[KernRecord], bool]]
        if is_kern_glyph_cell(left):
            lower = [(records, False) for records in grouped.get(left.rune, ())]
        else:
            stance_key = (left.rune, left.stance)
            if stance_key not in taken:
                taken[stance_key] = _inherited_records(spec, left.rune, left.stance)
            lower = [(taken[stance_key], True)]
        own = [
            record
            for record in block.records
            if matcher.own_fits(record, left) and matcher.right_fits(record, right)
        ]
        found = [(own, False)] + [
            ([record for record in records if matcher.right_fits(record, right)], from_component)
            for records, from_component in lower
        ]
        for records, _from_component in found:
            for record in records:
                matches[record].add(pair)
        tiers[pair] = [tier for tier in found if tier[0]]

    inside: dict[tuple[KernRecord, KernRecord], bool] = {}

    def lies_inside(narrow: KernRecord, broad: KernRecord) -> bool:
        key = (narrow, broad)
        if key not in inside:
            inside[key] = matches[narrow] < matches[broad]
        return inside[key]

    keyed: dict[tuple[KernRecord, KernRecord], bool] = {}

    def outranks(narrow: KernRecord, broad: KernRecord) -> bool:
        """Whether `narrow` takes precedence over `broad`: its breaks lie inside `broad`'s, or, on a narrowed spec, its keys put its match set inside `broad`'s (`_Matcher.keys_inside`). Keys that nest put one record's breaks inside or level with the other's on every alphabet, so the two tests never order a pair both ways round, and no chain of them leads a record back to itself."""
        if not spec.narrowed:
            return lies_inside(narrow, broad)
        key = (narrow, broad)
        if key not in keyed:
            keyed[key] = lies_inside(narrow, broad) or matcher.keys_inside(narrow, broad)
        return keyed[key]

    incomparable: dict[tuple[KernRecord, KernRecord], str] = {}
    checked: set[tuple[KernRecord, KernRecord]] = set()
    minimal_of: dict[tuple[KernRecord, ...], tuple[KernRecord, ...]] = {}
    values: dict[CellPair, _Value] = {}
    for pair in ordered:
        if not tiers.get(pair):
            values[pair] = _Value()
            continue
        candidates, from_component = tiers[pair][0]
        key = tuple(sorted(candidates, key=order.__getitem__))
        # A narrowed spec reports no record incomparable (the module docstring's **Errors.** paragraph).
        for first, second in [] if spec.narrowed else itertools.combinations(key, 2):
            if (first, second) in checked:
                continue
            checked.add((first, second))
            if first.by == second.by or lies_inside(first, second) or lies_inside(second, first):
                continue
            how = (
                "they match exactly the same breaks"
                if matches[first] == matches[second]
                else "neither one's breaks lie inside the other's"
            )
            incomparable[(first, second)] = (
                f"{first.provenance} {describe(first)} and {second.provenance} {describe(second)} both match "
                f"{_pair_text(spec, pair, breaks)}{' through ligature inheritance' if from_component else ''} with different values, and {how}; "
                "narrow one so its breaks lie inside the other's, give both the same value, or remove one"
            )
        if key not in minimal_of:
            unranked = tuple(record for record in key if not any(outranks(other, record) for other in key))
            minimal_of[key] = tuple(record for record in unranked if record.by == unranked[0].by)
        minimal = minimal_of[key]
        values[pair] = _Value(
            by=minimal[0].by,
            deciders=tuple(Decider(record, inherited=from_component) for record in minimal),
        )

    issues = [("E-KERN-INCOMPARABLE", message) for message in incomparable.values()]
    for record in order:
        if spec.narrowed or matches[record] or not (matcher.nameable(record) & matcher.known):
            continue
        through = _inheritors(spec, record)
        reach = (
            f", nor through the ligature stances that inherit it ({', '.join(through)})" if through else ""
        )
        issues.append(
            (
                "E-KERN-UNMATCHED",
                f"{record.provenance} {describe(record)} matches no break in any configuration{reach}: every pair it names joins, or the two never meet; remove it or correct what it names",
            )
        )
    return values, issues


def _all_records(spec: ResolvedSpec) -> list[KernRecord]:
    return [
        *(record for rune in spec.runes.values() for record in rune.kern.records),
        *(record for glyph in spec.kern_glyphs.values() for record in glyph.kern.records),
        *(record for group in spec.kern_groups.values() for record in group.kern.records),
    ]


def _group_tiers(spec: ResolvedSpec) -> dict[str, list[tuple[KernRecord, ...]]]:
    """Return, for each kern glyph a kern group holds, its groups' record lists from the narrowest group out. The loader makes two groups that share a mark nest, so the member counts order them."""
    tiers: dict[str, list[tuple[KernRecord, ...]]] = {}
    for group in sorted(spec.kern_groups.values(), key=lambda group: len(group.glyphs)):
        for glyph in group.glyphs:
            tiers.setdefault(glyph, []).append(group.kern.records)
    return tiers


def _block_of(spec: ResolvedSpec, cell: CellId) -> KernBlock | None:
    """Return the kern block that holds the own records of the breaks `cell` leads: its rune's, or its own for a kern glyph, whose groups' records `_group_tiers` gives."""
    if is_kern_glyph_cell(cell):
        glyph = spec.kern_glyphs.get(cell.rune)
        return glyph.kern if glyph is not None else None
    owner = spec.runes.get(cell.rune)
    return owner.kern if owner is not None else None


def inheritable(record: KernRecord, source_stance: str) -> bool:
    """Return whether a ligature stance mapped to the trailing component's `source_stance` takes this record of the component's block: it names that stance or none, and sets neither `entry` nor `bitmap`."""
    return record.entry is None and record.bitmap is None and record.stance in (None, source_stance)


def _inherited_records(spec: ResolvedSpec, rune_name: str, stance: str) -> list[KernRecord]:
    """Return the records a cell of `rune_name` in `stance` takes from its trailing component, none when the rune is not a ligature or the stance is not in its `KernBlock.inherits`."""
    rune = spec.runes.get(rune_name)
    source_stance = rune.kern.inherits.get(stance) if rune is not None else None
    if rune is None or source_stance is None or not rune.sequence:
        return []
    component = spec.runes.get(rune.sequence[-1])
    if component is None:
        return []
    return [record for record in component.kern.records if inheritable(record, source_stance)]


def _inheritors(spec: ResolvedSpec, record: KernRecord) -> list[str]:
    """Return the `rune.stance` of every ligature stance that inherits the record."""
    return [
        f"{rune.name}.{stance}"
        for rune in spec.runes.values()
        if rune.sequence and rune.sequence[-1] == record.rune
        for stance, source_stance in rune.kern.inherits.items()
        if inheritable(record, source_stance)
    ]


def _pair_text(spec: ResolvedSpec, pair: CellPair, breaks: Mapping[CellPair, Sequence[str]]) -> str:
    return f"{cell_label(spec, pair[0])} | {cell_label(spec, pair[1])} ({', '.join(breaks[pair])})"


def _facing_pairs(
    spec: ResolvedSpec,
    ordered: Sequence[CellPair],
    breaks: Mapping[CellPair, Sequence[str]],
    leading: Mapping[CellId, Side],
    following: Mapping[CellId, Side],
    values: Mapping[CellPair, _Value],
    config_order: Sequence[str],
) -> tuple[FacingPair, ...]:
    """Group the breaks into facing pairs, raise `E-KERN-NARROWER` for each one whose member breaks resolve to different values, and return them in `kern.tsv` order, each with its configurations in `config_order`."""
    position = {config: index for index, config in enumerate(config_order)}
    pairs = []
    narrower: list[tuple[str, str]] = []
    for (lead, follow), members in _members(ordered, leading, following).items():
        found = {values[pair].by for pair in members}
        if len(found) > 1:
            shown = "; ".join(
                f"{_pair_text(spec, pair, breaks)} = {values[pair].by} by {', '.join(str(decider) for decider in values[pair].deciders) or 'no record'}"
                for pair in members
                if values[pair].by != values[members[0]].by or pair == members[0]
            )
            narrower.append(
                (
                    "E-KERN-NARROWER",
                    f"the facing pair {lead.name} | {follow.name} resolves to different values across its member breaks ({shown}): a kern record tells apart cells that share one facing edge, and a record may be broader than a facing pair but never narrower; drop the key that tells them apart",
                )
            )
            continue
        deciders = tuple(sorted({decider for pair in members for decider in values[pair].deciders}, key=str))
        configs = {config for pair in members for config in breaks[pair]}
        pairs.append(
            FacingPair(
                leading=lead,
                following=follow,
                by=found.pop(),
                deciders=deciders,
                configs=tuple(
                    sorted(configs, key=lambda config: (position.get(config, len(position)), config))
                ),
                members=tuple(members),
            )
        )
    if narrower:
        raise KernError(narrower)
    return tuple(
        sorted(
            pairs,
            key=lambda pair: (
                rune_order_key(spec, pair.leading.rune),
                pair.leading.name,
                rune_order_key(spec, pair.following.rune),
                pair.following.name,
            ),
        )
    )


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
