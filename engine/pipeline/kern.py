"""The kern stage: it resolves the runes' `kern:` records over the pairs of settled cells that do not join, for the review server's kern routes and the tests. The font builder turns the resolution into the font's `kern` lookup (`engine/build-blood/emit_gpos.blood`), and the defect gates place each kerned break where the font draws it (`member_values`).

A build runs the font builder's own stage (`engine/build-blood/kern_stage.blood`, in its glyph chain), which resolves in process through the kernel modules named below, plans the kern lookup from its resolution in the same process (`engine/build-blood/emit_gpos.blood`), and writes the coverage table `kern.tsv` and `kern-classes.json`; engine/test_glyph_chain_exec.py decodes that stage's resolution into a `KernResolution` and holds it, and both files' text, to this module's. The resolution is the kernel's either way: `resolve` hands the inputs below to one `resolve-kern` process (`kernel_exec.resolve_kern`) and decodes its answer into a `KernResolution`. That process collects the breaks (`engine/kernel-blood/kern_breaks.blood`), splits each rune's cells into sides (`engine/kernel-blood/kern_sides.blood`), matches the records against the breaks and decides each break's value, raising the errors of a record that matches nothing or conflicts with another (`engine/kernel-blood/kern_records.blood`: **Matching.**, **Tiers.**, which covers ligature inheritance and kern groups, and **Precedence.**), and groups the breaks into facing pairs, raising the error of a pair whose breaks take different values (`engine/kernel-blood/kern_pairs.blood`). The comments that open those files are the specification of each step. The stage's inputs:

- The spec's kern records (`model.KernBlock`), which the spec loader parses and checks (`engine/spec-blood/kern.blood`), `spec_load` rebuilds from its kern payload, and the kernel's spec dump leaves out. A rune's `kern:` block sits beside its `policy:`, not in it, because policy shapes settlement and kerning reads settlement's result.
- The join table, as the build parsed it from `joins-every-set.tsv`, of which the kernel makes each reported configuration's view (`reported_configs`) from the combinations each row is reached under, and takes it whole as well. The collection asserts over every row the invariant the design rests on (`Collection.add_join_rows` in `engine/kernel-blood/kern_breaks.blood`): a row is a `break` exactly when its left cell has no live exit and its right cell has no live entry. A violation raises `KernInternalError` naming the row.
- The pairs a ZWNJ separates, which no join row records. The windows head lists the cells settled immediately before a ZWNJ and the cells settled immediately after one (`table.DecisionTable.zwnj_before` and `zwnj_after`, which the kernel's fold gathers: `Grain.beside` in `engine/kernel-blood/fold.blood`), each with the combinations it is beside under, and every cell of the first set meets every cell of the second across a ZWNJ in some text, so the collection takes their product under each configuration as that configuration's breaks (`Collection.add_across`). A cell after a ZWNJ is the `.locked` copy of a word-initial cell (or, for a rune with no entry on any stance, the word-initial cell itself), drawn and spaced as that cell is, so it lands on the following side its twin is on whenever both meet a break. A head that does not list the ZWNJ cells, or lists none on one side although the spec can settle a letter beside a ZWNJ (`Collection.across`), or a cell before a ZWNJ with a live exit or after one with a live entry, raises `KernInternalError`.
- The letters' ss10 copies (`minting.mint_raw_glyphs`), and their source cells' glyph records (`overlay_sources`). Under the isolated overlay nothing forms or joins, so every ordered pair of letters is a break between their copies (`Collection.add_under`). A copy is drawn from its letter's isolated cell with its anchors stripped (`engine/build-blood/mint.blood`), so the stage treats the copy as that cell: it is a member of the cell's sides, records match it as they match the cell, and its pairs carry each overlay configuration (`overlay_configs`). A copy whose isolated cell has a live exit would break that rule, and raises `KernInternalError`; no rune draws one.
- The realized glyph records, which give each cell its ink and its advance as the font compile advances them (`engine/build-blood/assembly.blood`; `advance` in `engine/kernel-blood/kern_sides.blood`): the drawing's width and a blank pixel on its right.

- The kern glyphs (`ResolvedSpec.kern_glyphs`): the punctuation marks the registry lists, each one cell of its own (`model.kern_glyph_cell`) with the drawing and the advance the loader gave it. The collection gives each its breaks with the letters (`Collection.add_beside_glyphs`): the cells the windows head lists beside the run edge under each configuration, since the font settles a letter beside a mark as it settles one there, or beside the namer dot for the dot's two glyphs, the cells beside a ZWNJ, and the overlay's source cells; and its breaks with the other marks, every one of which it meets in every configuration (`Collection.add_marks`). A mark's own records live in its `KernGlyph.kern`, a record names one with `right.glyph`, and a mark is one side on each face, named by its glyph.
- The kern groups (`ResolvedSpec.kern_groups`): named sets of kern glyphs that share a kern list, which each member takes below its own (`engine/kernel-blood/kern_records.blood`, **Tiers.**).

**Side names** spell the keys a record would use, in brackets after the rune: `qsNo` for the rune as a whole, `qsNo[flipped]` for a stance, `qsGay[sole entry=baseline]` or `qsGay[sole exit=none]` for a state of a stance on the leading or the following side, and `qsTea[half exit=x-height bitmap=padded-left-1]` for a bound drawing (`Side.name`, and `KernSide.name` for the kernel's messages and its order of the facing pairs). A side split off at the last level with no bound drawing keeps its state's name, so `qsOut_qsTea[sole entry=baseline]` beside `qsOut_qsTea[sole entry=baseline bitmap=low-bend]` is the state's cells less the bound ones.

**Facing pairs.** A facing pair is a leading side and a following side with at least one reachable break between their cells, in any settlement configuration, across a ZWNJ, or under the overlay. `resolve` keeps each one's configurations and its member cell pairs.

**`kern.tsv`** (`kern_tsv`) has a comment line, a column line, then one row per facing pair: the leading rune, the leading side's name, the following rune, the following side's name, `by` (0 when no record matches), the deciding record's provenance (empty when none, with ` (inherited)` after a record a ligature inherits, and comma-separated when one value comes from several records), the configurations that reach the pair (the reported ones, `reported_configs`, in `conform.SETTLEMENT_CONFIGS` order, then the overlay), and which of the two sides is `mixed` (`leading`, `following`, both joined by a comma, or empty). Rows are sorted by the leading rune in code-point order with each ligature after its lead (`rune_order_key`), then the leading side's name, the following rune and the following side's name.

**`kern-classes.json`**, which a build writes once read-back has passed, is the assignment the font was compiled from, in the form the conformance sweep reads: each glyph's leading side and following side by name, and every facing pair with its value, 0 included, as `[leading side, following side, by]`. `classes_document` gives it without what no kern record decides, which the binary adds: the sides and the pairs of the word space, and a leading side for each glyph that only a variation selector picks (`set_word_space` and `stage_sides` in `engine/build-blood/kern_stage.blood`). The sweep checks every shaped break against it, as the facts carry it (`read_facts_kern` in `engine/build-blood/sweep_facts.blood`): a break between two glyphs whose sides form no facing pair there is a break the stage never reached, even when each glyph has its sides from other breaks.

`KernResolution` holds what a GPOS class assignment and the review server's kern routes need: each settled cell's leading and following side, each `.ss10` copy's source cell, every facing pair with its value, deciders, configurations and members, and the records `resolve` realized for overlay source cells no settlement reaches. `glyph_sides` maps glyph names to sides, copies included, and `member_values` gives each member break of a kerned facing pair its value, which the review server's check of a kerned break places the pair at (`defects.check_kerned_breaks`). `lookup_document` hands the font builder what it plans the GPOS lookup from, for the review server's preview and for Junior, and `check_joins` refuses a resolution whose lookup could move a join.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace

from engine.pipeline import conform, kernel_exec, minting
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
from engine.pipeline.table import TABLE, DecisionTable, JoinTable

KERN_TSV = "kern.tsv"
KERN_CLASSES_JSON = "kern-classes.json"
KERN_CLASSES_FORMAT = "ams-kern-classes/2"
TSV_COMMENT = "# kern table: one row per facing pair (engine/pipeline/kern.py gives the columns)"
TSV_COLUMNS = ("leading", "leading_side", "following", "following_side", "by", "record", "configs", "mixed")

LEADING = "leading"
FOLLOWING = "following"
INHERITED_MARK = " (inherited)"

CellPair = tuple[CellId, CellId]


class KernError(Exception):
    """The kern stage's authoring errors, `E-KERN-UNMATCHED`, `E-KERN-INCOMPARABLE` and `E-KERN-NARROWER`, collected over the whole spec. `issues` holds each one as a `(code, message)` pair, in the order they are reported."""

    def __init__(self, issues: Sequence[tuple[str, str]]):
        self.issues = tuple(issues)
        super().__init__("\n".join(f"{code}: {message}" for code, message in self.issues))


class KernPlanError(AssertionError):
    """The kern lookup a resolution asks for could move a join: a glyph it would adjust has an exit anchor, or a glyph it would read after the adjusted one has an entry anchor (`kern_plan` in `engine/build-blood/emit_gpos.blood`)."""


class KernInternalError(AssertionError):
    """An invariant the kern stage rests on does not hold: a join row that breaks while a facing side is live, or joins while one is not; a join row or a ZWNJ cell naming a cell no glyph was minted for; a cell before a ZWNJ with a live exit or after one with a live entry; an ss10 copy drawn from a cell with a live side; or a kernel whose break collection reads the overlay configurations otherwise than this module (`overlay_configs`). The kernel checks each one but the last and answers its message, which `resolve` raises as this."""


@dataclass(frozen=True)
class Side:
    """One side of a rune, as the kernel splits a rune's cells into them (`split_rune` in `engine/kernel-blood/kern_sides.blood`): its `facing` (`LEADING` or `FOLLOWING`) and the own-side keys that name it, each None where the side does not narrow it. `state` is the far-side state, the entry state of a leading side and the exit state of a following one. `mixed` marks a side whose cells differ in edge although no record can tell them apart."""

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


@dataclass(frozen=True)
class KernResolution:
    """The stage's result: each cell's leading and following side (a cell is on a side only when it meets a break from that side), each overlay copy's source cell by the copy's glyph name, each cosmetic copy's source cell likewise (`model.cosmetic_copies`), and every facing pair in `kern.tsv` order, its configurations those the kernel gives it less the table `every-set` whole, which is no configuration."""

    leading: Mapping[CellId, Side]
    following: Mapping[CellId, Side]
    ss10_sources: Mapping[str, CellId]
    pairs: tuple[FacingPair, ...]
    realized: Mapping[CellId, GlyphRecord] = field(default_factory=dict)
    cosmetic_sources: Mapping[str, CellId] = field(default_factory=dict)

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

    def check_joins(self, glyphs: Mapping[CellId, GlyphRecord]) -> None:
        """Raise `KernPlanError` where the build would refuse the resolution's kern lookup, with the build's message: a settled cell's glyph on the leading side of a kerned pair has an exit anchor, or one on the following side an entry anchor, live or coverage-only. The review server checks an edit with it before it writes a rune file. engine/test_kern.py holds it to the font builder's."""
        leading, following = self.glyph_sides(glyphs)
        records = {record.name: record for record in glyphs.values()}
        rows: dict[Side, list[tuple[int, Side]]] = {}
        for pair in self.pairs:
            if pair.by:
                rows.setdefault(pair.leading, []).append((pair.by, pair.following))
        on: dict[Side, list[str]] = {}
        for name, side in (*leading.items(), *following.items()):
            if name in records:
                on.setdefault(side, []).append(name)
        for lead, row in sorted(rows.items(), key=lambda item: item[0].name):
            for name in sorted(on.get(lead, ())):
                if (exit_anchor := records[name].exit) is not None:
                    raise KernPlanError(
                        f"{name} exits at {exit_anchor} but a kern record adjusts it as the first glyph of a break; a glyph with a live exit is on no leading side"
                    )
            for _by, name in sorted((by, name) for by, follow in row for name in on.get(follow, ())):
                record = records[name]
                anchor = record.entry if record.entry is not None else record.entry_curs_only
                if anchor is not None:
                    raise KernPlanError(
                        f"{name} carries a cursive entry anchor at {anchor} but follows a kerned break, so the kern lookup would read it after a glyph it adjusts; a `selectable: false` entry row gives every cell of its stance that anchor (`resolve_cell` in `engine/build-blood/surface.blood`). Remove the kern records that reach its following side ({following[name].name}), or give the stance's entry row `selectable: true`"
                    )

    def member_values(self) -> dict[CellPair, int]:
        """Return each member break of every facing pair whose value is not 0, with that value."""
        return {member: pair.by for pair in self.pairs if pair.by for member in pair.members}


def reported_configs(joins: JoinTable) -> tuple[str, ...]:
    """Return the configurations kern.tsv names for a table: `conform.reported_configs` of its sets (`JoinTable.sets`)."""
    return conform.reported_configs(joins.sets)


def overlay_sources(
    spec: ResolvedSpec,
    glyphs: Mapping[CellId, GlyphRecord],
    ss10_copies: Mapping[str, str] | None,
    *,
    build: bool = True,
) -> tuple[dict[str, CellId], dict[CellId, GlyphRecord]]:
    """Return each ss10 copy's source cell, its letter's isolated cell, and the glyph record of each source cell `glyphs` does not hold, under its label, as `ams draw` draws them (`minting.draw`), none without a copy. With `build` false the binary a build left runs."""
    copies = set((ss10_copies or {}).values())
    if not copies:
        return {}, {}
    drawn = minting.draw(spec, build=build)
    sources = {copy: cell for copy, cell in drawn.ss10_sources.items() if copy in copies}
    held = set(sources.values())
    return sources, {
        cell: record
        for cell, record in drawn.glyphs["realized"].items()
        if cell in held and cell not in glyphs
    }


def _kernel_inputs(
    spec: ResolvedSpec,
    table: tuple[DecisionTable, JoinTable],
    glyphs: Mapping[CellId, GlyphRecord],
    overlay: tuple[Mapping[str, CellId], Mapping[CellId, GlyphRecord]],
) -> tuple:
    """Return the five request arguments `kernel_exec.resolve_kern` takes after the spec: the minted cells, the realized ones, the reported configurations, the table, and each copy with its source cell's index."""
    sources, realized = overlay
    position = {cell: index for index, cell in enumerate(glyphs)}
    position.update({cell: len(glyphs) + index for index, cell in enumerate(realized)})
    return (
        list(glyphs.items()),
        list(realized.items()),
        reported_configs(table[1]),
        table,
        [(copy, position[source]) for copy, source in sources.items()],
    )


def _check_configs(spec: ResolvedSpec, joins: JoinTable, configs: Sequence[str]) -> None:
    """Raise `KernInternalError` unless the kernel names the configurations this module names: the reported ones (`reported_configs`), then the table whole (`table.TABLE`), then each overlay configuration not among them."""
    expected = tuple(dict.fromkeys([*reported_configs(joins), TABLE, *overlay_configs(spec)]))
    if tuple(configs) != expected:
        raise KernInternalError(
            f"the kernel's break collection names the configurations {', '.join(configs)} where the stage names {', '.join(expected)}; the two read the overlay configurations differently"
        )


def overlay_configs(spec: ResolvedSpec) -> tuple[str, ...]:
    """Return the configuration token of each feature the registry marks `overlay: isolated` (`model.isolated_overlay_active`), sorted: the configurations under which every pair of letters is a break between their ss10 copies. `conform.OVERLAY_CONFIGS` restates the same set, and `engine/test_conform.py` checks it against the registry; the kernel's break collection reads the registry the same way (`overlay_configs` in `engine/kernel-blood/kern_breaks.blood`), and `resolve` checks that the two agree."""
    return tuple(
        sorted(
            feature_config_token({tag})
            for tag, info in spec.registry.features.items()
            if info.overlay == "isolated"
        )
    )


def describe(record: KernRecord) -> str:
    """Return the record as one flow mapping in its keys' order, `by` last and `why` left out: the form the review server's kern routes show beside a value (`engine/review/kern_routes.py`), and the one the kernel's errors quote a record in (`describe_kern_record` in `engine/kernel-blood/kern_records.blood`)."""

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
    """Return the code points of the rune's components, so the runes sort in code-point order with each ligature after the bare letter it leads. A component with no code point sorts after every one that has one, and a kern glyph after every rune, in the registry's order. The kernel orders the facing pairs by the same key (`rune_order_key` in `engine/kernel-blood/kern_pairs.blood`)."""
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
    table: tuple[DecisionTable, JoinTable],
    glyphs: Mapping[CellId, GlyphRecord],
    ss10_copies: Mapping[str, str] | None = None,
    *,
    build: bool = True,
    overlay: tuple[Mapping[str, CellId], Mapping[CellId, GlyphRecord]] | None = None,
) -> KernResolution:
    """Resolve the spec's kern records over the breaks of the table `table`, a `(decision, joins)` pair (the join rows' breaks and the pairs a ZWNJ separates, under each reported configuration and the table whole), the overlay's pairs of `ss10_copies` and the kern glyphs' breaks, as the module docstring says, through the kernel's `resolve-kern` (`kernel_exec.resolve_kern`), which collects the breaks and resolves the records in one process, and decode its answer into a `KernResolution` (`_resolution_of`). Of the decision table only the cells it lists beside each boundary and their combinations are read; `glyphs` are the minted cells' glyph records, whose names are the labels the table names cells by. Each letter `ss10_copies` maps to a copy has its isolated cell as the copy's source cell, drawn by `ams draw` when no settlement minted it (`overlay_sources`, which a caller that has called it gives as `overlay`). With `build` false the program a build left runs and no compiler does, as the review server's kern routes ask. Raises `KernError` with the authoring errors the kernel reports, none of them on a narrowed spec (`engine/kernel-blood/kern_records.blood`, **Precedence.**, and `narrowed_sides` in `engine/kernel-blood/kern_sides.blood`), and `KernInternalError` with the kernel's message when an invariant the stage rests on fails."""
    sources, realized = overlay or overlay_sources(spec, glyphs, ss10_copies, build=build)
    answer = kernel_exec.resolve_kern(
        spec, *_kernel_inputs(spec, table, glyphs, (sources, realized)), build=build
    )
    return _resolution_of(spec, table, glyphs, answer, sources, realized)


def _resolution_of(
    spec: ResolvedSpec,
    table: tuple[DecisionTable, JoinTable],
    glyphs: Mapping[CellId, GlyphRecord],
    answer: kernel_exec.ResolvedKern,
    sources: Mapping[str, CellId],
    realized: Mapping[CellId, GlyphRecord],
) -> KernResolution:
    """Decode a `resolve-kern` answer into a `KernResolution`, raising in this order: an internal error, then configurations the kernel names otherwise than this module (`_check_configs`), then the authoring errors. Each side becomes one `Side`, shared by every cell and pair that names it; each decider's record is the record at its position in `_all_records` order, which holds a record equal to the one the kernel read; and the overlay sources, the realized records and the cosmetic copies' sources are this module's own."""
    if answer.internal is not None:
        raise KernInternalError(answer.internal)
    _check_configs(spec, table[1], answer.breaks.configs)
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
                configs=tuple(config for config in pair.configs if config != TABLE),
                members=pair.members,
            )
            for pair in answer.pairs
        ),
        realized=every,
        cosmetic_sources=_cosmetic_sources(spec, glyphs),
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
    """Every kern record of the spec in the order the kernel counts them (`KernRecords` in `engine/kernel-blood/kern_records.blood`), which a decider's record position indexes: each rune's block in the spec's order, then each kern glyph's in the registry's order, then each kern group's in the glyph file's order."""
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
    """Return `kern-classes.json`'s document without the word space's part, as the module docstring says, over the settled cells' glyphs `glyphs` and the `.ss10` copies."""
    leading, following = resolution.glyph_sides(glyphs)
    return {
        "format": KERN_CLASSES_FORMAT,
        "leading": {name: side.name for name, side in sorted(leading.items())},
        "following": {name: side.name for name, side in sorted(following.items())},
        "values": [[pair.leading.name, pair.following.name, pair.by] for pair in resolution.pairs],
    }


def lookup_document(resolution: KernResolution, glyphs: Mapping[CellId, GlyphRecord]) -> dict:
    """Return the resolution as a kern request carries it (`engine/build-blood/kern_compile.blood`), from which the font compile plans and writes the kern lookup as a build does: `kern-classes.json`'s document, without the pairs whose value is 0, and the `[entry, exit]` of each settled cell's glyph that has an anchor, the entry live or coverage-only."""
    anchors = {}
    for record in glyphs.values():
        entry = record.entry if record.entry is not None else record.entry_curs_only
        if entry is not None or record.exit is not None:
            anchors[record.name] = [entry, record.exit]
    kerned = replace(resolution, pairs=tuple(pair for pair in resolution.pairs if pair.by))
    return {"classes": classes_document(kerned, glyphs), "anchors": anchors}
