"""The driver's gate half, the code the table build and the font compile never run: the gates that check the tables and the Senior-Regular.otf a build has written under engine/out/build, and the command line `uv run python -m engine.pipeline.run_build` hands to `main`.

It holds the Manual-pin gate (`run_manual_pin_gate`), the conformance sweep (`run_font_conformance`, whose facts the build binary writes and whose units the sweep binary's driver runs, through `engine/tools/sweep_run_exec.py`), the `--gates-only` rerun (`run_gates_only`), the check line and green settlement each invocation leaves when it finishes, stops at a gate, refuses or raises (`_record_cli_check`, `_settle_green`, `_settle_build_red` for run_build's red, `_exit_red` for a refusal or a stop before the build gate is evaluated, and `_recording_failure` for an exception raised past a run's own handlers; a child of the artifact cycle prints its check line for the cycle instead), and the Stage A record a build or a `--gates-only` pass deletes immediately before its first write under engine/out/build and writes back only once its gates pass (`_retract_stage_a`, `_settle_stage_a`). `main` parses the command line and runs `--gates-only` and `--conform-only` here (`run_gates_only`, `run_conform_only`). A bare run goes to `run_build.full_run`, which builds the tables and the font and then calls these gates.

`fingerprint.GATE_SIDE_CODE_MODULES` names this module, so it is in `pipeline_code_paths` and the run_build skip key but not in the tables' stamp (`fingerprint.table_code_paths`): an edit here re-runs the gates over the tables and font on disk instead of forcing a full build, and engine/test_build_code_closure.py checks that the build never reaches it. It reaches the build's own helpers through the `run_build` module object at call time rather than importing their names, so a test that patches one on `run_build` patches what this module calls. The `out_dir` defaults and `load_default_spec` are bound when this module is imported, so a test patches those on this module or passes `out_dir`. `run_build.full_run` loads the spec through `run_build.load_default_spec`, so a test that drives the full run patches that binding instead.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterator, Mapping, NoReturn, Sequence

from engine.pipeline import (
    build_exec,
    build_lock,
    conform,
    every_set,
    fingerprint,
    glyph_chain_exec,
    glyph_facts,
    kern,
    kernel_exec,
    manual_pins,
    output_sink,
    run_build,
)
from engine.pipeline import table as table_module
from engine.pipeline.model import ResolvedSpec
from engine.pipeline.spec_load import load_default_spec
from engine.tools import console, sweep_binary, sweep_facts_exec, sweep_run_exec
from engine.tools.cycle_timings import (
    CYCLE_RUN_ENV,
    OVERTAKEN_STATUS,
    REFUSED_STATUS,
    CheckResult,
    parse_inner_timings,
    record_check,
    record_pool,
)
from engine.tools.memory_budget import describe_fit
from engine.tools.peak_rss import process_peak_rss_bytes, rss_token


def run_font_conformance(
    out_dir: Path = run_build.OUT_DIR,
    max_length: int = 4,
    jobs: int = 1,
    summary_name: str = "conform_summary.json",
) -> dict:
    """Run the exhaustive font-versus-settlement sweep and return its summary: the per-edit sweep at `max_length` 4 over every settlement configuration, the overlay configuration at `conform.OVERLAY_MAX_LENGTH` and each cosmetic configuration at `conform.COSMETIC_MAX_LENGTH` whatever `max_length` is, while `conform.COMBINED_CONFIGS_SWEPT` is on each combination of stylistic sets over the texts that hold a letter of each of its sets, and a hand run past `conform.SWEEP_MAX_LENGTH` through `--conform-max-length`. `make conform-deep` does not call it: `engine/tools/deep_sweep.py` asks the same driver for its own runs. Only the summary's `pass` says whether the font passed (`evaluate_conform_gate` reads it): the driver finishes a run whose units diverged as it finishes a clean one.

    This process reads the tables' heads under `out_dir` only for their stamp. The build binary reads the tables for the glyph inventory the facts name settled cells and read their anchors with, and `kern-classes.json` beside the font (`build_kern_classes`) for the kern assignment every shaped break is checked against (`ams-build sweep-facts`, through `sweep_run_exec.conform_sweep`). The sweep itself takes no table, because it checks HarfBuzz's behavior against the kernel's, and read-back has already checked that the font holds the rules the build planned. A stamp mismatch stops with an error instead of rebuilding: the enumeration costs a whole kernel fan-out, and an inventory built here could describe runes that have since changed. The split-buffer check runs as part of this sweep, on every text that contains a splitter.

    The sweep runs in units (`_sweep`): the ss10 overlay whole, each cosmetic configuration whole, and each settlement configuration once per symbol of the alphabet, `jobs` at a time, each one `ams-sweep sweep-font` process (`engine/sweep-blood/sweep.blood` holds the per-text checks), which `ams-sweep sweep-run` cuts, runs and merges (`engine/sweep-blood/sweep_run.blood`). The summary is the same at any width. A refusal of the facts raises `sweep_facts_exec.SweepFactsRunError` and a unit that failed or a count that did not add up `sweep_binary.SweepRunError`, which `main` records as a red check.
    """
    inputs = run_build.tables_inputs()
    spec = load_default_spec()
    start = time.perf_counter()
    if run_build.serialized_tables(out_dir, inputs) is None:
        raise SystemExit(
            f"the stamped window enumerations under {out_dir} are missing, unreadable, or were built from other sources than the ones on disk — run `uv run python -m engine.pipeline.run_build` (or a cycle pass) first; the sweep reads the tables a build left and builds none itself"
        )
    print(f"[t] load_tables {time.perf_counter() - start:.1f}s", flush=True)
    kern_classes = build_kern_classes(out_dir)
    return _sweep(spec, out_dir, max_length, jobs, inputs, kern_classes, summary_name).summary


def build_kern_classes(out_dir: Path) -> Path:
    """Return the path of the kern assignment the build compiled the font under `out_dir` from (`kern-classes.json`), which the sweep checks every shaped break against, or stop with an error when the build left none that opens: the glyph chain writes it beside the font once read-back passes, so a font without one was not written by a build that finished. The facts binary reads it and refuses one out of shape (`sweep_facts_exec.SweepFactsRunError`)."""
    path = out_dir / kern.KERN_CLASSES_JSON
    try:
        with path.open("rb"):
            pass
    except OSError as error:
        raise SystemExit(
            f"{path} is missing or does not read ({error}) — the sweep checks every shaped break against the kern assignment the font was compiled from, which a finished build writes beside it; run `uv run python -m engine.pipeline.run_build` (or a cycle pass) first"
        ) from None
    return path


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


def _sweep(
    spec: ResolvedSpec,
    out_dir: Path,
    max_length: int,
    jobs: int,
    inputs: str,
    kern_classes: Path,
    summary_name: str,
) -> sweep_run_exec.Answer:
    """Sweep every unit at `max_length`, `jobs` at a time and no more than there are units, through the sweep driver (`sweep_run_exec.conform_sweep`), which writes the summary at `out_dir / summary_name`, and return its answer.

    Before any unit starts, the build binary writes the facts file every unit reads into a scratch directory removed when the run ends (`ams-build sweep-facts`, over the tables under `out_dir` stamped `inputs` and `kern_classes`), and the sweep binary is built and the spec dumped. Every unit is one `ams-sweep sweep-font` process the driver starts and reaps; a settlement unit's walk settles in its own process with `max_length` as its horizon and shares no memo file with the build: it keeps every window it settles but the ones that spell out a whole text (`engine/kernel-blood/walk.blood`) until its last text, which at the per-edit maximum length holds tens of megabytes. When a unit fails, the units still queued never start and every running process is killed before the driver exits naming it, and each configuration's merged sequences must be every text of its lengths before anything is written, so the summary is the same at any width and in any finishing order. The answer is held here as well to every configuration the sweeps cover (`conform.swept_configs`) and every text it needs, counted apart from the driver (`sweep_run_exec.expected_texts`), so an answer to another run fails the gate (`sweep_binary.SweepRunError`) whatever its summary says.

    At `conform.SWEEP_MAX_LENGTH` this writes the `conform-sweep` pool record (`cycle_timings.record_pool`): one observation per configuration, its units' highest peak footprint as the driver reads each process's between its exit and its reap, beside the driver's own resident peak as the controller's.
    """
    answer = sweep_run_exec.conform_sweep(spec, out_dir, max_length, jobs, inputs, kern_classes, summary_name)
    if max_length == conform.SWEEP_MAX_LENGTH:
        record_pool(
            "conform-sweep",
            width=answer.width,
            worker_peaks=answer.peaks,
            controller_peak_bytes=answer.driver_peak["resident"],
            worker_reading="footprint",
        )
    return answer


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


def _record_red(message: str, started: float, *, status: str, key: str | None) -> None:
    """Settle run_build's green red over `key`, the key the run took before it read anything the key covers (`_settle_build_red`), then record the red check line (`_failed_check` with `message` and `status`), timed from `started`. So a hand run settles its red as the cycle settles a red run_build child (`artifact_cycle._do_run_build`), and no later `--gates-only` pass can stand on a green over the content this run refused or failed on. A `key` of None is a stop that found nothing against any content, a `--kern-only` pass overtaken before it published (`OVERTAKEN_STATUS`), and settles nothing."""
    from engine.tools.artifact_cycle import run_build_skip_fingerprint

    _withdraw_overwritten_green()
    if key is not None:
        _settle_build_red(key, lambda: run_build_skip_fingerprint(run_build.REPO_ROOT))
    _record_cli_check(_failed_check("build", message, status), started)


def _exit_red(message: str, started: float, *, status: str = REFUSED_STATUS, key: str | None) -> NoReturn:
    """Stop a run_build invocation that refused, or stopped before its build gate was evaluated, with `message`, once `_record_red` has settled the red over `key` and recorded its check line under `status`."""
    _record_red(message, started, status=status, key=key)
    raise SystemExit(message)


@contextmanager
def _recording_failure(record: Callable[[str], None]) -> Iterator[None]:
    """Hand an exception a run raises past its own handlers to `record`, which leaves a FAILED red, as the exception's type and message, then let it propagate with its traceback, which names where it was raised. `main` runs a bare run, a `--gates-only` pass and a `--kern-only` pass under it (`_build_red`), and `run_conform_only` its sweep, so a run that fails leaves a check line unless it is interrupted or killed, whatever it failed on: a contact allow-list or a rune that does not load, say. A SystemExit passes through untouched, because the run records its line before each exit it takes."""
    try:
        yield
    except Exception as error:
        record(f"{type(error).__name__}: {error}")
        raise


def _build_red(started: float) -> Callable[[str], None]:
    """What `_recording_failure` records a run_build failure with: `_record_red`, timed from `started`, over the key as it stands here, before the run reads anything. Under `CYCLE_RUN_ENV` the cycle settles the green, so no key is taken."""
    from engine.tools.artifact_cycle import run_build_skip_fingerprint

    key = None if CYCLE_RUN_ENV in os.environ else run_build_skip_fingerprint(run_build.REPO_ROOT)
    return lambda message: _record_red(message, started, status="FAILED", key=key)


@dataclass(frozen=True)
class GatesOnlyBase:
    """The build a `--gates-only` pass re-runs the gates over: each settlement configuration's decision table paired with its join table, and the build's own pipeline_summary.json, whose defect fields the pass rewrites."""

    tables: dict[str, tuple]
    pipeline_summary: dict


def gates_only_base(out_dir: Path, inputs: str) -> GatesOnlyBase | str:
    """Return the build under `out_dir` that a `--gates-only` pass reads, or the reason the pass refuses it. The pass reads five things: the table heads stamped with `inputs` (`run_build.serialized_tables`, through each configuration's head file), Senior-Regular.otf, the glyph-facts sidecar beside it, which the pin gate reads (`glyph_facts.FILE_NAME`), a pipeline_summary.json that parses to an object, and every configuration's join table, and `every-set`'s where a build makes that table (`every_set.tables`), which the defect gates read with them. `run_gates_only` exits with the returned reason, and the artifact cycle plans a gates-only rerun only when this returns a build (`artifact_cycle.gates_only_base_present`), so the cycle never plans a rerun the pass would refuse over the build on disk, which it would otherwise plan again on every pass until `--fresh`. It leaves out manual_pins_summary.json and the Stage A record, because the pass writes them. Nor does it read the table-only branch's results (the string replay, the rule witnesses and the shipped-order walks), which the pass does not rerun: the pass records a green only over a prior green, which shows that branch passed over a build of the same build-side inputs its key names, and the stamp shows the tables on disk were stamped from those inputs. The build is deterministic, so those can be the tables that branch passed even when the full build that wrote them went red in that branch, and the two checks are necessary conditions for that, not sufficient ones (`run_gates_only` names the gaps). What they show rests on the prior green, never on the red build: a failed run never vouches for the artifacts it left. The cycle deletes pipeline_summary.json before it spawns a full build, and the build writes that file only after the compile and the read-back, so a build the cycle spawned that stopped earlier has no summary and is refused here."""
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
    alone = [every_set.TABLE] if every_set.asked(conform.SETTLEMENT_CONFIGS) else []
    for name in (*serialized, *alone):
        joins_path = out_dir / f"joins-{name}.tsv"
        try:
            joins = table_module.read_join_tsv(joins_path)
            if name in serialized:
                tables[name] = (serialized[name], joins)
        except (OSError, ValueError) as error:
            return f"{joins_path} is missing or unreadable ({error}) — the defect gate reads the join tables beside the enumeration, so this pass cannot rerun the gates over this build; run `uv run python -m engine.pipeline.run_build` first"
    return GatesOnlyBase(tables=tables, pipeline_summary=pipeline_summary)


def facing_side_names(resolution: Mapping) -> list[tuple[str, str]]:
    """The facing pairs of a glyph chain's `resolution` (`glyph_chain_exec.GlyphChain`), in its order, each the names of its leading and its following side, as `ams-build`'s keep check names them (`InventorySources.kept` in `engine/build-blood/kern_inventory.blood`)."""
    names = [kern.Side(*side).name for side in resolution["sides"]]
    return [(names[pair[0]], names[pair[1]]) for pair in resolution["pairs"]]


def _inventory_lists(document: Mapping, facing: Sequence[tuple[str, str]]) -> bool:
    """Whether the inventory `document` lists exactly the facing pairs `facing`, in order, and holds the witness text each of its pairs names."""
    try:
        names = [side["name"] for side in document["sides"]]
        listed = [(names[pair["lead"]], names[pair["follow"]]) for pair in document["pairs"]]
        witnesses = [pair["witness"] for pair in document["pairs"] if pair["witness"] is not None]
        held = all(0 <= witness < len(document["texts"]) for witness in witnesses)
    except KeyError, IndexError, TypeError:
        return False
    return held and listed == list(facing)


def kern_inventory_check_failure(
    out_dir: Path, inputs: str, spec: ResolvedSpec, facing: Sequence[tuple[str, str]] | None = None
) -> str | None:
    """Return why the kern inventory a run wrote under `out_dir` fails the position check, or None when it passes: every text shaped with HarfBuzz over the Senior-Regular.otf beside it with `kern` off, each glyph's name and pen position held to the inventory's (`check_inventory_exec.check_positions`, the first three texts that differ named by `disagreement`). A run writes the inventory over the tables stamped `inputs` (`run_build._run_glyph_chain`), so the inventory is due: one that is missing, does not read as an inventory, or is stamped for other tables fails too, naming the build that writes it, and so does a missing font. The check shapes only the texts that are there, so an inventory that lost its pairs and texts would pass it: a `--gates-only` pass, which writes no inventory, hands it `facing`, the facing pairs its own glyph chain finds over the tables (`facing_side_names`), and an inventory that lists others, or lacks a witness text one of its pairs names, fails. A run that writes the inventory hands none, because the run keeps a document only when it lists the pairs its kern stage finds (`InventorySources.kept`) and otherwise writes it anew. A check binary that refuses either file, does not build or gives no answer fails the check with its message. Its Manual pages' digest is not held, since a page edit leaves the inventory's texts settled over these tables and the font. A full build and a `--gates-only` pass run it after the Manual-pin gate, and a `--kern-only` pass over its staged files before it publishes them, and report a failure on the same `build` check line."""
    from engine.pipeline import kern_inventory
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
    if facing is not None and not _inventory_lists(document, facing):
        return f"the kern inventory at {path} does not list the facing pairs the glyph chain finds over these tables, or lacks a text one of them names, so it was not checked against the font; run `uv run python -m engine.pipeline.run_build`, which writes it anew"
    if not font.is_file():
        return f"no compiled font at {font} to check the kern inventory against; run `uv run python -m engine.pipeline.run_build`"
    try:
        problems = check_inventory_exec.check_positions(
            font,
            path,
            check_inventory_exec.letter_copies(spec),
            kern.overlay_configs(spec),
            texts=len(document["texts"]),
        )
    except (sweep_binary.SweepRunError, sweep_binary.SweepBuildError) as error:
        return f"the kern inventory's position check failed: {error}"
    return check_inventory_exec.disagreement(problems, font) if problems else None


def run_gates_only(out_dir: Path = run_build.OUT_DIR) -> None:
    """Re-run everything a full run does after the table build except the stages that produce artifacts: the defect gate, the Manual-pin replay and the kern inventory's position check (`kern_inventory_check_failure`), over the tables, the Senior-Regular.otf and the `kern-inventory.json` already on disk. `main` holds the lock on the build directory for the whole pass (engine/pipeline/build_lock.py). It takes the run_build key and the Stage A values before it reads any input and deletes the Stage A record immediately before its first write (`_retract_stage_a`), the defect fields, so a refusal before then leaves the record and the build as it found them. It rewrites the defect fields of `pipeline_summary.json` and the Manual-pin summary, writes the record back only once its gates pass over a prior green it stands on (`_settle_stage_a`; a later paragraph says when), and compiles nothing. The rerun depends on the stamp the build left on its serialized enumerations. The stamp names the sources those tables came from, not the build that wrote the Senior-Regular.otf beside them. A stamp that matches the runes on disk is a necessary condition for the green this pass may record; that green also needs a prior green over the same build-side inputs (`artifact_cycle.gates_only_rerun`), because a failed run never vouches for the artifacts it left, and the build is deterministic, so the passing build need not be the one that stamped the tables. Even both together do not show that the tables or Senior-Regular.otf on disk are a passing build's (the next paragraph names the gaps). A mismatch stops with an error instead of sweeping a stale binary. That refusal and the others over the build on disk are `gates_only_base`, the same check the artifact cycle makes before it plans a gates-only rerun. Each refusal records a red check line and clears a green over the same content (`_exit_red`), as a red gate does, unless an input has moved since the pass took its key (`_settle_build_red`). Because the stamp names only what the build reads, every gate-side edit passes it and is re-checked here: the contact allow-list the defect gate reads, and the code `fingerprint.GATE_SIDE_CODE_MODULES` names (the pin gate and its checker, and the kern inventory's position check), which is outside the stamp's code half. That saves a build for a contact allow-list bless and for an edit to the pin gate's code or the position check's. The defect gate runs in `ams-build`'s glyph chain (`run_build.crate_glyph_chain`), whose binary is built (`build_exec.ensure_built`) once the refusals have passed, and whose refusal of its input or of a stage (`glyph_chain_exec.GlyphChainError`), before the pass writes anything, is recorded red with its class and message (`run_build.failure_text`) and stops the pass without a traceback.

    It may record run_build's green under two conditions: a prior green record exists that no run has marked since as one whose files it replaced and whose fonts are the ones on disk (`green_record.artifacts_replaced`), and every input that changed since it is gate-side (`artifact_cycle.gates_only_rerun`). The prior green shows that a completed build over every build-side input its key names passed, the stamp check shows that each enumeration's head carries the stamp of the current sources and semantics tokens, and this pass re-checks the gates the changed inputs feed. With all three it records a green over the new inputs, so the next cycle skips run_build. A full build marks the green before its first write and a kern-only pass before it replaces a file, so one that is interrupted, killed or red leaves a marked record, and this pass records nothing over what it left. The two checks are still not sufficient. The stamp check reads only each enumeration's head, and `ams-build` packs each enumeration into a staged name that it renames over the enumeration only after the kernel's clean exit, so a pack a killed build cut short after its head is left only in the staged file, which the check never reads. The green holds the digests of the two fonts, so a font some other program wrote into engine/out/build is refused a green (`green_record.artifacts_replaced`), but nothing covers the tables' bytes past their heads: a green this pass records over tables edited there vouches for artifacts no passing build wrote. Of the runs behind the pass, only the prior green vouches for the build it stands on: a failed run never vouches for the artifacts it left, even one that went red only at a gate over current tables (`artifact_cycle.gates_only_rerun` says why). Otherwise the pass still runs, still records its check line, and prints which input kept it from recording a green. A check line reports only how one invocation came out, while a green record lets a later pass skip work.

    It writes the Stage A record back (through `_settle_stage_a`, which declines when a Stage A input has moved since the pass began) only when its gates pass, the prior green has per-file lines and no mark, and no build-side input has moved since that green, whether or not this pass records a green. Otherwise a pass that reached its first write leaves no record, which would vouch for tables and a font that no green build over these build-side inputs passed (`artifact_cycle.stage_a_current` says what the cycle trusts the record for).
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
    from engine.tools.green_record import artifacts_replaced

    def run_build_key() -> str:
        return run_build_skip_fingerprint(run_build.REPO_ROOT)

    started = time.perf_counter()
    before = run_build_key()
    current = run_build_skip_files(run_build.REPO_ROOT)
    stage = fingerprint.stage_a(run_build.REPO_ROOT)
    inputs = run_build.tables_inputs()
    summary_path = out_dir / "pipeline_summary.json"
    base = gates_only_base(out_dir, inputs)
    if isinstance(base, str):
        _exit_red(base, started, key=before)
    pipeline_summary = base.pipeline_summary

    spec = load_default_spec()
    build_exec.ensure_built()

    console.phase("defect_gates")
    start = time.perf_counter()
    try:
        chain = run_build.crate_glyph_chain(spec, out_dir, list(base.tables), inputs).chain
    except glyph_chain_exec.GlyphChainError as error:
        _exit_red(run_build.failure_text(error), started, status="FAILED", key=before)
    print(f"[t] defect_gates {time.perf_counter() - start:.1f}s", flush=True)
    pipeline_summary.update({key: chain.summary[key] for key in glyph_chain_exec.DEFECT_SUMMARY_KEYS})
    _retract_stage_a(out_dir)
    output_sink.write_output(summary_path, json.dumps(pipeline_summary, indent=2) + "\n", keep_if_equal=True)
    defect_failure = _defect_gate_failure(pipeline_summary)
    if defect_failure is not None:
        _settle_build_red(before, run_build_key)
        _record_cli_check(_failed_check("build", defect_failure), started)
        raise SystemExit(f"{defect_failure}; see pipeline_summary.json")

    console.phase("run_manual_pin_gate")
    start = time.perf_counter()
    pin_gate = run_manual_pin_gate(out_dir=out_dir, spec=spec)
    print(f"[t] run_manual_pin_gate {time.perf_counter() - start:.1f}s", flush=True)
    print(json.dumps(pin_gate, indent=2))
    pin_failure = manual_pin_gate_failure(pin_gate)
    if pin_failure is not None:
        _settle_build_red(before, run_build_key)
        _record_cli_check(_failed_check("build", pin_failure), started)
        raise SystemExit(f"{pin_failure}; see manual_pins_summary.json")

    console.phase("kern_inventory_check")
    start = time.perf_counter()
    inventory_failure = kern_inventory_check_failure(
        out_dir, inputs, spec, facing_side_names(chain.resolution)
    )
    print(f"[t] kern_inventory_check {time.perf_counter() - start:.1f}s", flush=True)
    if inventory_failure is not None:
        _settle_build_red(before, run_build_key)
        _record_cli_check(_failed_check("build", inventory_failure), started)
        raise SystemExit(inventory_failure)

    gate = evaluate_run_build_gate(pipeline_summary, pin_gate)
    _record_cli_check(gate, started)
    if not gate.ok:
        _settle_build_red(before, run_build_key)
        raise SystemExit(
            "; ".join(gate.failures) + "; see pipeline_summary.json and manual_pins_summary.json"
        )
    # Read once the gates have passed, so a record another run marked while this one ran counts as marked.
    record = read_green_record(BUILD_GREEN)
    labels = moved_input_labels(record, current) or []
    offenders = [label for label in labels if not gate_side_label(label)]
    if (
        record is not None
        and isinstance(record.get("files"), dict)
        and not offenders
        and not artifacts_replaced(record)
    ):
        _settle_stage_a(out_dir, stage)
    if gates_only_rerun(record, current) is not None:
        _settle_green(
            BUILD_GREEN,
            before,
            True,
            run_build_key,
            "run_build",
            files_of=lambda: run_build_skip_files(run_build.REPO_ROOT),
            wrote_font=False,
        )
        return
    if offenders:
        why = f"these build-side inputs moved since the last green build, and a failed run never vouches for the artifacts it left, so only a full build can record a green over them: {', '.join(offenders)}"
    elif record is None:
        why = "there is no prior green build for this pass to stand on"
    elif not isinstance(record.get("files"), dict):
        why = "the last green build predates the per-file record this decision is taken over"
    elif artifacts_replaced(record):
        why = "a run since the last green build replaced that build's files, so only a build can record a green over them"
    else:
        why = "nothing has moved since the last green build, so that green already stands"
    console.warn(f"run_build: green, but this pass recorded no green — {why}")


# The directory this invocation has begun to write under and holds no Stage A record for: set where the record is deleted before the first write (`_retract_stage_a`), and cleared where this run writes its own (`_settle_stage_a`), where a run that changed nothing puts the record back (`run_build._put_back`) and as `main` starts. A record found there meanwhile is another run's (`_withdraw_overwritten_green`).
_writing_under: Path | None = None


def _retract_stage_a(out_dir: Path) -> None:
    """Delete the Stage A record under `out_dir`. Each run_build path captures the record's values (`fingerprint.stage_a`) before it reads an input, and calls this immediately before its first write under `out_dir`: the build binary's run (`run_build_exec.run`) on a build and the defect fields of pipeline_summary.json on a `--gates-only` pass. A build then writes the tables, Senior-Regular.otf and the summaries; a `--gates-only` pass writes the gate summaries. The artifact cycle trusts a matching record beside the summaries and Senior-Regular.otf (`artifact_cycle.stage_a_current`). So a run that writes under `out_dir` and then stops, fails a gate or raises before `_settle_stage_a` leaves no record to vouch for what it left: a corpus built over it carries null Stage A values, which `make verdict-ready` refuses, and the next cycle skips neither run_build nor the corpus build. A run that a check refuses, or that fails, before its first write (`gates_only_base`, a rune that does not load) has changed nothing the record vouches for, so it leaves the record as well: deleting it would keep the next cycle from skipping run_build and the corpus build once the edit is fixed or reverted, though no artifact changed. A `--kern-only` pass does not call this: it runs only over a record that matches the sources, deletes it itself while it replaces files and then puts it back (`run_build._publish_kern_only`), and replaces nothing the record vouches for but the font's `kern` lookup, which the corpus does not read (`run_build.kern_only_run`)."""
    global _writing_under
    _writing_under = Path(out_dir)
    (_writing_under / fingerprint.STAGE_A_FILENAME).unlink(missing_ok=True)


def _withdraw_overwritten_green() -> None:
    """For a run that is going red after its first write under `out_dir`: when a Stage A record stands there, another run has passed since this one deleted it, and this one may have written over the files that run's records vouch for. It can only have done so beside this one where the lock's file was deleted while this one held it (engine/pipeline/build_lock.py). Mark the green record as one whose artifacts are replaced (`green_record.mark_artifacts_replaced`) and delete the Stage A record, so the next pass builds. A run that has written nothing, or that no other has overlapped, changes neither."""
    if _writing_under is None or not (_writing_under / fingerprint.STAGE_A_FILENAME).exists():
        return
    from engine.tools import cycle_paths
    from engine.tools.green_record import mark_artifacts_replaced

    mark_artifacts_replaced(cycle_paths.BUILD_GREEN)
    _retract_stage_a(_writing_under)


def _settle_stage_a(out_dir: Path, values: Mapping[str, str]) -> None:
    """Write the Stage A record under `out_dir` (`fingerprint.write_stage_a`) once a run's gates have passed: the values the run captured (`fingerprint.stage_a`) before it read its inputs, and only while the sources on disk still give them. A Stage A input edited while the run ran may have reached the artifacts after its values were captured, so a record of the captured values could match the sources again once the edit is reverted, beside artifacts built from the edit. The run warns and leaves no record instead, deleting one that another run wrote meanwhile, whose files this run may have written over, as `_settle_green` declines a green whose key moved. The check catches a Stage A edit still on disk at the settle, but not one made and reverted while the run was going: the run may have read the edit, and the record names the sources without it. `_settle_green`'s recompute has the same limit. The cycle never writes this record, so unlike a green it is written under `CYCLE_RUN_ENV` too."""
    global _writing_under
    if fingerprint.stage_a(run_build.REPO_ROOT) != dict(values):
        console.warn(
            "run_build: green, but its Stage A inputs changed while it ran — Stage A record not written"
        )
        _retract_stage_a(out_dir)
        return
    fingerprint.write_stage_a(out_dir, values)
    _writing_under = None


def _settle_build_red(key: str, recompute: Callable[[], str]) -> None:
    """Settle a run_build invocation's red against run_build's green record (`green_record.settle_build_red`): a green over `key`, the key the run took before it read anything the key covers, is deleted while `recompute` still gives that key. Under `CYCLE_RUN_ENV` the cycle settles its child's red the same way, so a child leaves the record, but for the mark another run's green gets when this run wrote over its files (`_withdraw_overwritten_green`)."""
    _withdraw_overwritten_green()
    if CYCLE_RUN_ENV in os.environ:
        return
    from engine.tools import cycle_paths
    from engine.tools.green_record import settle_build_red

    settle_build_red(cycle_paths.BUILD_GREEN, key, recompute)


def _settle_green(
    green_path: Path,
    key: str | None,
    ok: bool,
    recompute: Callable[[], str | None],
    label: str,
    files_of: Callable[[], dict[str, str] | None] | None = None,
    *,
    wrote_font: bool = True,
) -> None:
    """Finalize a standalone green through `green_record.settle_green` and report publication or input drift. `CYCLE_RUN_ENV` gives the cycle ownership of recording and clearing a green, so here a child leaves its records untouched; the mark a build or a kern-only pass puts on run_build's record before it replaces the files (`green_record.mark_artifacts_replaced`) is about those files, not the outcome, so a child writes it too. `files_of` supplies the per-file digest lines behind the key, so a later skip miss can name the input that changed. A `key` of None is a run no key could be computed for, gate:conform's over a build whose behavior-class sidecar does not read (`artifact_cycle.conform_skip_fingerprint`), so its green is not recorded, and its red clears whatever green is there.

    When run_build's green is declined because an input moved, its record is marked again unless the run wrote no font (`wrote_font`, false for a `--gates-only` pass). The lock on the build directory keeps every other run out until this one has settled (engine/pipeline/build_lock.py), but its file can be deleted while a run holds it. A second run that began after the edit was put back may then have gone green and recorded it while this one, begun over the edit, was still writing the font.
    """
    if CYCLE_RUN_ENV in os.environ:
        return
    from engine.tools import cycle_paths
    from engine.tools.green_record import mark_artifacts_replaced, settle_green

    fonts = cycle_paths.BUILD_FONTS if green_path == cycle_paths.BUILD_GREEN else ()
    if not settle_green(green_path, key, ok, recompute, files_of=files_of, fonts=fonts):
        if ok:
            if wrote_font and green_path == cycle_paths.BUILD_GREEN:
                mark_artifacts_replaced(green_path)
            why = (
                "the build left nothing to key it on (behavior_classes.json is missing or does not read)"
                if key is None
                else "its inputs changed while it ran"
            )
            console.warn(f"{label}: green, but {why} — green not recorded")
        return
    where = (
        green_path.relative_to(run_build.REPO_ROOT)
        if green_path.is_relative_to(run_build.REPO_ROOT)
        else green_path
    )
    print(f"{label}: green — fingerprint recorded in {where}", flush=True)


def run_conform_only(max_length: int, jobs: int, started: float) -> None:
    """Run `--conform-only`: gate:conform's sweep at `max_length`, `jobs` units at a time (`run_font_conformance`), over the font and tables on disk, then its check line, timed from `started`, and its green. A refusal, a sweep that failed and an exception raised past both, such as a rune that does not load or an output pipe closed before the result is printed, each clear a green over the same content and leave a red `conform` check line; the exception then propagates with its traceback (`_recording_failure`)."""
    from engine.tools.artifact_cycle import (
        conform_skip_files,
        conform_skip_fingerprint,
        evaluate_conform_gate,
    )
    from engine.tools.cycle_paths import CONFORM_GREEN

    before: str | None = None

    def conform_key() -> str | None:
        return conform_skip_fingerprint(run_build.REPO_ROOT, max_length)

    def record_red(message: str, status: str = "FAILED") -> None:
        _settle_green(CONFORM_GREEN, before, False, conform_key, "gate:conform")
        _record_cli_check(_failed_check("conform", message, status), started)

    with _recording_failure(record_red):
        before = conform_key()
        console.phase("run_font_conformance")
        start = time.perf_counter()
        try:
            conformance = run_font_conformance(max_length=max_length, jobs=jobs)
        except SystemExit as refusal:
            record_red(str(refusal), REFUSED_STATUS)
            raise
        except sweep_facts_exec.SweepFactsRunError as refused:
            message = f"the sweep's facts were refused: {refused}"
            record_red(message, REFUSED_STATUS)
            raise SystemExit(message) from None
        except sweep_binary.SweepRunError as failed:
            message = f"the conformance sweep failed: {failed}"
            record_red(message)
            raise SystemExit(message) from None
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
            files_of=lambda: conform_skip_files(run_build.REPO_ROOT, max_length),
        )
        _record_cli_check(result, started)
    if not result.ok:
        raise SystemExit("font conformance failed; see conform_summary.json")


def main(argv: list[str] | None = None) -> None:
    global _writing_under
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
        help="recompile the font over the tables already on disk after an edit that moved only runes' kern blocks: the kern stage, the defect gates, the GSUB and GPOS emission, the compile, read-back, the kern inventory (kept while it holds) and its position check, keeping the prior green build's Manual-pin summary; refuses as --gates-only does, and records run_build's green when everything that moved since the last green build is a kern block",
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
            f"{kernel_exec.describe_kernel_threads(configs=len(conform.SETTLEMENT_CONFIGS))}, the booking being default's retained memo, every configuration's parked fold product, what each delta in flight adds beyond its own, and default's fold preparation in a slot of its own once every delta has one, and no less than what every configuration holds from the rendezvous on, each with the table every-set beside it in a build that makes it — which AMS_KERNEL_THREADS short-circuits and this flag beats in turn; the string replay after the build has its own width, --replay-threads"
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
    jobs = max(1, stated)
    run_build._build_phase_lines.clear()
    _writing_under = None

    # Held around the failure handler as well, whose key is taken as it starts and whose red may take back a green. The run is timed from when it holds the lock.
    if args.gates_only:
        with build_lock.writing(run_build.OUT_DIR, "a --gates-only pass"):
            with _recording_failure(_build_red(time.perf_counter())):
                run_gates_only(out_dir=run_build.OUT_DIR)
        return

    started = time.perf_counter()

    if args.kern_only:
        with _recording_failure(_build_red(started)):
            run_build.kern_only_run(started=started)
        return

    if args.conform_only:
        from engine.tools import cycle_paths

        with build_lock.reading(cycle_paths.BUILD_OUT):
            run_conform_only(args.conform_max_length, jobs, time.perf_counter())
        return

    with build_lock.writing(run_build.OUT_DIR, "a full build") as lock:
        started = time.perf_counter()
        with _recording_failure(_build_red(started)):
            run_build.full_run(
                started=started,
                lock=lock,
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
