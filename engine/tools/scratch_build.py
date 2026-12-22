"""Build the pipeline from any runes directory into any out dir and run the defect gates, so candidate policy records can be build-tested without touching glyph_data/runes/ or the shared engine/out/build/ artifacts.

Usage:
    uv run python engine/tools/scratch_build.py <runes_dir> <out_dir> [--configs a,b]

`--configs` narrows the table build to that list, in the order given (`request_configs`). Its names are the settlement configurations `configs_from` accepts, checked before the spec is resolved and dumped. Without it, the build covers the settlement set. A run whose search reads only `default`'s rows can pass `--configs default` and pay for one configuration's enumeration. A narrowed build writes the same window enumerations and join tables as the whole set, but its settlement tables can differ, because the whole set's fold takes in the windows each configuration keeps live that another's rules would answer wrongly in the shipped order (`engine/kernel-rs/src/crossconfig.rs`), and a narrowed build has fewer configurations to take them from. A set that does not include `default` enumerates every member from scratch and saves much less.

The out dir may not resolve under engine/out/build (`scratch_out_dir`), whether or not the run is narrowed. A narrowed build there would rewrite the settlement and join files of the configurations it names and leave the others as the last whole build wrote them, because the crate deletes nothing. The directory's readers (the snapshot take and the review corpus's table diff read it as one build) cannot tell that mixed set from a whole one. A whole-set build there would rewrite every table and `Senior-Regular.otf` from the candidate's runes but leave the stamped window enumerations, because it passes no inputs stamp. The artifact cycle's run_build skip key hashes the repo's inputs and only checks that those files exist, so the next pass would build the review corpus over the candidate's font.

Prints a JSON line with the configurations built (`configs`) and the defect gate's errors (`defect_errors`). It runs the glyph chain in Python up to the compile (`run_build.mint_cell_glyphs`, `kern.run_stage`, `run_build._run_defect_gates`, and the emitters `emit_gsub` and `emit_gpos`), where `engine.pipeline.run_build.run()` runs it in the build crate, which engine/test_glyph_chain_exec.py and engine/test_python_emitters.py hold those stages to, since the crate reads the tables through the windows heads a scratch build does not write, and follows `run()` from there, with the spec as a parameter, compiling the font through a compile request (`compile_exec.build_font`) and reading it back in a process of its own (`readback_exec.verify`) where a build does both inside its after-tables run, over the plan the Python emitters made, written as the crate's emission writes one (`readback_exec.plan_text`). `build_font` is the build and read-back without the defect gates.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from engine.pipeline import (
    build_exec,
    compile_exec,
    conform,
    emit_gpos,
    emit_gsub,
    glyph_chain_exec,
    kern,
    readback,
    readback_exec,
)
from engine.pipeline import run_build
from engine.pipeline.model import ResolvedSpec
from engine.pipeline.spec_load import (
    DEFAULT_REGISTRY_PATH,
    DEFAULT_SCHEMA_DIR,
    load_spec,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
BUILD_OUT = REPO_ROOT / "engine" / "out" / "build"


def configs_from(requested: str) -> list[str]:
    """Return the configurations `--configs` names, in its order. An unknown name exits here, before the spec is resolved and dumped, with a message that lists the valid names. `engine/tools/memory_series.py` reads its `--configs` through this too."""
    offered = dict.fromkeys((*conform.SETTLEMENT_CONFIGS, "default"))
    tokens = [token.strip() for token in requested.split(",") if token.strip()]
    unknown = [token for token in tokens if token not in offered]
    if not tokens:
        raise SystemExit(
            f"--configs {requested!r} names no configuration; the tokens are {', '.join(offered)}"
        )
    if unknown:
        raise SystemExit(f"no such configuration: {', '.join(unknown)}; the tokens are {', '.join(offered)}")
    return tokens


def request_configs(requested: str) -> list[str]:
    """Return the configurations for the build. An empty request gives the settlement set, and a named request that list, in the order named."""
    if not requested:
        return list(conform.SETTLEMENT_CONFIGS)
    return list(configs_from(requested))


def scratch_out_dir(requested: str) -> Path:
    """Return the resolved out dir, and exit when it is under engine/out/build."""
    out_dir = Path(requested).resolve()
    if out_dir == BUILD_OUT or BUILD_OUT in out_dir.parents:
        raise SystemExit(
            f"refusing out_dir {out_dir}: a scratch build under {BUILD_OUT} rewrites the live settlement and join files and Senior-Regular.otf from the candidate's runes and leaves the stamped window enumerations standing, and the artifact cycle's run_build skip key cannot see that, so the next pass would build the review corpus over the candidate's font"
        )
    return out_dir


@dataclass(frozen=True)
class FontBuild:
    """One scratch build's tables, its settled cell glyphs, and its read-back report."""

    tables: dict[str, tuple]
    cell_glyphs: dict
    readback: dict
    kerned: kern.KernResolution | None = None


def build_font(spec: ResolvedSpec, out_dir: Path, build_configs: list[str]) -> FontBuild:
    """Build `spec`'s tables for `build_configs` into `out_dir`, resolve the kern records (`kern.run_stage`, which writes `kern.tsv` there), compile `Senior-Regular.otf` there in the build crate with its kern lookup and without the full font's non-Quikscript glyphs and features (`compile_exec.build_font` with no glyph files), which no Quikscript text reaches, read it back through the build crate against the Python emitters' plan (`readback_exec.plan_text`) and the build's intent for the font it compiled, which the crate computes from the same glyph records (`readback_exec.intent_sources` with no glyph files), and write `readback_summary.json` and `kern-classes.json`, as run_build's glyph chain does without its defect gates. Raises `readback.ReadbackError` after writing the report when read-back finds a divergence, `readback_exec.ReadbackRunError` when the binary refuses the font and `build_exec.RunError` when it gives no answer, each after writing `readback_exec.failure_summary` in the report's place, `compile_exec.FontCompileError` when the compile refuses, and what the kern stage raises."""
    out_dir.mkdir(parents=True, exist_ok=True)
    tables, _digests = run_build.build_tables(spec, out_dir, configs=build_configs)

    cell_glyphs = run_build.mint_cell_glyphs(spec, tables)
    bare, copies, ss10_copies = run_build.mint_raw_glyphs(spec)
    dots = glyph_chain_exec.namer_dot_glyphs()
    kerned = kern.run_stage(spec, tables, cell_glyphs, out_dir, ss10_copies)
    kern_plan = emit_gpos.kern_plan(kerned, cell_glyphs)

    gsub_plan = emit_gsub.emit_gsub(spec, tables, glyphs={**cell_glyphs, **bare}, ss10_copies=ss10_copies)
    gpos_fea = emit_gpos.emit_gpos({**cell_glyphs, **bare, **copies}, spec=spec, kern=kern_plan)
    fea = gsub_plan.fea_text + "\n" + gpos_fea
    all_glyphs = {**cell_glyphs, **bare, **copies, **dots}
    font_path = compile_exec.build_font(
        all_glyphs, fea, out_dir / "Senior-Regular.otf", fea_path=out_dir / run_build.FEA_FILE
    )
    intent_sources = readback_exec.intent_sources(
        all_glyphs.values(), {name: rune.codepoint for name, rune in spec.runes.items()}, whole=False
    )

    plan = readback_exec.plan_text(
        gsub_plan, emit_gpos.cursive_registrations({**cell_glyphs, **bare, **copies}, spec=spec), kern_plan
    )
    try:
        answer = readback_exec.verify(font_path, plan.encode(), intent_sources=intent_sources)
    except build_exec.RunError as error:
        (out_dir / "readback_summary.json").write_text(readback_exec.failure_summary(font_path, error))
        raise
    readback_report = answer.report
    (out_dir / "readback_summary.json").write_text(answer.summary)
    if not readback_report["pass"]:
        raise readback.ReadbackError(
            readback.divergence_message(
                readback_report, "the scratch font", out_dir / "readback_summary.json"
            )
        )
    kern.write_classes(kerned, cell_glyphs, out_dir)
    return FontBuild(tables=tables, cell_glyphs=cell_glyphs, readback=readback_report, kerned=kerned)


def build_and_check(runes_dir: Path, out_dir: Path, build_configs: list[str]) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    spec = load_spec(runes_dir, DEFAULT_REGISTRY_PATH, DEFAULT_SCHEMA_DIR)
    built = build_font(spec, out_dir, build_configs)
    defect_report = run_build._run_defect_gates(spec, built.tables, built.cell_glyphs, built.kerned)
    return {
        "configs": build_configs,
        "defect_errors": [f"{d.code} {d.signature}: {d.message}" for d in defect_report.errors],
    }


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    ap.add_argument("runes_dir")
    ap.add_argument("out_dir")
    ap.add_argument(
        "--configs",
        default="",
        help=f"comma-separated settlement configurations to build, from {', '.join(conform.SETTLEMENT_CONFIGS)}; the default builds the settlement set; a set that does not name default enumerates from scratch and saves far less than `default` alone",
    )
    args = ap.parse_args(argv)
    build_configs = request_configs(args.configs)
    out_dir = scratch_out_dir(args.out_dir)
    runes_dir = Path(args.runes_dir).resolve()
    print(json.dumps(build_and_check(runes_dir, out_dir, build_configs)))


if __name__ == "__main__":
    main()
