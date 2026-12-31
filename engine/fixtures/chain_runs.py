"""What the program makes over a table a test has built (`table_runs.build_tables`), from a spec of the test's own: the glyph chain (`ams glyph-chain`, `engine/build-blood/glyph_chain.blood`), with the emission it answers when it is asked for one, and everything a build does once its table is written (`ams after-tables`, `engine/build-blood/after_tables.blood`). The opening comments of those files, and of `engine/build-blood/after_request.blood`, specify the requests, the files and the answers. A build of a checkout makes the same runs in its own process (`ams build`).

The kern stage's refusals come back as `kern.resolve` raises them: `kern.KernError` with the authoring errors and `kern.KernInternalError` with an invariant's message. A run that exits otherwise than 0 raises `ams_program.RunError` with its message. `emission` and `built_emission` give the substitutions, the joins, the kerning and the glyphs a build ships for a table, for the tests that compile a font of their own.
"""

from __future__ import annotations

import dataclasses
import json
import tempfile
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from engine.fixtures import compile_runs, spec_facts, sweep_facts, table_runs
from engine.pipeline import kern, kern_inventory, kernel_exec, labels, minting
from engine.pipeline.defects import Defect
from engine.pipeline.model import CellId, GlyphRecord, ResolvedSpec
from engine.pipeline.table import DecisionTable, JoinTable
from engine.tools import ams_program

REPO_ROOT = Path(__file__).resolve().parents[2]
CONTACT_ALLOW_YAML = REPO_ROOT / "engine" / "contact-allow.yaml"
NAMER_DOTS = ("periodcentered", "periodcentered.lowered")
# The files whose text the chain's answer holds when the request names them in `answered`, in that order.
ANSWERABLE = ("kern_tsv", "kern_classes", "glyph_facts")
# The texts an emission can write or answer, each named in a request's `emit.outputs` (`engine/build-blood/emit.blood`).
EMITTED = ("substitution", "cursive", "kern", "behavior_classes", "emitted_order", "plan")


def feature_labels(spec: ResolvedSpec) -> dict[str, str]:
    """Return the name apps show for each stylistic set the registry gives a `label`, in tag order."""
    return {tag: info.label for tag, info in sorted(spec.registry.features.items()) if info.label is not None}


def namer_dot_glyphs() -> dict[CellId, GlyphRecord]:
    """The namer dot's two drawings, from the punctuation file, which a request holds (`namer_dots`)."""
    raw = yaml.safe_load((REPO_ROOT / "glyph_data" / "punctuation.yaml").read_text())["glyphs"]
    records: dict[CellId, GlyphRecord] = {}
    for name in NAMER_DOTS:
        definition = raw[f"{name}.prop"]
        records[CellId(name, "cmap", None, None, ())] = GlyphRecord(
            name=name, bitmap=tuple(definition["bitmap"]), y_offset=definition.get("y_offset", 0)
        )
    return records


def request_document(
    spec: ResolvedSpec,
    directory: Path,
    inputs: str,
    *,
    allow: Collection[str] = (),
    configs: Sequence[str] | None = None,
    answered: Sequence[str] = (),
    joins: Path | None = None,
    emit: Mapping[str, Any] | None = None,
    compile: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """The glyph chain's request over the table under `directory`, stamped `inputs`, which names no path for the program to write a file at: the contact allow-list's signatures `allow`; the combinations kern.tsv and the inventory report (`configs`), each a combination of the table's sets, or the spec's when None; the files of `ANSWERABLE` whose text the answer holds (`answered`); a join table in place of the build's (`joins`); and the emission and the compile, each left out where there is none."""
    dots = [
        {"name": record.name, "bitmap": list(record.bitmap), "y_offset": record.y_offset}
        for record in namer_dot_glyphs().values()
    ]
    tables = sweep_facts.table_field(directory)
    document: dict[str, Any] = {
        "format": "ams-glyph-chain-request/2",
        "inputs": inputs,
        "table": tables if joins is None else {**tables, "joins": str(joins)},
        "configs": list(labels.reported_configs(spec_facts.table_sets(spec)) if configs is None else configs),
        **minting.spec_extras(spec),
        "namer_dots": dots,
        "allow": sorted(set(allow)),
        "outputs": dict.fromkeys(("kern_tsv", "kern_classes", "glyph_facts", "summary")),
        "answered": list(answered),
    }
    for name, section in (("emit", emit), ("compile", compile)):
        if section is not None:
            document[name] = dict(section)
    return document


@dataclass(frozen=True)
class GlyphChain:
    """A chain's answer: every minted glyph by group, each a mapping from cell to record in minting order; each letter's ss10 copy and each copy's source cell; each cosmetic set's substitutions and each cosmetic copy's source cell; each variation selector's sequences by code point; the `pipeline_summary.json` fields the chain decides; the defect gates' findings in report order; the texts of the files the request asked the answer for; and the kern stage's resolution as `resolve-kern` answers it."""

    glyphs: dict[str, dict[CellId, GlyphRecord]]
    ss10_copies: dict[str, str]
    ss10_sources: dict[str, CellId]
    cosmetic_sources: dict[str, CellId]
    cosmetic_substitutions: dict[str, dict[str, str]]
    variation_sequences: dict[int, dict[int, str]]
    texts: dict[str, str]
    summary: dict[str, Any]
    errors: tuple[Defect, ...]
    flags: tuple[Defect, ...]
    blessed: tuple[Defect, ...]
    unused_records: tuple[str, ...]
    waiting_on_absent_family: tuple[str, ...]
    resolution: dict[str, Any]


def _chain_of(answer: Mapping[str, Any]) -> GlyphChain:
    """The chain an answer holds, or the kern stage's refusal it is, raised."""
    if "kern_issues" in answer:
        raise kern.KernError([(code, message) for code, message in answer["kern_issues"]])
    if "kern_internal" in answer:
        raise kern.KernInternalError(answer["kern_internal"])
    found = answer["defects"]
    return GlyphChain(
        **minting.decode_minted(answer),
        texts=answer["texts"],
        summary=answer["summary"],
        errors=tuple(Defect(*finding) for finding in found["errors"]),
        flags=tuple(Defect(*finding) for finding in found["flags"]),
        blessed=tuple(Defect(*finding) for finding in found["blessed"]),
        unused_records=tuple(found["unused_records"]),
        waiting_on_absent_family=tuple(found["waiting_on_absent_family"]),
        resolution=answer["resolution"],
    )


def _answered(spec: ResolvedSpec, request: Mapping[str, Any]) -> dict[str, Any]:
    ams_program.ensure_built()
    with tempfile.TemporaryDirectory() as scratch:
        path = Path(scratch) / "request.json"
        path.write_text(json.dumps(request))
        return json.loads(
            ams_program.output("build", ["glyph-chain", str(kernel_exec._spec_dump(spec)), str(path)])
        )


def glyph_chain(spec: ResolvedSpec, directory: Path, inputs: str, **options: Any) -> GlyphChain:
    """The glyph chain over the table under `directory`, stamped `inputs`, with `request_document`'s `options`, which ask for no emission."""
    return _chain_of(_answered(spec, request_document(spec, directory, inputs, **options)))


def kern_resolution(
    spec: ResolvedSpec, chain: GlyphChain, table: tuple[DecisionTable, JoinTable]
) -> kern.KernResolution:
    """The kern stage's resolution in a chain's answer over `table`, the decision and join table the chain read, as a `kern.KernResolution`, which the review server's kern routes resolve in Python (`kern.resolve`), for the tests that hold the two equal: decoded over the cells its indexes count through as `kern.resolve` decodes `resolve-kern`'s (`kernel_exec.resolution_of`, `kern._resolution_of`, which holds the configurations to the table's and the overlay's), with the answer's ss10 and cosmetic copies' sources."""
    cells, realized = chain.glyphs["cells"], chain.glyphs["realized"]
    counted = kernel_exec.kern_cells(spec, list(cells.items()), list(realized.items()))
    resolved = kernel_exec.resolution_of(spec, chain.resolution, counted)
    resolution = kern._resolution_of(spec, table, cells, resolved, chain.ss10_sources, realized)
    return dataclasses.replace(resolution, cosmetic_sources=dict(chain.cosmetic_sources))


@dataclass(frozen=True)
class SettleRule:
    """One row of the settlement lookup as an emission's plan lists it: the input glyph, the backtrack class if there is one, the lookahead slots that are not empty, nearest first, the outcome, and the table rules folded into the row, each a configuration and a rule's index in its table."""

    input_glyph: str
    backtrack: frozenset[str] | None
    lookahead: tuple[frozenset[str], ...]
    outcome: str
    sources: tuple[tuple[str, int], ...]


@dataclass(frozen=True)
class Emission:
    """What the font builder gives for one build's tables (`emission`): the glyph chain, the emission's texts by name (`EMITTED`), each table's label context for the shipped-order walk, and the row and rule counts it answers; or, for an emission it refuses, the refusal's class and message, with no text."""

    chain: GlyphChain
    texts: Mapping[str, str]
    context: str | None
    gsub_rule_count: int
    kern_rules: int
    refused: tuple[str, str] | None = None

    @property
    def glyphs(self) -> dict[CellId, GlyphRecord]:
        """Every glyph the font of these texts holds beside the ones a compile adds, in the order the build compiles them."""
        groups = ("cells", "bare", "copies", "cosmetic", "variation", "dots")
        return {cell: record for group in groups for cell, record in self.chain.glyphs[group].items()}

    def code(self, *, kern: bool = True) -> list[Any]:
        """The rune feature code, the statements of the emission's three parts in the order the build compiles them (`engine/build-blood/emit.blood`), or those without the kern lookup."""
        parts = ("substitution", "cursive", "kern") if kern else ("substitution", "cursive")
        return [statement for part in parts for statement in json.loads(self.texts[part])]

    @property
    def plan(self) -> dict[str, Any]:
        """The plan read-back checks a font of these texts against, as `engine/build-blood/emit.blood` specifies it."""
        return json.loads(self.texts["plan"])

    def settle_rules(self) -> list[SettleRule]:
        """The plan's settlement rows, in the order the lookup ships them."""
        plan = self.plan
        classes = [frozenset(members) for members in plan["classes"]]
        return [
            SettleRule(
                glyph,
                None if backtrack is None else classes[backtrack],
                tuple(classes[slot] for slot in lookahead),
                outcome,
                tuple((config, index) for config, index in sources),
            )
            for glyph, backtrack, lookahead, outcome, sources in plan["gsub"]["settle_rules"]
        ]


def emission(
    spec: ResolvedSpec,
    directory: Path,
    *,
    inputs: str,
    midword: Collection[str] = (),
    extras: Mapping[str, Any] | None = None,
    answered: Sequence[str] = (),
) -> Emission:
    """The glyph chain and the emission over the table under `directory`, which a table build left there with the stamp `inputs`. `midword` names the glyphs after which the namer dot keeps its height, and `extras` request fields in place of the ones `spec` gives. The chain refuses what a build's does, a letter whose isolated cell has a live side among it, which ·May's has in `mini_spec`."""
    asked = {
        "midword": sorted(midword),
        "labels": feature_labels(spec),
        "outputs": dict.fromkeys(EMITTED),
        "answered": list(EMITTED),
        "context": True,
    }
    request = request_document(spec, directory, inputs, answered=answered, emit=asked) | dict(extras or {})
    answer = _answered(spec, request)
    chain, emitted = _chain_of(answer), answer["emission"]
    if "refused" in emitted:
        error, message = emitted["refused"]
        return Emission(chain, {}, None, 0, 0, (error, message))
    return Emission(
        chain, emitted["texts"], emitted["context"], emitted["gsub_rule_count"], emitted["kern_rules"]
    )


def built_emission(spec: ResolvedSpec, directory: Path, **options: Any) -> Emission:
    """`emission` over the table the kernel builds into `directory` first."""
    table_runs.build_tables(spec, directory)
    return emission(spec, directory, inputs=table_runs.UNNAMED_INPUTS, **options)


class AfterTablesRefused(Exception):
    """An after-tables run's refusal of the sources: the name of its class (`name`), its message, and a kern record error's issues."""

    def __init__(self, name: str, message: str, issues: Sequence[Sequence[str]] = ()) -> None:
        super().__init__(message)
        self.name = name
        self.issues = tuple((code, text) for code, text in issues)


def after_tables_request(
    spec: ResolvedSpec,
    tables_dir: Path,
    inputs: str,
    out_dir: Path,
    *,
    allow: Collection[str],
    commit: str | None,
    ship: bool,
    root: Path = REPO_ROOT,
) -> dict[str, Any]:
    """The request of an after-tables run over the table under `tables_dir`, stamped `inputs`, that writes every file of a build under `out_dir`, the kern inventory among them, from the glyph files, the glyph-name map and the Manual pages of the checkout `root`. With `ship` the emission answers the shipped order and the table's label context too, which a whole build hands to its walk in memory."""
    glyph_files, names = compile_runs.font_data(root)

    def at(name: str) -> str:
        return str(out_dir / name)

    chain = request_document(
        spec,
        tables_dir,
        inputs,
        allow=allow,
        emit={
            # Null, so the run takes the namer dot's mid-word glyphs from the compile's glyph files.
            "midword": None,
            "labels": feature_labels(spec),
            "outputs": {**dict.fromkeys(EMITTED), "behavior_classes": at("behavior_classes.json")},
            "answered": ["emitted_order", "plan"] if ship else ["plan"],
            "context": ship,
        },
        compile={
            "glyph_files": [str(path) for path in glyph_files],
            "glyph_names": str(names),
            "outputs": {"regular": at("Senior-Regular.otf"), "bold": at("Senior-Bold.otf")},
        },
    )
    return {
        "format": "ams-after-tables-request/2",
        "chain": chain,
        "outputs": {
            "kern_tsv": at("kern.tsv"),
            "readback_summary": at("readback_summary.json"),
            "kern_classes": at("kern-classes.json"),
            "glyph_facts": at("Senior.glyph-facts.json"),
            "pipeline_summary": at("pipeline_summary.json"),
        },
        "leftover": at("Senior-Regular.layout-base.json"),
        "ship": None,
        "commit": commit,
        "root": str(root),
        "inventory": {
            "pages": [{"name": name, "path": str(root / name)} for name in kern_inventory.MANUAL_PAGES],
            "glyph_names": str(root / kern_inventory.GLYPH_NAMES.name),
            "target": at(kern_inventory.KERN_INVENTORY_JSON),
        },
    }


@dataclass(frozen=True)
class AfterTables:
    """What an after-tables run that wrote everything came to: the object `pipeline_summary.json` holds; each phase that ran, `{"name", "seconds", "resident", "footprint"}`; and the lines it printed."""

    summary: dict[str, Any]
    phases: list[dict[str, Any]]
    lines: list[str]


def after_tables(
    spec: ResolvedSpec,
    tables_dir: Path,
    inputs: str,
    out_dir: Path,
    *,
    allow: Collection[str] = (),
    commit: str | None = None,
    root: Path = REPO_ROOT,
) -> AfterTables:
    """Run what follows a build's table over the one under `tables_dir`, stamped `inputs`, into the directory `out_dir` (`after_tables_request`). Raises `AfterTablesRefused` for a refusal of the sources."""
    request = after_tables_request(
        spec, tables_dir, inputs, out_dir, allow=allow, commit=commit, ship=False, root=root
    )
    lines: list[str] = []
    dump = str(kernel_exec._spec_dump(spec))
    answer = table_runs.answer(["after-tables", "--timings", dump], request, say=lines.append)
    if "refused" in answer:
        refused = answer["refused"]
        raise AfterTablesRefused(refused["class"], refused["message"], refused.get("issues", ()))
    return AfterTables(answer["summary"], answer["phases"], lines)
