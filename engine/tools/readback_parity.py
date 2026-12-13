"""Hold the build crate's read-back (`engine/build-rs/src/readback.rs`, run through `engine/tools/readback_exec.py`) equal to the Python read-back it ports, `readback.verify_font`, and to `glyph_facts.check_coverage`.

`plan_text` writes the plan `ams-emit-plan/1` (`engine/build-rs/src/emit.rs` specifies it) from the Python objects `verify_font` takes, so a font and a plan held in memory, a test's corrupted ones among them, can be handed to the crate. `compare` runs both over one font and plan and returns where they differ: the summary text `run_build` writes to `readback_summary.json`, byte for byte, and the coverage message. A run the crate refuses differs unless Python raised too.

`engine/test_readback_parity.py` runs the comparison over kernel builds of the pipeline's mini fixture and corruptions of them. The engine suite reads no live artifact (`engine/conftest.py`), so the comparison over the build is this module's command: `uv run python -m engine.tools.readback_parity [--build <dir>]` takes the plan from the crate's emission over the build's tables (`emit_exec`), the variation sequences and the glyph-facts sidecar from its glyph chain, runs both read-backs over the build's Senior-Regular.otf with Senior-Bold.otf beside it, prints both sides' times and the crate's resident peak, and exits 1 on any difference.

This module and the test are the parity harness of read-back's port, which its cutover deletes.
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
import time
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from engine.pipeline import emit_gpos, emit_gsub, glyph_facts, readback
from engine.tools import readback_exec
from engine.tools.peak_rss import format_gb

PLAN_FORMAT = "ams-emit-plan/1"


def plan_text(
    gsub: emit_gsub.GsubPlan,
    cursive: Mapping[int, Mapping[str, emit_gpos.Registration]],
    kern: emit_gpos.KernPlan | None,
) -> str:
    """The plan emit.rs specifies, written from the Python objects read-back takes; no kern plan is a plan with no kern rule."""
    classes: list[list[str]] = []
    positions: dict[tuple[str, ...], int] = {}

    def class_of(members: frozenset[str]) -> int:
        key = tuple(sorted(members))
        if key not in positions:
            positions[key] = len(classes)
            classes.append(list(key))
        return positions[key]

    def mapping(pairs: Mapping[str, str]) -> dict[str, str]:
        return dict(sorted(pairs.items()))

    rows = [
        [
            rule.input_glyph,
            None if rule.backtrack is None else class_of(rule.backtrack),
            [class_of(slot) for slot in rule.lookahead],
            rule.outcome,
            [[name, index] for name, index in rule.sources],
        ]
        for rule in gsub.settle_rules
    ]
    stage = gsub.namer_dot_stage
    document = {
        "format": PLAN_FORMAT,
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
            for rule in (kern.rules if kern is not None else ())
        ],
    }
    return json.dumps(document, separators=(",", ":")) + "\n"


@dataclass
class Side:
    """One implementation's result: the summary text or the error it raised, the coverage message, and its wall time."""

    summary: str | None = None
    error: str | None = None
    coverage: str | None = None
    seconds: float = 0.0
    peak_rss: int | None = None


def python_side(
    font: Path,
    gsub: emit_gsub.GsubPlan,
    cursive: Mapping[int, Mapping[str, emit_gpos.Registration]],
    *,
    kern: emit_gpos.KernPlan | None = None,
    variation_sequences: Mapping[int, Mapping[int, str]] | None = None,
    bold: Path | None = None,
    coverage: tuple[str, Iterable[str]] | None = None,
) -> Side:
    """`readback.verify_font`'s summary text, or the exception it raised, and `glyph_facts.check_coverage`'s message."""
    side = Side()
    start = time.perf_counter()
    try:
        report = readback.verify_font(
            font, gsub, cursive, kern=kern, variation_sequences=variation_sequences, bold_path=bold
        )
        side.summary = json.dumps(report, indent=2) + "\n"
    except Exception as error:  # noqa: BLE001 - a raise is one outcome the crate must match by refusing
        side.error = f"{type(error).__name__}: {error}"
    if coverage is not None and side.error is None:
        from fontTools.ttLib import TTFont

        try:
            glyph_facts.check_coverage(
                TTFont(str(font)).getGlyphOrder(), json.loads(coverage[0]), coverage[1]
            )
        except glyph_facts.GlyphFactsError as error:
            side.coverage = str(error)
    side.seconds = time.perf_counter() - start
    return side


def crate_side(
    font: Path,
    plan: str,
    *,
    variation_sequences: Mapping[int, Mapping[int, str]] | None = None,
    bold: Path | None = None,
    coverage: tuple[str, Iterable[str]] | None = None,
) -> Side:
    """The crate's summary text over `plan`, a plan's text, or the refusal it raised, and its coverage message."""
    side = Side()
    with tempfile.TemporaryDirectory() as scratch:
        plan_path = Path(scratch) / "plan.json"
        plan_path.write_text(plan)
        request = readback_exec.request_document(
            font, plan_path, bold=bold, variation_sequences=variation_sequences, coverage=coverage
        )
        start = time.perf_counter()
        try:
            answer = readback_exec.run(request)
        except readback_exec.ReadbackRunError as error:
            side.error = str(error)
        else:
            side.summary, side.coverage, side.peak_rss = (
                answer.summary,
                answer.coverage,
                answer.peaks.resident,
            )
        side.seconds = time.perf_counter() - start
    return side


def differences(python: Side, crate: Side) -> list[str]:
    """Where the two sides differ: one raised and the other did not, the summary texts, or the coverage messages."""
    if (python.error is None) != (crate.error is None):
        return [
            f"python {'raised ' + repr(python.error) if python.error else 'reported'}, the crate {'refused: ' + repr(crate.error) if crate.error else 'reported'}"
        ]
    found = []
    if python.summary != crate.summary:
        assert python.summary is not None and crate.summary is not None
        one, other = python.summary.splitlines(), crate.summary.splitlines()
        line = next(
            (number for number, (a, b) in enumerate(zip(one, other), 1) if a != b),
            min(len(one), len(other)) + 1,
        )
        found.append(
            f"summary line {line}: {(one[line - 1] if line <= len(one) else '')[:200]!r} vs {(other[line - 1] if line <= len(other) else '')[:200]!r}"
        )
    if python.coverage != crate.coverage:
        found.append(f"coverage: {python.coverage!r} vs {crate.coverage!r}")
    return found


def compare(
    font: Path,
    gsub: emit_gsub.GsubPlan,
    cursive: Mapping[int, Mapping[str, emit_gpos.Registration]],
    *,
    kern: emit_gpos.KernPlan | None = None,
    variation_sequences: Mapping[int, Mapping[int, str]] | None = None,
    bold: Path | None = None,
    coverage: tuple[str, Iterable[str]] | None = None,
    plan: str | None = None,
) -> tuple[Side, Side, list[str]]:
    """Both read-backs over one font and plan, the crate's over `plan` when given and over `plan_text` of the objects otherwise, with their differences."""
    python = python_side(
        font, gsub, cursive, kern=kern, variation_sequences=variation_sequences, bold=bold, coverage=coverage
    )
    crate = crate_side(
        font,
        plan if plan is not None else plan_text(gsub, cursive, kern),
        variation_sequences=variation_sequences,
        bold=bold,
        coverage=coverage,
    )
    return python, crate, differences(python, crate)


def main(argv: list[str] | None = None) -> int:
    from engine.pipeline import compile_font, conform, glyph_chain_exec, run_build
    from engine.pipeline import table as table_module
    from engine.pipeline.defects import read_allow
    from engine.pipeline import emit_exec

    parser = argparse.ArgumentParser(
        description="Hold the crate's read-back over a build to the Python read-back."
    )
    parser.add_argument("--build", type=Path, default=run_build.OUT_DIR)
    args = parser.parse_args(argv)
    build: Path = args.build
    spec = run_build.load_default_spec()
    midword = compile_font.load_font_sources().midword_glyphs()
    configs = conform.SETTLEMENT_CONFIGS
    stamps = {table_module.read_windows_head(build, config, cells_only=True)[0] for config in configs}
    if len(stamps) != 1:
        raise SystemExit(f"the heads under {build} carry the stamps {sorted(stamps)}, not one")
    request = glyph_chain_exec.request_document(
        spec,
        build,
        configs,
        stamps.pop(),
        namer_dots=run_build.namer_dot_glyphs(),
        allow=read_allow(run_build.CONTACT_ALLOW_YAML),
        answered=["glyph_facts"],
    )
    request["emit"] = emit_exec.emit_field(midword, answered=["plan"])
    ran = emit_exec.run(spec, request)
    assert ran.emission is not None and ran.emission.refused is None
    plan = ran.emission.texts["plan"]
    decoded = emit_exec.decode_plan(plan)
    coverage = (ran.chain.texts["glyph_facts"], list(spec.runes))
    python, crate, found = compare(
        build / "Senior-Regular.otf",
        decoded.gsub,
        decoded.cursive,
        kern=decoded.kern,
        variation_sequences=ran.chain.variation_sequences,
        bold=build / run_build.BOLD_FONT,
        coverage=coverage,
        plan=plan,
    )
    print(f"plan {len(plan.encode())} bytes")
    for name, side in (("python", python), ("crate", crate)):
        report = json.loads(side.summary) if side.summary else {}
        peak = f", peak {format_gb(side.peak_rss)} GB" if side.peak_rss else ""
        print(
            f"{name}: {side.seconds:.2f}s{peak}, pass={report.get('pass')} divergences={report.get('divergence_count')} coverage={side.coverage!r}"
        )
    for line in found:
        print(f"DIFFERENT: {line}")
    if not found:
        print("readback_summary.json and the coverage check are byte for byte the same")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
