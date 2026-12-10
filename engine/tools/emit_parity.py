"""Hold the build crate's emission (`engine/build-rs/src/emit.rs`, run through `engine/tools/emit_exec.py`) equal to the Python emitters it ports, `emit_gsub` and `emit_gpos` as `run_build._run_glyph_chain` and `run_build.run_emitted_order` run them over the glyph chain's records.

`python_emission` runs the Python emitters over one build's tables and the chain's answer and returns an `Output`: the six texts emit.rs names (the GSUB text, the `curs` text, the kern text, `behavior_classes.json`, the shipped order, and the plan, which `plan_text` writes from the Python objects as emit.rs specifies it), each configuration's shipped-order context, the two counts `pipeline_summary.json` records, the plan's objects, or the refusal `(exception name, message)`. `crate_emission` runs the crate over the same build and decodes its plan (`emit_exec.decode_plan`). `differences` names where two outputs differ, text by text, and where the crate's decoded plan differs from the Python objects read-back takes.

`engine/test_emit_parity.py` runs the comparison over kernel builds of the pipeline's mini fixture and of `engine/test_kern_glyphs.py`'s marked alphabet. The engine suite reads no live artifact (`engine/conftest.py`), so the comparison over the build is this module's command: `uv run python -m engine.tools.emit_parity [--build <dir>]` reads the tables `run_build` left under the build directory (engine/out/build by default), runs the chain, runs both emissions over it, compares them, and holds the crate's texts to the build's own files: `Senior.fea` ends in the rune feature text (`compile_font.RuneFea.text`) after the Latin features and a blank line, and `behavior_classes.json` is the crate's. It prints the texts' sizes, both sides' times and the crate's resident peak, and exits 1 on any difference.

This module and the test are the parity harness of the emitters' port, which its cutover deletes.
"""

from __future__ import annotations

import argparse
import dataclasses
import gzip
import hashlib
import json
import sys
import time
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from engine.pipeline import compile_font, conform, emit_gpos, emit_gsub, glyph_chain_exec, run_build
from engine.pipeline import table as table_module
from engine.pipeline.defects import read_allow
from engine.pipeline.model import CellId, GlyphRecord, ResolvedSpec
from engine.tools import emit_exec
from engine.tools.peak_rss import format_gb


@dataclass
class Output:
    """What one implementation emitted, as the module docstring says; `refused` is `(exception name, message)` with everything else empty. `seconds` is the emission's wall time."""

    texts: dict[str, str] = field(default_factory=dict)
    contexts: dict[str, str] = field(default_factory=dict)
    gsub_rule_count: int = 0
    kern_rules: int = 0
    plan: emit_exec.Plan | None = None
    refused: tuple[str, str] | None = None
    seconds: float = 0.0
    peak_rss: int | None = None


def read_tables(out_dir: Path, configs: Sequence[str]) -> tuple[str, dict[str, tuple]]:
    """Each configuration's decision table, read through its windows head (`table.read_windows_head`), and its join table, as `run_build.build_tables` hands them to the emitters, beside the stamp every head carries."""
    tables: dict[str, tuple] = {}
    stamps = set()
    for config in configs:
        stamp, decision = table_module.read_windows_head(out_dir, config)
        stamps.add(stamp)
        tables[config] = (decision, table_module.read_join_tsv(out_dir / f"joins-{config}.tsv"))
    if len(stamps) != 1:
        raise ValueError(f"the heads under {out_dir} carry the stamps {sorted(stamps)}, not one")
    return stamps.pop(), tables


def edit_head(build: Path, config: str, edit: Callable[[dict[str, Any]], None]) -> None:
    """Rewrite configuration `config`'s head line under `build` through `edit`, which changes the parsed line in place, and stamp its windows head with the new head file's size and sha256, so both readers read the edited table as a committed one. The head file is the one the windows head's stamp names."""
    head_path = table_module.windows_head_path(build, config)
    head = json.loads(head_path.read_text())
    head_file = Path(build) / head["stamps"][table_module.HEAD_FILE_STAMP]["name"]
    marker, payload = gzip.decompress(head_file.read_bytes()).decode().rstrip("\n").split("\t", 1)
    document = json.loads(payload)
    edit(document)
    packed = gzip.compress(f"{marker}\t{json.dumps(document, separators=(',', ':'))}\n".encode())
    head_file.write_bytes(packed)
    head["stamps"][table_module.HEAD_FILE_STAMP] = {
        "name": head_file.name,
        "size": len(packed),
        "sha256": hashlib.sha256(packed).hexdigest(),
    }
    head_path.write_text(json.dumps(head))


def plan_text(
    gsub: emit_gsub.GsubPlan,
    cursive: Mapping[int, Mapping[str, emit_gpos.Registration]],
    kern: emit_gpos.KernPlan,
) -> str:
    """The plan emit.rs specifies, written from the Python objects read-back takes."""
    classes: list[list[str]] = []
    positions: dict[tuple[str, ...], int] = {}

    def class_of(members: frozenset[str]) -> int:
        key = tuple(sorted(members))
        if key not in positions:
            positions[key] = len(classes)
            classes.append(list(key))
        return positions[key]

    rows = []
    for rule in gsub.settle_rules:
        backtrack = None if rule.backtrack is None else class_of(rule.backtrack)
        lookahead = [class_of(slot) for slot in rule.lookahead]
        rows.append(
            [
                rule.input_glyph,
                backtrack,
                lookahead,
                rule.outcome,
                [[name, index] for name, index in rule.sources],
            ]
        )

    def mapping(pairs: Mapping[str, str]) -> dict[str, str]:
        return dict(sorted(pairs.items()))

    stage = gsub.namer_dot_stage
    document = {
        "format": emit_exec.PLAN_FORMAT,
        "classes": classes,
        "gsub": {
            "rule_count": gsub.rule_count,
            "marker_glyphs": mapping(gsub.marker_glyphs),
            "locked_glyphs": mapping(gsub.locked_glyphs),
            "named_glyphs": sorted(gsub.named_glyphs),
            "ss10_input": mapping(gsub.ss10_input),
            "formation_guarded_rows": [
                [list(row.sequence), [sorted(slot) for slot in row.lookahead], row.ligature]
                for row in gsub.formation_guarded_rows
            ],
            "formation_plain": [
                [list(components), ligature] for components, ligature in gsub.formation_plain
            ],
            "marker_lines": {feature: mapping(pairs) for feature, pairs in sorted(gsub.marker_lines.items())},
            "settle_rules": rows,
            "namer_dot_stage": None if stage is None else [stage[0], stage[1], sorted(stage[2])],
            "namer_midword": sorted(gsub.namer_midword),
            "calt_stages": list(gsub.calt_stages),
            "cosmetic_lines": {
                feature: mapping(pairs) for feature, pairs in sorted(gsub.cosmetic_lines.items())
            },
        },
        "cursive": [
            [
                y,
                [
                    [name, None if entry is None else list(entry), None if exit_ is None else list(exit_)]
                    for name, (entry, exit_) in sorted(glyphs.items())
                ],
            ]
            for y, glyphs in sorted(cursive.items())
        ],
        "kern": [
            [rule.lead_class, list(rule.lead), rule.follow_class, list(rule.follow), rule.value]
            for rule in kern.rules
        ],
    }
    return json.dumps(document, separators=(",", ":")) + "\n"


def python_emission(
    spec: ResolvedSpec,
    tables: Mapping[str, tuple],
    chain: glyph_chain_exec.GlyphChain,
    midword: Collection[str],
) -> Output:
    """The Python emitters over `tables` and the chain's answer, as `run_build._run_glyph_chain` and `run_build.run_emitted_order` run them."""
    output = Output()
    start = time.perf_counter()
    groups = chain.glyphs
    cells = groups["cells"]
    try:
        kern_plan = emit_gpos.kern_plan(glyph_chain_exec.kern_resolution(spec, chain), cells)
        gsub = emit_gsub.emit_gsub(
            spec,
            tables,
            glyphs={**cells, **groups["bare"], **groups["variation"]},
            ss10_copies=chain.ss10_copies,
            cosmetic_substitutions=chain.cosmetic_substitutions,
            namer_midword=midword,
        )
        classes = sorted({*emit_gsub.behavior_classes(gsub), *kern_plan.behavior_classes()})
    except (emit_gsub.EmitError, emit_gpos.KernPlanError) as error:
        output.refused = (type(error).__name__, str(error))
        output.seconds = time.perf_counter() - start
        return output
    curs_glyphs: dict[CellId, GlyphRecord] = {
        **cells,
        **groups["bare"],
        **groups["copies"],
        **groups["cosmetic"],
    }
    cursive = emit_gpos.cursive_registrations(curs_glyphs, spec=spec)
    output.texts = {
        "substitution": gsub.fea_text,
        "cursive": emit_gpos.emit_curs(curs_glyphs, spec=spec),
        "kern": emit_gpos.emit_kern(kern_plan),
        "behavior_classes": json.dumps(
            {"format": emit_gsub.BEHAVIOR_CLASSES_FORMAT, "classes": list(classes)}, indent=2
        )
        + "\n",
        "emitted_order": emit_gsub.emitted_order_tsv(spec, tables),
        "plan": plan_text(gsub, cursive, kern_plan),
    }
    output.contexts = {
        config: emit_gsub.emitted_context_tsv(spec, config, entry[0]) for config, entry in tables.items()
    }
    output.gsub_rule_count = gsub.rule_count
    output.kern_rules = len(kern_plan.rules)
    output.plan = emit_exec.Plan(
        dataclasses.replace(gsub, fea_text="", class_definitions=[]), cursive, kern_plan
    )
    output.seconds = time.perf_counter() - start
    return output


def chain_request(
    spec: ResolvedSpec,
    build: Path,
    configs: Sequence[str],
    inputs: str,
    midword: Collection[str],
    *,
    allow: Collection[str] = (),
    joins: Mapping[str, Path] | None = None,
) -> dict[str, Any]:
    """The glyph chain's request over `configs`' tables under `build`, writing nothing, with every emitted text and the contexts answered."""
    request = glyph_chain_exec.request_document(
        spec,
        build,
        configs,
        inputs,
        namer_dots=run_build.namer_dot_glyphs(),
        allow=allow,
        joins=joins,
    )
    request["emit"] = emit_exec.emit_field(midword, contexts=True)
    return request


def crate_emission(
    spec: ResolvedSpec, request: Mapping[str, Any]
) -> tuple[glyph_chain_exec.GlyphChain, Output]:
    """The chain's answer and the crate's emission over `request`, with the crate's plan decoded."""
    start = time.perf_counter()
    ran = emit_exec.run(spec, request)
    seconds = time.perf_counter() - start
    emission = ran.emission
    assert emission is not None
    output = Output(seconds=seconds, peak_rss=ran.peaks.resident, refused=emission.refused)
    if emission.refused is None:
        output.texts = dict(emission.texts)
        output.contexts = dict(emission.contexts)
        output.gsub_rule_count = emission.gsub_rule_count
        output.kern_rules = emission.kern_rules
        output.plan = emit_exec.decode_plan(emission.texts["plan"])
    return ran.chain, output


def _first_difference(left: str, right: str) -> str:
    left_lines, right_lines = left.splitlines(), right.splitlines()
    for number, (one, other) in enumerate(zip(left_lines, right_lines), 1):
        if one != other:
            return f"line {number}: {one[:160]!r} vs {other[:160]!r}"
    return f"{len(left_lines)} lines vs {len(right_lines)} lines, {len(left)} vs {len(right)} characters"


def differences(python: Output, crate: Output) -> list[str]:
    """Where the two outputs differ."""
    found: list[str] = []
    if python.refused != crate.refused:
        found.append(f"refusal: {python.refused!r} vs {crate.refused!r}")
        return found
    if python.refused is not None:
        return found
    for name in emit_exec.EMITTED:
        if python.texts.get(name) != crate.texts.get(name):
            found.append(
                f"{name}: {_first_difference(python.texts.get(name, ''), crate.texts.get(name, ''))}"
            )
    if python.contexts != crate.contexts:
        for config in sorted({*python.contexts, *crate.contexts}):
            if python.contexts.get(config) != crate.contexts.get(config):
                found.append(
                    f"context {config}: {_first_difference(python.contexts.get(config, ''), crate.contexts.get(config, ''))}"
                )
    if (python.gsub_rule_count, python.kern_rules) != (crate.gsub_rule_count, crate.kern_rules):
        found.append(
            f"counts: {(python.gsub_rule_count, python.kern_rules)} vs {(crate.gsub_rule_count, crate.kern_rules)}"
        )
    if python.plan is not None and crate.plan is not None:
        if python.plan.gsub != crate.plan.gsub:
            for name in (field.name for field in dataclasses.fields(emit_gsub.GsubPlan)):
                if getattr(python.plan.gsub, name) != getattr(crate.plan.gsub, name):
                    found.append(f"decoded plan: GsubPlan.{name} differs")
        if python.plan.cursive != crate.plan.cursive:
            found.append("decoded plan: the cursive registrations differ")
        if python.plan.kern != crate.plan.kern:
            found.append("decoded plan: the kern plan differs")
    return found


def compare(
    spec: ResolvedSpec,
    build: Path,
    configs: Sequence[str],
    midword: Collection[str],
    *,
    allow: Collection[str] = (),
    joins: Mapping[str, Path] | None = None,
) -> tuple[Output, Output, list[str]]:
    """Both emissions over `configs`' tables under `build` and the chain the crate answers over them, with their differences."""
    inputs, tables = read_tables(build, configs)
    if joins:
        tables = {
            config: (decision, table_module.read_join_tsv(Path(joins[config])) if config in joins else table)
            for config, (decision, table) in tables.items()
        }
    request = chain_request(spec, build, configs, inputs, midword, allow=allow, joins=joins)
    chain, crate = crate_emission(spec, request)
    python = python_emission(spec, tables, chain, midword)
    return python, crate, differences(python, crate)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Hold the crate's emission over a build to the Python emitters' and to the build's own files."
    )
    parser.add_argument("--build", type=Path, default=run_build.OUT_DIR)
    args = parser.parse_args(argv)
    build: Path = args.build
    spec = run_build.load_default_spec()
    midword = compile_font.load_font_sources().midword_glyphs()
    python, crate, found = compare(
        spec,
        build,
        conform.SETTLEMENT_CONFIGS,
        midword,
        allow=read_allow(run_build.CONTACT_ALLOW_YAML),
    )
    if crate.refused is None:
        for name, text in crate.texts.items():
            print(f"{name}: {len(text.encode())} bytes")
        print(f"rule rows {crate.gsub_rule_count}, kern rules {crate.kern_rules}")
        rune_fea = compile_font.RuneFea(
            crate.texts["substitution"], crate.texts["cursive"], crate.texts["kern"]
        ).text
        sidecar = (build / run_build.FEA_FILE).read_text()
        if not sidecar.endswith("\n\n" + rune_fea + "\n"):
            found.append(f"{run_build.FEA_FILE} does not end in the crate's rune feature text")
        else:
            print(
                f"{run_build.FEA_FILE}: its last {len(rune_fea.encode()) + 1} bytes are the crate's rune feature text"
            )
        if (build / "behavior_classes.json").read_text() != crate.texts["behavior_classes"]:
            found.append("behavior_classes.json is not the crate's")
    else:
        print(f"both refused: {crate.refused}")
    print(
        f"python emission {python.seconds:.2f}s; crate chain and emission {crate.seconds:.2f}s, peak {format_gb(crate.peak_rss) if crate.peak_rss else 'unread'}"
    )
    for line in found:
        print(f"DIFFERENT: {line}")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
