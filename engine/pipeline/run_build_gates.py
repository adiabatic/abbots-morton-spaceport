"""The driver's gate half, the code the table build and the font compile never run: the gates that check the tables and the Senior-Regular.otf a build has written under engine/out/build, and the command line `uv run python -m engine.pipeline.run_build` hands to `main`.

It holds the Manual-pin gate (`run_manual_pin_gate`), the conformance sweep (`run_font_conformance`, whose units are `ams-sweep` processes that `engine/tools/sweep_runner.py` runs), the units that sweep, `make conform-deep` and the deep replay run in (`sweep_units`), the `--gates-only` rerun (`run_gates_only`), the check line and green settlement each invocation leaves when it finishes, stops at a gate, refuses or, as a bare run or a `--gates-only` pass, raises (`_record_cli_check`, `_settle_green`, `_exit_red` for a refusal or a stop before the build gate is evaluated, and `_recording_failure` for an exception raised past the run's own handlers; a child of the artifact cycle prints its check line for the cycle instead), and the Stage A record a build or a `--gates-only` pass deletes immediately before its first write under engine/out/build and writes back only once its gates pass (`_retract_stage_a`, `_settle_stage_a`). `main` parses the command line and runs `--gates-only` and `--conform-only` itself. A bare run goes to `run_build.full_run`, which builds the tables and the font and then calls these gates.

`fingerprint.GATE_SIDE_CODE_MODULES` names this module, so it is in `pipeline_code_paths` and the run_build skip key but not in the tables' stamp (`fingerprint.table_code_paths`): an edit here re-runs the gates over the tables and font on disk instead of forcing a full build, and engine/test_build_code_closure.py checks that the build never reaches it. It reaches the build's own helpers through the `run_build` module object at call time rather than importing their names, so a test that patches one on `run_build` patches what this module calls. The `out_dir` defaults and `load_default_spec` are bound when this module is imported, so a test patches those on this module or passes `out_dir`. `run_build.full_run` loads the spec through `run_build.load_default_spec`, so a test that drives the full run patches that binding instead.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterator, Mapping, NoReturn, Sequence

from engine.pipeline import (
    build_exec,
    conform,
    fingerprint,
    glyph_chain_exec,
    glyph_facts,
    kernel_exec,
    manual_pins,
    output_sink,
    run_build,
)
from engine.pipeline import table as table_module
from engine.pipeline.model import CellId, GlyphRecord, ResolvedSpec
from engine.pipeline.spec_load import load_default_spec
from engine.tools import console, sweep_binary, sweep_exec, sweep_runner
from engine.tools.cycle_timings import (
    CYCLE_RUN_ENV,
    REFUSED_STATUS,
    CheckResult,
    parse_inner_timings,
    record_check,
    record_pool,
)
from engine.tools.memory_budget import describe_fit
from engine.tools.peak_rss import peak_rss_self_bytes, process_peak_rss_bytes, rss_token


def run_font_conformance(
    out_dir: Path = run_build.OUT_DIR,
    max_length: int = 4,
    jobs: int = 1,
    summary_name: str = "conform_summary.json",
) -> dict:
    """Run the exhaustive font-versus-settlement sweep: the per-edit sweep at `max_length` 4 over every settlement configuration, the overlay configuration at `conform.OVERLAY_MAX_LENGTH` and each cosmetic configuration at `conform.COSMETIC_MAX_LENGTH` whatever `max_length` is, and a hand run past `conform.SWEEP_MAX_LENGTH` through `--conform-max-length`. `make conform-deep` does not call it: `engine/tools/deep_sweep.py` plans its own units, the same runner under them. The tables under `out_dir` are read only for the glyph inventory `run_build.mint_cell_glyphs` needs to name settled cells and read their anchors, and `kern-classes.json` beside the font for the kern assignment every shaped break is checked against (`load_build_kern_sides`). The sweep itself takes no table, because it checks HarfBuzz's behavior against the kernel's, and read-back has already checked that the font holds the rules the build planned. A stamp mismatch stops with an error instead of rebuilding: the enumeration costs a whole kernel fan-out, and an inventory built here could describe runes that have since changed. The split-buffer check runs as part of this sweep, on every text that contains a splitter.

    The sweep runs in units (`_sweep`): the ss10 overlay whole, each cosmetic configuration whole, and each settlement configuration once per symbol of the alphabet (`sweep_units`), `jobs` at a time, each one `ams-sweep sweep-font` process (`engine/sweep-rs/src/sweep.rs` holds the per-text checks). At `jobs` 1 the same runner runs them one at a time, and the summary is the same at any width.
    """
    inputs = run_build.tables_inputs()
    spec = load_default_spec()
    start = time.perf_counter()
    serialized = run_build.serialized_tables(out_dir, inputs)
    if serialized is None:
        raise SystemExit(
            f"the stamped window enumerations under {out_dir} are missing, unreadable, or were built from other sources than the ones on disk — run `uv run python -m engine.pipeline.run_build` (or a cycle pass) first; the sweep reads the tables a build left and builds none itself"
        )
    print(f"[t] load_tables {time.perf_counter() - start:.1f}s", flush=True)
    kern_sides = load_build_kern_sides(out_dir)
    cell_glyphs = run_build.mint_cell_glyphs(spec, serialized)
    del serialized
    report = _sweep(spec, out_dir, max_length, jobs, cell_glyphs, kern_sides)
    report.write(out_dir / summary_name)
    summary = {
        "sequences": report.sequences,
        "shaping_runs": report.shaping_runs,
        "divergences": report.divergence_count,
        "pass": report.passed,
        "notes": report.notes,
    }
    for divergence in (exemplar.divergence for exemplar in report.exemplars):
        summary.setdefault("divergence_exemplars", []).append(
            f"{divergence.config} {':'.join(f'{ord(ch):04X}' for ch in divergence.text)} position {divergence.position} [{divergence.kind}] expected {divergence.expected} got {divergence.got}"
        )
    return summary


def load_build_kern_sides(out_dir: Path) -> conform.KernSides:
    """Return the kern assignment the build compiled the font under `out_dir` from (`conform.load_kern_sides` over `kern-classes.json`), which the sweep checks every shaped break against, or stop with an error when the build left none that reads: the glyph chain writes it beside the font once read-back passes, so a font without one was not written by a build that finished."""
    path = out_dir / conform.KERN_CLASSES_JSON
    try:
        return conform.load_kern_sides(path)
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise SystemExit(
            f"{path} is missing or does not read ({error}) — the sweep checks every shaped break against the kern assignment the font was compiled from, which a finished build writes beside it; run `uv run python -m engine.pipeline.run_build` (or a cycle pass) first"
        ) from None


def run_manual_pin_gate(out_dir: Path = run_build.OUT_DIR, spec: ResolvedSpec | None = None) -> dict:
    if spec is None:
        spec = load_default_spec()
    report = manual_pins.run_gate(out_dir / "Senior-Regular.otf", spec)
    summary = manual_pins.summarize(report)
    output_sink.write_output(
        out_dir / "manual_pins_summary.json", json.dumps(summary, indent=2) + "\n", keep_if_equal=True
    )
    return summary


def manual_pin_gate_failure(summary: Mapping) -> str | None:
    """Return why the Manual-pin gate does not count as passed, or None. `pass` alone means no disagreements, which a gate that replayed nothing also satisfies, so this also requires at least one pin in scope and every pin in scope replayed against the font."""
    if not summary.get("pass"):
        return f"Manual-pin gate failed ({len(summary.get('disagreements') or [])} disagreements)"
    in_scope = summary.get("pins_in_scope") or 0
    replayed = summary.get("replayed") or 0
    if in_scope < 1:
        return "Manual-pin gate passed with no pins in scope, which proves nothing about the font"
    if replayed != in_scope:
        return f"Manual-pin gate replayed {replayed} of {in_scope} pins in scope"
    return None


@dataclass(frozen=True)
class SweepUnit:
    """One process's share of a conformance sweep (`run_font_conformance` and `make conform-deep`'s `deep_sweep.run_sweep`), or of the deep replay, which walks the settlement units (`deep_replay.walk_units`): a configuration, the symbol its texts end in or None for a configuration swept whole, the count of texts it shapes, which is the `sequences` its process returns, and its trigger letters: when there are any, the unit shapes only the texts that contain one (`conform.sweep_texts`), which only the deep sweep asks for."""

    config: str
    last: str | None
    texts: int
    triggers: frozenset[str] = frozenset()

    @property
    def overlay(self) -> bool:
        return self.config in conform.OVERLAY_CONFIGS

    @property
    def cosmetic(self) -> bool:
        return self.config in conform.COSMETIC_CONFIGS


def sweep_units(
    alphabet: Sequence[str], max_length: int, triggers: Mapping[str, frozenset[str]] | None = None
) -> tuple[SweepUnit, ...]:
    """Return the sweep's units in the order the pool takes them: each overlay configuration whole, to `conform.OVERLAY_MAX_LENGTH`, then each cosmetic configuration whole, to `conform.COSMETIC_MAX_LENGTH`, then the settlement units, one per settlement configuration and symbol of `alphabet`, each shaping the texts of length 1 to `max_length` that end in its symbol. A settlement configuration that `triggers` maps to letters shapes only the texts that contain one of them: all of a unit's texts when its symbol is one, and otherwise each length's texts less the ones whose other characters avoid them all.

    The settlement units go largest first, and units of one size keep `conform.SETTLEMENT_CONFIGS` order and then `alphabet`'s order. The pool hands each unit to the first slot that frees, so a large unit queued last would run on after every other slot had gone idle; queued last, the small units fill the slots as they free instead. Without `triggers` every settlement unit is one size, so the order is configuration, then symbol. The overlay and cosmetic configurations stay first, small as they are, so the deep sweep's progress report has a rate for each kind of unit as soon as the sweep starts (`deep_sweep.SweepProgress`).
    """
    size = len(alphabet)
    overlay = sum(size**length for length in range(1, conform.OVERLAY_MAX_LENGTH + 1))
    cosmetic = sum(size**length for length in range(1, conform.COSMETIC_MAX_LENGTH + 1))
    unit = sum(size ** (length - 1) for length in range(1, max_length + 1))

    def settlement_unit(config: str, symbol: str) -> SweepUnit:
        letters = (triggers or {}).get(config, frozenset())
        if not letters or symbol in letters:
            return SweepUnit(config, symbol, unit, letters)
        rest = size - len(letters.intersection(alphabet))
        texts = sum(size ** (length - 1) - rest ** (length - 1) for length in range(1, max_length + 1))
        return SweepUnit(config, symbol, texts, letters)

    return (
        tuple(SweepUnit(config, None, overlay) for config in conform.OVERLAY_CONFIGS)
        + tuple(SweepUnit(config, None, cosmetic) for config in conform.COSMETIC_CONFIGS)
        + tuple(
            sorted(
                (
                    settlement_unit(config, symbol)
                    for config in conform.SETTLEMENT_CONFIGS
                    for symbol in alphabet
                ),
                key=lambda settlement: -settlement.texts,
            )
        )
    )


def config_texts(
    spec: ResolvedSpec, max_length: int, triggers: Mapping[str, frozenset[str]] | None = None
) -> dict[str, int]:
    """Return how many texts each acceptance configuration's units shape between them: every text of one letter up to its maximum length over the spec's alphabet, which is `max_length` for a settlement configuration, `conform.OVERLAY_MAX_LENGTH` for an overlay and `conform.COSMETIC_MAX_LENGTH` for a cosmetic configuration, and for a settlement configuration that `triggers` maps to letters, only the texts that contain one of them. `run_font_conformance` and `deep_sweep.run_sweep` check each configuration's merged `sequences` against it before they write anything, and `deep_replay.main` each settlement configuration's merged texts and skipped texts."""
    alphabet = conform.spec_alphabet(spec)
    size = len(alphabet)
    counts: dict[str, int] = {}
    for config in conform.ACCEPTANCE_CONFIGS:
        longest = (
            conform.OVERLAY_MAX_LENGTH
            if config in conform.OVERLAY_CONFIGS
            else conform.COSMETIC_MAX_LENGTH if config in conform.COSMETIC_CONFIGS else max_length
        )
        letters = (triggers or {}).get(config, frozenset())
        rest = size - len(letters.intersection(alphabet))
        counts[config] = sum(
            size**length - (rest**length if letters else 0) for length in range(1, longest + 1)
        )
    return counts


def _sweep(
    spec: ResolvedSpec,
    out_dir: Path,
    max_length: int,
    jobs: int,
    glyphs: Mapping[CellId, GlyphRecord],
    kern_sides: conform.KernSides,
) -> conform.ConformReport:
    """Sweep every unit of `sweep_units` at `max_length`, `jobs` at a time and no more than there are units, through `sweep_runner.run_units`, and return the merged report; `run_font_conformance` writes it.

    Every unit is one `ams-sweep sweep-font` process on a thread of this process (`sweep_runner.exhaustive_unit`), the per-edit sweep's as the deep sweep's (`engine/tools/deep_sweep.py`), so the sweep starts no Python worker process. Before any unit starts, this builds the binary (`sweep_binary.ensure_built`) and writes the spec dump and the facts file every unit reads (`kernel_exec._spec_dump`, `sweep_exec.sweep_facts`), the facts in a scratch directory it removes when the units are done. A settlement unit's walk settles in its own process with `max_length` as its horizon and shares no memo file with the build: it keeps every window it settles but the ones that spell out a whole text (`engine/kernel-rs/src/walk.rs`) until its last text, which at the per-edit maximum length holds tens of megabytes. When a unit raises, the units still queued never start and every running process is killed before the error propagates.

    Once every unit has returned, each configuration's units merge into its result (`conform.merge_unit_results`, in unit-slot order), whose sequences must be every text of its lengths (`config_texts`), or this raises before anything is written, and the configurations merge in `conform.ACCEPTANCE_CONFIGS` order, so the report is the same at any width and in any finishing order. At `conform.SWEEP_MAX_LENGTH` this writes the `conform-sweep` pool record (`cycle_timings.record_pool`): one observation per configuration, its units' highest peak footprint as each process's reap reads it (`sweep_runner.unit_peak`), beside this process's resident peak as the controller's.
    """
    font_path = out_dir / "Senior-Regular.otf"
    units = sweep_units(conform.spec_alphabet(spec), max_length)
    width = max(1, min(jobs, len(units)))
    expected = config_texts(spec, max_length)
    sweep_binary.ensure_built()
    kernel_exec._spec_dump(spec)
    with tempfile.TemporaryDirectory(prefix="ams-conform-") as scratch:
        facts = sweep_exec.sweep_facts(Path(scratch) / "facts.json", font_path, spec, glyphs, kern_sides)
        collected, peaks = sweep_runner.run_units(
            len(units),
            width,
            lambda slot: sweep_runner.OnThread(
                sweep_runner.exhaustive_unit, (spec, facts, font_path, units[slot], max_length, None)
            ),
        )
    results = []
    for config in conform.ACCEPTANCE_CONFIGS:
        result = conform.merge_unit_results(
            config, [collected[slot] for slot, unit in enumerate(units) if unit.config == config]
        )
        if result.sequences != expected[config]:
            raise RuntimeError(
                f"conformance sweep[{config}]: its units shaped {result.sequences} texts, not the {expected[config]} of every length it sweeps"
            )
        results.append(result)
    if max_length == conform.SWEEP_MAX_LENGTH:
        record_pool(
            "conform-sweep",
            width=width,
            worker_peaks=peaks,
            controller_peak_bytes=peak_rss_self_bytes(),
            worker_reading="footprint",
        )
    return conform.merge_conformance_results(font_path, results)


def _record_cli_check(result: CheckResult, started: float) -> None:
    """Record this invocation's check result in the timings journal, unless the artifact cycle is recording it. The result is recorded before the final `SystemExit`, so the exit cannot change it. `CYCLE_RUN_ENV` in the environment means the artifact cycle started this run and records its result under its own run id, so this function prints the result on one `console.CHECK` line instead, which the cycle files when the summaries the child left do not say why it stopped (`artifact_cycle._reported_red`), keeping one journal line per invocation. When this invocation built tables, the line carries the build's phase lines (`run_build._build_phase_lines`) as `inner`, parsed as the cycle parses a build step's output, so a build run by hand can be paired with another as a cycle's can."""
    if CYCLE_RUN_ENV in os.environ:
        reported = {
            "check": result.check,
            "outcome": result.outcome,
            "status": result.status,
            "failures": list(result.failures),
        }
        console.say(console.CHECK + json.dumps(reported))
        return
    record_check(
        result,
        argv=sys.argv,
        elapsed_s=time.perf_counter() - started,
        peak_rss_bytes=process_peak_rss_bytes(),
        inner=parse_inner_timings("\n".join(run_build._build_phase_lines)) or None,
    )


def _failed_check(check: str, message: str, status: str = "FAILED") -> CheckResult:
    """Return the check result for a run that failed before its gate was evaluated: a defect gate that stopped the build, a pin gate failure, a read-back or emit error, or, with `REFUSED_STATUS`, a refusal before any gate ran. The error message is all that is known, so it is the only failure text, and there are no failed ids because nothing enumerated cases."""
    return CheckResult(check=check, outcome="red", status=status, failures=[message], failed_ids=[])


def _record_red(message: str, started: float, *, status: str, key: str | None = None) -> None:
    """Settle run_build's green red over `key`, the key the run took before its gates, or over the key of the sources on disk when it stopped before taking one, then record the red check line (`_failed_check` with `message` and `status`), timed from `started`. A red clears only a green over the same content (`_settle_green`). So a hand run settles its red as the cycle settles a red run_build child (`artifact_cycle._do_run_build`), and no later `--gates-only` pass can stand on a green over the content this run refused or failed on. Under `CYCLE_RUN_ENV` the cycle settles the green, so the key is not computed, and the check line goes to the cycle (`_record_cli_check`)."""
    from engine.tools.artifact_cycle import run_build_skip_fingerprint
    from engine.tools.cycle_paths import BUILD_GREEN

    def run_build_key() -> str:
        return run_build_skip_fingerprint(run_build.REPO_ROOT)

    if CYCLE_RUN_ENV not in os.environ:
        _settle_green(BUILD_GREEN, run_build_key() if key is None else key, False, run_build_key, "run_build")
    _record_cli_check(_failed_check("build", message, status), started)


def _exit_red(
    message: str, started: float, *, status: str = REFUSED_STATUS, key: str | None = None
) -> NoReturn:
    """Stop a run_build invocation that refused, or stopped before its build gate was evaluated, with `message`, once `_record_red` has settled the red and recorded its check line under `status`."""
    _record_red(message, started, status=status, key=key)
    raise SystemExit(message)


@contextmanager
def _recording_failure(started: float) -> Iterator[None]:
    """Record an exception a bare run or a `--gates-only` pass raises past its own handlers as a FAILED red naming the exception's type and message (`_record_red`), then let it propagate with its traceback, which names where it was raised. `main` runs both under it, so such a run that fails leaves a check line unless it is interrupted or killed, whatever it failed on: a contact allow-list or a rune that does not load, say. A SystemExit passes through untouched, because the run records its line before each exit it takes."""
    try:
        yield
    except Exception as error:
        _record_red(f"{type(error).__name__}: {error}", started, status="FAILED")
        raise


@dataclass(frozen=True)
class GatesOnlyBase:
    """The build a `--gates-only` pass re-runs the gates over: each settlement configuration's decision table paired with its join table, and the build's own pipeline_summary.json, whose defect fields the pass rewrites."""

    tables: dict[str, tuple]
    pipeline_summary: dict


def gates_only_base(out_dir: Path, inputs: str) -> GatesOnlyBase | str:
    """Return the build under `out_dir` that a `--gates-only` pass reads, or the reason the pass refuses it. The pass reads five things: the table heads stamped with `inputs` (`run_build.serialized_tables`, through each configuration's head file), Senior-Regular.otf, the glyph-facts sidecar beside it, which the pin gate reads (`glyph_facts.FILE_NAME`), a pipeline_summary.json that parses to an object, and every configuration's join table. `run_gates_only` exits with the returned reason, and the artifact cycle plans a gates-only rerun only when this returns a build (`artifact_cycle.gates_only_base_present`), so the cycle never plans a rerun the pass would refuse over the build on disk, which it would otherwise plan again on every pass until `--fresh`. It leaves out manual_pins_summary.json and the Stage A record, because the pass writes them. Nor does it read the table-only branch's results (the string replay, the rule witnesses and the shipped-order walks), which the pass does not rerun: the pass records a green only over a prior green, which shows that branch passed over a build of the same build-side inputs its key names, and the stamp shows the tables on disk were stamped from those inputs. The build is deterministic, so those can be the tables that branch passed even when the full build that wrote them went red in that branch, and the two checks are necessary conditions for that, not sufficient ones (`run_gates_only` names the gaps). What they show rests on the prior green, never on the red build: a failed run never vouches for the artifacts it left. The cycle deletes pipeline_summary.json before it spawns a full build, and the build writes that file only after the compile and the read-back, so a build the cycle spawned that stopped earlier has no summary and is refused here."""
    serialized = run_build.serialized_tables(out_dir, inputs)
    if serialized is None:
        return f"the stamped window enumerations under {out_dir} are missing, unreadable, or were built from other sources than the ones on disk — run `uv run python -m engine.pipeline.run_build` (or a cycle pass) first; --gates-only re-runs the gates over a build, it does not make one"
    font_path = out_dir / "Senior-Regular.otf"
    if not font_path.is_file():
        return f"no compiled font at {font_path} — run `uv run python -m engine.pipeline.run_build` first"
    if not (out_dir / glyph_facts.FILE_NAME).is_file():
        return f"no glyph-facts sidecar beside {font_path}, which the pin gate reads — run `uv run python -m engine.pipeline.run_build` first"
    summary_path = out_dir / "pipeline_summary.json"
    try:
        pipeline_summary = json.loads(summary_path.read_text())
    except OSError, ValueError:
        pipeline_summary = None
    if not isinstance(pipeline_summary, dict):
        return f"no readable {summary_path} — the defect fields are rewritten into the build's own summary, and a build that left none is not a build this pass can stand on; run `uv run python -m engine.pipeline.run_build` first"
    tables: dict[str, tuple] = {}
    for config, decision in serialized.items():
        joins_path = out_dir / f"joins-{config}.tsv"
        try:
            tables[config] = (decision, table_module.read_join_tsv(joins_path))
        except (OSError, ValueError) as error:
            return f"{joins_path} is missing or unreadable ({error}) — the defect gate reads the join tables beside the enumeration, so this pass cannot rerun the gates over this build; run `uv run python -m engine.pipeline.run_build` first"
    return GatesOnlyBase(tables=tables, pipeline_summary=pipeline_summary)


def kern_inventory_check_failure(out_dir: Path, inputs: str, spec: ResolvedSpec) -> str | None:
    """Return why the kern inventory a build wrote under `out_dir` fails the position check, or None when it passes: every text shaped with HarfBuzz over the Senior-Regular.otf beside it with `kern` off, each glyph's name and pen position held to the inventory's (`check_inventory_exec.check_positions`, the first three texts that differ named by `disagreement`). A build writes the inventory over the tables stamped `inputs` (`kern_inventory.write_inventory`), so the inventory is due: one that is missing, does not read as an inventory, or is stamped for other tables fails too, naming the build that writes it. Its Manual pages' digest is not held, since a page edit leaves the inventory's texts settled over these tables and the font. A full build and a `--gates-only` pass run it after the Manual-pin gate and report a failure on the same `build` check line."""
    from engine.pipeline import kern, kern_inventory
    from engine.tools import check_inventory_exec

    path = out_dir / kern_inventory.KERN_INVENTORY_JSON
    font = out_dir / "Senior-Regular.otf"
    try:
        document = json.loads(path.read_bytes())
    except OSError, ValueError:
        document = None
    if (
        not isinstance(document, dict)
        or document.get("format") != kern_inventory.INVENTORY_FORMAT
        or not isinstance(document.get("stamp"), dict)
        or not isinstance(document.get("texts"), list)
    ):
        return f"no kern inventory at {path} to check against the font, which the build writes over these tables; run `uv run python -m engine.pipeline.run_build`"
    if document["stamp"].get("tables") != inputs:
        return f"the kern inventory at {path} is stamped for other tables than the ones on disk, so it was not checked against the font; run `uv run python -m engine.pipeline.run_build`"
    problems = check_inventory_exec.check_positions(
        font,
        path,
        check_inventory_exec.letter_copies(spec),
        kern.overlay_configs(spec),
        texts=len(document["texts"]),
    )
    return check_inventory_exec.disagreement(problems, font) if problems else None


def run_gates_only(out_dir: Path = run_build.OUT_DIR) -> None:
    """Re-run everything a full run does after the table build except the stages that produce artifacts: the defect gate, the Manual-pin replay and the kern inventory's position check (`kern_inventory_check_failure`), over the tables, the Senior-Regular.otf and the `kern-inventory.json` already on disk. It captures the Stage A values before it reads any input and deletes the Stage A record immediately before its first write (`_retract_stage_a`), the defect fields, so a refusal before then leaves the record and the build as it found them. It rewrites the defect fields of `pipeline_summary.json` and the Manual-pin summary, writes the record back only once its gates pass over a prior green it stands on (`_settle_stage_a`; a later paragraph says when), and compiles nothing. The rerun depends on the stamp the build left on its serialized enumerations. The stamp names the sources those tables came from, not the build that wrote the Senior-Regular.otf beside them. A stamp that matches the runes on disk is a necessary condition for the green this pass may record; that green also needs a prior green over the same build-side inputs (`artifact_cycle.gates_only_rerun`), because a failed run never vouches for the artifacts it left, and the build is deterministic, so the passing build need not be the one that stamped the tables. Even both together do not show that the tables or Senior-Regular.otf on disk are a passing build's (the next paragraph names the gaps). A mismatch stops with an error instead of sweeping a stale binary. That refusal and the others over the build on disk are `gates_only_base`, the same check the artifact cycle makes before it plans a gates-only rerun. Each refusal records a red check line and clears a green over the same content (`_exit_red`), as a red gate does. Because the stamp names only what the build reads, every gate-side edit passes it and is re-checked here: the contact allow-list the defect gate reads, and the code `fingerprint.GATE_SIDE_CODE_MODULES` names (the pin gate and its checker, and the kern inventory's position check), which is outside the stamp's code half. That saves a build for a contact allow-list bless and for an edit to the pin gate's code or the position check's. The defect gate runs in the build crate's glyph chain (`run_build.crate_glyph_chain`), whose binary is built (`build_exec.ensure_built`) once the refusals have passed, and whose refusal of its input or of a stage (`glyph_chain_exec.GlyphChainError`), before the pass writes anything, is recorded red with its class and message (`run_build.failure_text`) and stops the pass without a traceback.

    It may record run_build's green under two conditions: a prior green record exists, and every input that changed since it is gate-side (`artifact_cycle.gates_only_rerun`). The prior green shows that a completed build over every build-side input its key names passed, the stamp check shows that each enumeration's head carries the stamp of the current sources and semantics tokens, and this pass re-checks the gates the changed inputs feed. With all three it records a green over the new inputs, so the next cycle skips run_build. The two checks are necessary conditions for the tables and Senior-Regular.otf on disk to be the green build's, not sufficient ones: a build that stops without settling the green (an interrupt or a kill) can leave artifacts that pass both. The green's key (`artifact_cycle.run_build_skip_lines`) leaves out the semantics tokens the stamp includes, so a pass run under other semantics than the green build's accepts tables a hand build stamped under those semantics. The stamp check reads only each enumeration's head, and `run_build.build_tables` packs each enumeration into a staged name (`run_build._take_windows`) that it renames over the enumeration only after the crate's clean exit, so a pack a killed build cut short after its head is left only in the staged file, which the check never reads. Neither the stamp nor the Stage A record covers the font's bytes, nothing else this pass or the cycle checks ties them to a passing build, and a hand build stamps its tables before the glyph chain's compile writes the font, so a hand build interrupted between the two leaves whatever Senior-Regular.otf an earlier build wrote, which can be one a red build over other build-side inputs left. In each case a green this pass records vouches for artifacts no passing build wrote. Of the runs behind the pass, only the prior green vouches for the build it stands on: a failed run never vouches for the artifacts it left, even one that went red only at a gate over current tables (`artifact_cycle.gates_only_rerun` says why). Otherwise the pass still runs, still records its check line, and prints which input kept it from recording a green. A check line reports only how one invocation came out, while a green record lets a later pass skip work.

    It writes the Stage A record back (through `_settle_stage_a`, which declines when a Stage A input has moved since the pass began) only when its gates pass, the prior green has per-file lines, and no build-side input has moved since that green, whether or not this pass records a green. Otherwise a pass that reached its first write leaves no record, which would vouch for tables and a font that no green build over these build-side inputs passed (`artifact_cycle.stage_a_current` says what the cycle trusts the record for).
    """
    from engine.tools.artifact_cycle import (
        _defect_gate_failure,
        evaluate_run_build_gate,
        gate_side_label,
        gates_only_rerun,
        moved_input_labels,
        read_green_record,
        run_build_skip_files,
        run_build_skip_fingerprint,
    )
    from engine.tools.cycle_paths import BUILD_GREEN

    def run_build_key() -> str:
        return run_build_skip_fingerprint(run_build.REPO_ROOT)

    started = time.perf_counter()
    stage = fingerprint.stage_a(run_build.REPO_ROOT)
    inputs = run_build.tables_inputs()
    summary_path = out_dir / "pipeline_summary.json"
    base = gates_only_base(out_dir, inputs)
    if isinstance(base, str):
        _exit_red(base, started)
    pipeline_summary = base.pipeline_summary

    spec = load_default_spec()
    before = run_build_key()
    record = read_green_record(BUILD_GREEN)
    current = run_build_skip_files(run_build.REPO_ROOT)
    build_exec.ensure_built()

    console.phase("defect_gates")
    start = time.perf_counter()
    try:
        decided = run_build.crate_glyph_chain(spec, out_dir, list(base.tables), inputs).chain.summary
    except glyph_chain_exec.GlyphChainError as error:
        _exit_red(run_build.failure_text(error), started, status="FAILED", key=before)
    print(f"[t] defect_gates {time.perf_counter() - start:.1f}s", flush=True)
    pipeline_summary.update({key: decided[key] for key in glyph_chain_exec.DEFECT_SUMMARY_KEYS})
    _retract_stage_a(out_dir)
    output_sink.write_output(summary_path, json.dumps(pipeline_summary, indent=2) + "\n", keep_if_equal=True)
    defect_failure = _defect_gate_failure(pipeline_summary)
    if defect_failure is not None:
        _settle_green(BUILD_GREEN, before, False, run_build_key, "run_build")
        _record_cli_check(_failed_check("build", defect_failure), started)
        raise SystemExit(f"{defect_failure}; see pipeline_summary.json")

    console.phase("run_manual_pin_gate")
    start = time.perf_counter()
    pin_gate = run_manual_pin_gate(out_dir=out_dir, spec=spec)
    print(f"[t] run_manual_pin_gate {time.perf_counter() - start:.1f}s", flush=True)
    print(json.dumps(pin_gate, indent=2))
    pin_failure = manual_pin_gate_failure(pin_gate)
    if pin_failure is not None:
        _settle_green(BUILD_GREEN, before, False, run_build_key, "run_build")
        _record_cli_check(_failed_check("build", pin_failure), started)
        raise SystemExit(f"{pin_failure}; see manual_pins_summary.json")

    console.phase("kern_inventory_check")
    start = time.perf_counter()
    inventory_failure = kern_inventory_check_failure(out_dir, inputs, spec)
    print(f"[t] kern_inventory_check {time.perf_counter() - start:.1f}s", flush=True)
    if inventory_failure is not None:
        _settle_green(BUILD_GREEN, before, False, run_build_key, "run_build")
        _record_cli_check(_failed_check("build", inventory_failure), started)
        raise SystemExit(inventory_failure)

    gate = evaluate_run_build_gate(pipeline_summary, pin_gate)
    _record_cli_check(gate, started)
    if not gate.ok:
        _settle_green(BUILD_GREEN, before, False, run_build_key, "run_build")
        raise SystemExit(
            "; ".join(gate.failures) + "; see pipeline_summary.json and manual_pins_summary.json"
        )
    labels = moved_input_labels(record, current) or []
    offenders = [label for label in labels if not gate_side_label(label)]
    if record is not None and isinstance(record.get("files"), dict) and not offenders:
        _settle_stage_a(out_dir, stage)
    if gates_only_rerun(record, current) is not None:
        _settle_green(
            BUILD_GREEN,
            before,
            True,
            run_build_key,
            "run_build",
            files_of=lambda: run_build_skip_files(run_build.REPO_ROOT),
        )
        return
    if offenders:
        why = f"these build-side inputs moved since the last green build, and a failed run never vouches for the artifacts it left, so only a full build can record a green over them: {', '.join(offenders)}"
    elif record is None:
        why = "there is no prior green build for this pass to stand on"
    elif not isinstance(record.get("files"), dict):
        why = "the last green build predates the per-file record this decision is taken over"
    else:
        why = "nothing has moved since the last green build, so that green already stands"
    console.warn(f"run_build: green, but this pass recorded no green — {why}")


def _retract_stage_a(out_dir: Path) -> None:
    """Delete the Stage A record under `out_dir`. Each run_build path captures the record's values (`fingerprint.stage_a`) before it reads an input, and calls this immediately before its first write under `out_dir`: the table build (`run_build.run`) on a build and the defect fields of pipeline_summary.json on a `--gates-only` pass. A build then writes the tables, Senior-Regular.otf and the summaries; a `--gates-only` pass writes the gate summaries. The artifact cycle trusts a matching record beside the summaries and Senior-Regular.otf (`artifact_cycle.stage_a_current`). So a run that writes under `out_dir` and then stops, fails a gate or raises before `_settle_stage_a` leaves no record to vouch for what it left: a corpus built over it carries null Stage A values, which `make verdict-ready` refuses, and the next cycle skips neither run_build nor the corpus build. A run that a check refuses, or that fails, before its first write (`gates_only_base`, a rune that does not load) has changed nothing the record vouches for, so it leaves the record as well: deleting it would keep the next cycle from skipping run_build and the corpus build once the edit is fixed or reverted, though no artifact changed. A `--kern-only` pass never deletes it: it runs only over a record that matches the sources, and replaces nothing the record vouches for but the font's `kern` lookup, which the corpus does not read (`run_build.kern_only_run`)."""
    (Path(out_dir) / fingerprint.STAGE_A_FILENAME).unlink(missing_ok=True)


def _settle_stage_a(out_dir: Path, values: Mapping[str, str]) -> None:
    """Write the Stage A record under `out_dir` (`fingerprint.write_stage_a`) once a run's gates have passed: the values the run captured (`fingerprint.stage_a`) before it read its inputs, and only while the sources on disk still give them. A Stage A input edited while the run ran may have reached the artifacts after its values were captured, so a record of the captured values could match the sources again once the edit is reverted, beside artifacts built from the edit. The run warns and leaves no record instead, as `_settle_green` declines a green whose key moved. The check catches a Stage A edit still on disk at the settle, but not one made and reverted while the run was going: the run may have read the edit, and the record names the sources without it. `_settle_green`'s recompute has the same limit. The cycle never writes this record, so unlike a green it is written under `CYCLE_RUN_ENV` too."""
    if fingerprint.stage_a(run_build.REPO_ROOT) != dict(values):
        console.warn(
            "run_build: green, but its Stage A inputs changed while it ran — Stage A record not written"
        )
        return
    fingerprint.write_stage_a(out_dir, values)


def _settle_green(
    green_path: Path,
    key: str,
    ok: bool,
    recompute: Callable[[], str],
    label: str,
    files_of: Callable[[], dict[str, str]] | None = None,
) -> None:
    """Finalize a standalone green through `green_record.settle_green` and report publication or input drift. `CYCLE_RUN_ENV` gives the cycle ownership of both publication and invalidation, so a child leaves its records untouched. `files_of` supplies the per-file digest lines behind the key, so a later skip miss can name the input that changed."""
    if CYCLE_RUN_ENV in os.environ:
        return
    from engine.tools.green_record import settle_green

    if not settle_green(green_path, key, ok, recompute, files_of=files_of):
        if ok:
            console.warn(f"{label}: green, but its inputs changed while it ran — green not recorded")
        return
    where = (
        green_path.relative_to(run_build.REPO_ROOT)
        if green_path.is_relative_to(run_build.REPO_ROOT)
        else green_path
    )
    print(f"{label}: green — fingerprint recorded in {where}", flush=True)


def main(argv: list[str] | None = None) -> None:
    from engine.tools.artifact_cycle import conform_job_budget, conform_job_derivation

    conform_jobs = conform_job_budget(skip_gates=True, skip_corpus=True)
    parser = argparse.ArgumentParser(description="Run the integration pipeline and its Phase-2 gates.")
    parser.add_argument(
        "--jobs",
        type=int,
        default=None,
        help=f"worker budget for --conform-only: the conformance sweep runs this many of its units at once, one `ams-sweep` process each (the ss10 overlay and each cosmetic configuration whole, and each settlement configuration once per final symbol), and no more than there are units. The default is a budget the artifact cycle derives from the machine rather than a checked-in width, the conformance sweep's own `conform_job_budget()` with the build lane idle, since a hand sweep shares the machine with no corpus build and no make-test pool — on this machine {conform_job_derivation(skip_gates=True, skip_corpus=True)}. `--jobs 1` runs one unit at a time. The table build's own width is --kernel-threads.",
    )
    parser.add_argument(
        "--conform-only",
        action="store_true",
        help="run only the font-vs-settle conformance sweep against the existing Senior-Regular.otf and exit nonzero unless it passes",
    )
    parser.add_argument(
        "--gates-only",
        action="store_true",
        help="re-run the defect gate and the Manual-pin gate against the Senior-Regular.otf and tables already on disk, rewriting the defect fields of pipeline_summary.json and the Manual-pin summary, and writing the Stage A record, which it deletes just before its first write, only once those gates pass over a prior green build of the same build-side inputs; refuses when those tables were built from other sources than the ones on disk, and records run_build's green when everything that moved since the last green build is gate-side",
    )
    parser.add_argument(
        "--kern-only",
        action="store_true",
        help="recompile the font over the tables already on disk after an edit that moved only runes' kern blocks: the kern stage, the defect gates, the GSUB and GPOS emission, the compile and read-back, keeping the prior green build's Manual-pin summary; refuses as --gates-only does, and records run_build's green when everything that moved since the last green build is a kern block",
    )
    parser.add_argument(
        "--fresh-tables",
        action="store_true",
        help="run the kernel crate's table build even when the table-reuse record the last green build left under engine/out/build shows that nothing the crate reads, nor the table build's driver, has moved since; without it a bare run, by hand as under the artifact cycle, re-stamps those tables in place of running the crate whenever the record holds its key and every table file its raw digest, and the cycle passes this flag under its own --fresh",
    )
    parser.add_argument(
        "--conform-max-length",
        type=int,
        default=4,
        help="exhaustive sweep length for --conform-only (the per-edit sweep over the settlement configurations; the overlay configuration keeps its own maximum length); `make conform-deep` runs the same sweep deeper on demand",
    )
    parser.add_argument(
        "--kernel-threads",
        type=int,
        default=None,
        help=(
            "how many worker slots the kernel's table build runs at once beside default's memo, each holding a delta configuration or default's fold preparation, capped at the configuration count and the cores this process may actually run on; the ceiling is memory rather than CPU, so the default is derived from this machine rather than checked in — on this one "
            f"{kernel_exec.describe_kernel_threads(configs=len(conform.SETTLEMENT_CONFIGS))}, the booking being default's retained memo, every configuration's parked fold product, what each delta in flight adds beyond its own, and default's fold preparation in a slot of its own once every delta has one, and no less than what every configuration holds from the rendezvous on — which AMS_KERNEL_THREADS short-circuits and this flag beats in turn; the string replay after the build has its own width, --replay-threads"
        ),
    )
    parser.add_argument(
        "--scratch-beside-default",
        type=int,
        default=None,
        help=(
            "at most how many of the heaviest delta configurations the kernel's table build enumerates from scratch beside default instead of over default's memo once it has enumerated (the same tables, for more memory and CPU; the comment on kernel_exec.SCRATCH_PEAK_BYTES gives what it does to the wall time), taken in whole tiers of equal unlocking-rune count and capped at the delta count and one less than --kernel-threads; the default is derived from this machine at the build's width: as many as fit the memory with each booked at kernel_exec.SCRATCH_PEAK_BYTES — "
            f"{kernel_exec.deltas_from_scratch(len(conform.SETTLEMENT_CONFIGS), configs=len(conform.SETTLEMENT_CONFIGS))} on this one at the whole wave's width; the artifact cycle passes the count it derives beside gate:make-test's pool"
        ),
    )
    parser.add_argument(
        "--replay-threads",
        type=int,
        default=None,
        help=(
            "how many settlement configurations the string replay after the build walks at once, as threads of one crate process, capped at the configuration count and the cores this process may actually run on; a walk is estimated on its own rather than at the table build's width, so the default is derived from this machine — on this one "
            f"{describe_fit(kernel_exec.REPLAY_PEAK_BYTES, cap=len(conform.SETTLEMENT_CONFIGS))}, nothing co-resident since the build's process has exited — which AMS_REPLAY_THREADS short-circuits and this flag beats in turn"
        ),
    )
    args = parser.parse_args(argv)
    if args.scratch_beside_default is not None and args.scratch_beside_default < 0:
        parser.error("--scratch-beside-default must be zero or more")
    stated = args.jobs if args.jobs is not None else conform_jobs
    jobs = stated if stated > 1 else 1
    started = time.perf_counter()
    run_build._build_phase_lines.clear()

    if args.gates_only:
        with _recording_failure(started):
            run_gates_only(out_dir=run_build.OUT_DIR)
        return

    if args.kern_only:
        with _recording_failure(started):
            run_build.kern_only_run(started=started)
        return

    if args.conform_only:
        from engine.tools.artifact_cycle import (
            conform_skip_fingerprint,
            conform_skip_files,
            evaluate_conform_gate,
        )
        from engine.tools.cycle_paths import CONFORM_GREEN

        def conform_key() -> str:
            return conform_skip_fingerprint(run_build.REPO_ROOT, args.conform_max_length)

        before = conform_key()
        console.phase("run_font_conformance")
        start = time.perf_counter()
        try:
            conformance = run_font_conformance(max_length=args.conform_max_length, jobs=jobs)
        except SystemExit as refusal:
            _settle_green(CONFORM_GREEN, before, False, conform_key, "gate:conform")
            _record_cli_check(_failed_check("conform", str(refusal), REFUSED_STATUS), started)
            raise
        print(
            f"[t] run_font_conformance {time.perf_counter() - start:.1f}s {rss_token(process_peak_rss_bytes())}",
            flush=True,
        )
        print(json.dumps(conformance, indent=2))
        result = evaluate_conform_gate(conformance)
        _settle_green(
            CONFORM_GREEN,
            before,
            result.ok,
            conform_key,
            "gate:conform",
            files_of=lambda: conform_skip_files(run_build.REPO_ROOT, args.conform_max_length),
        )
        _record_cli_check(result, started)
        if not result.ok:
            raise SystemExit("font conformance failed; see conform_summary.json")
        return

    with _recording_failure(started):
        run_build.full_run(
            started=started,
            kernel_threads=args.kernel_threads,
            replay_threads=args.replay_threads,
            scratch_beside_default=args.scratch_beside_default,
            fresh_tables=args.fresh_tables,
        )


def _hard_exit(status: int) -> NoReturn:
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(status)


def _run_cli() -> None:
    try:
        main()
    except SystemExit as error:
        if error.code is None:
            status = 0
        elif isinstance(error.code, int):
            status = error.code
        else:
            sys.stdout.flush()
            print(error.code, file=sys.stderr)
            status = 1
        _hard_exit(status)
    _hard_exit(0)
