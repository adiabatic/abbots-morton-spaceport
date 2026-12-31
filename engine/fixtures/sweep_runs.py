"""gate:conform's sweep as the driver makes it (`ams sweep sweep-run`), over a font and a table that a test builds from a spec of its own. The gate makes the same run in its own process, over a checkout (`ams conform`, `engine/build-blood/conform_gate.blood`)."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from engine.pipeline import conform
from engine.pipeline.model import ResolvedSpec
from engine.tools import sweep_run_exec


def expected_units(spec: ResolvedSpec) -> int:
    """How many units gate:conform's sweep cuts, counted here from the spec's alphabet: each overlay, each cosmetic and each combined configuration whole, and each settlement configuration once per symbol its texts end in."""
    symbols = len(conform.spec_alphabet(spec))
    return sum(symbols if roster == "settlement" else 1 for roster in sweep_run_exec.rosters(spec).values())


def conform_sweep(
    spec: ResolvedSpec,
    out_dir: Path,
    max_length: int,
    jobs: int,
    inputs: str,
    kern_classes: Path | None,
    *,
    say: Callable[[str], None] | None = None,
) -> sweep_run_exec.Answer:
    """The sweep: the facts for the font under `out_dir` (`sweep_run_exec.facts_written`, over its tables stamped `inputs` and the kern assignment at `kern_classes`), then every unit at `max_length`, `jobs` at a time, the summary written beside the font, and the answer, held to every configuration the sweeps cover, every text it needs (`conform.combined_triggers` gives a combined configuration's trigger groups) and every unit (`sweep_run_exec.expected_texts`, `expected_units`, `Answer.held_to`)."""
    font_path = Path(out_dir) / sweep_run_exec.FONT_NAME
    triggers = conform.combined_triggers(spec)
    with sweep_run_exec.facts_written(spec, out_dir, inputs, kern_classes, "ams-conform-") as facts:
        request = sweep_run_exec.request_document(
            spec,
            facts,
            font_path,
            Path(out_dir) / "conform_summary.json",
            driver="conform",
            jobs=jobs,
            texts=sweep_run_exec.exhaustive_texts(max_length, triggers),
        )
        return sweep_run_exec.Answer.of(sweep_run_exec.run(request, say=say)).held_to(
            sweep_run_exec.expected_texts(spec, max_length, triggers), expected_units(spec)
        )
