"""Run the sweep driver in the sweep binary, `ams-sweep sweep-run` (`engine/sweep-rs/src/sweep_run.rs`, whose module doc specifies the request, the run, its stops and the answer), beside the Python drivers it stands in for: gate:conform's sweep (`run_build_gates._sweep` and the tail of `run_font_conformance`) and `make conform-deep`'s, exhaustive (`deep_sweep.run_sweep`) and targeted (`deep_sweep.run_targeted`), all through `engine/tools/sweep_runner.py`. Nothing in a build or a cycle calls this module yet; `engine/tools/sweep_run_parity.py` holds the two drivers to each other.

`conform_sweep`, `deep_sweep_run` and `targeted_sweep_run` take what the Python they stand beside takes, write the facts file every unit reads into a scratch directory (`sweep_exec.sweep_facts`) and the request (`request_document`), run the binary (`run`) and return what the Python returns, with each configuration's merged result and the driver's own peak beside it (`Answer`). `run` passes the binary a lifeline (`--lifeline`), the read end of a pipe whose write end this process holds until the binary is reaped and passes to no other child, so however this process ends the binary stops and kills its units, and each unit stops through a lifeline of its own if the binary itself is killed outright. Each line the binary writes to stderr that is not its error, the `[progress]` lines and the deep sweep's report, goes to `say` as it arrives, `console.say` by default, so the lines reach this process's stdout as they did when the Python drivers printed them. An exception that ends the wait, a stop signal's `KeyboardInterrupt` among them, closes the lifeline and gives the binary `STOP_GRACE_SECONDS` to kill its units and exit before it is killed.

The binary's exit decides what is raised: 1, a unit that failed or a count that did not add up, raises `sweep_binary.SweepRunError` (a `RuntimeError`, as the Python drivers' failures are) with the binary's message; 128 plus SIGINT's, SIGTERM's or SIGHUP's number, a stop signal that reached the binary, raises `artifact_cycle.CycleStopped` with that signal, as `deep_sweep.main` catches it; and anything else, the lifeline's 3 among them, raises `SweepRunError` naming the status.

The module lives under `engine/tools` because the sweep is gate-side code; it reaches the pipeline only through what the Python drivers import too.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from engine.pipeline import conform, kernel_exec
from engine.pipeline.labels import features_for_config
from engine.pipeline.model import CellId, GlyphRecord, ResolvedSpec, isolated_overlay_active
from engine.tools import console, sweep_binary, sweep_exec

REQUEST_FORMAT = "ams-sweep-run-request/1"
ANSWER_FORMAT = "ams-sweep-run/1"
PLAN_FORMAT = "ams-sweep-run-plan/1"
ERROR_PREFIX = "ams-sweep: "
# How long a binary whose lifeline this process closed is given to kill its units and exit before it is killed.
STOP_GRACE_SECONDS = 5.0
# The exits a stop signal that reached the binary gives it: 128 plus the signal's number.
STOP_EXITS = {128 + int(stop): int(stop) for stop in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)}
ANSWER_KEYS = frozenset(
    {
        "format",
        "summary",
        "sequences_by_config",
        "results",
        "peaks",
        "driver_peak",
        "units",
        "width",
        "targeted",
    }
)


def config_entries(spec: ResolvedSpec) -> list[dict]:
    """Each acceptance configuration as the request lists it, in `conform.ACCEPTANCE_CONFIGS` order: its roster, its features and settlement features as `sweep_exec.sweep_font_reaped` reads them, and whether it is a cosmetic configuration and whether the isolated overlay is active under it, which decide its units' arguments."""
    entries = []
    for config in conform.ACCEPTANCE_CONFIGS:
        features = features_for_config(config)
        settle = sweep_exec._settle_features(spec, features)
        roster = (
            "overlay"
            if config in conform.OVERLAY_CONFIGS
            else "cosmetic" if config in conform.COSMETIC_CONFIGS else "settlement"
        )
        entries.append(
            {
                "name": config,
                "roster": roster,
                "features": sorted(features),
                "settle_features": sorted(settle),
                "cosmetic": settle != features,
                "overlay": isolated_overlay_active(spec, features),
            }
        )
    return entries


def exhaustive_texts(max_length: int, triggers: Mapping[str, frozenset[str]] | None = None) -> dict:
    """The exhaustive mode: every text up to `max_length` symbols, a configuration that `triggers` maps to letters shaping only the texts that hold one."""
    return {
        "kind": "exhaustive",
        "max_length": max_length,
        "triggers": {
            config: sorted(ord(ch) for ch in letters) for config, letters in (triggers or {}).items()
        },
    }


def targeted_texts(build: Path, unit_texts: int) -> dict:
    """The targeted mode: the `settle:bk1-la4` rules' texts read from the settlement tables' heads in `build`, cut into units of at least `unit_texts` texts (`deep_sweep.TARGETED_UNIT_TEXTS`)."""
    return {"kind": "targeted", "build": str(build), "unit_texts": unit_texts}


def request_document(
    spec: ResolvedSpec,
    facts: Path,
    font_path: Path,
    summary: Path,
    *,
    driver: str,
    jobs: int,
    texts: dict,
    memo_windows: int | None = None,
    report_seconds: float | None = None,
    unit_program: Path | None = None,
) -> dict:
    """The request for one run over the facts file `facts` for `font_path`, its summary written at `summary`, as the crate's module doc specifies it; the spec dump is `kernel_exec._spec_dump`'s and the settlement flags this process's."""
    return {
        "format": REQUEST_FORMAT,
        "driver": driver,
        "spec": str(kernel_exec._spec_dump(spec)),
        "facts": str(facts),
        "font": str(font_path),
        "summary": str(summary),
        "jobs": jobs,
        "memo_windows": memo_windows,
        "settlement_flags": kernel_exec.settlement_flags(),
        "report_seconds": report_seconds,
        "relink_lock": str(sweep_binary.LOCK_PATH),
        "unit_program": None if unit_program is None else str(unit_program),
        "configs": config_entries(spec),
        "overlay_max_length": conform.OVERLAY_MAX_LENGTH,
        "cosmetic_max_length": conform.COSMETIC_MAX_LENGTH,
        "texts": texts,
    }


def run(request: Mapping, *, say: Callable[[str], None] | None = console.say, plan: bool = False) -> dict:
    """Run the binary over `request` on its standard input, with a lifeline, as the module docstring says, and return its answer, the one JSON line it wrote, or with `plan` the plan it answers without running anything."""
    sweep_binary.ensure_built()
    read_end, held = os.pipe()
    arguments = ["sweep-run", "-", f"--lifeline=/dev/fd/{read_end}", *(["--plan"] if plan else [])]
    try:
        process = sweep_binary.spawn(arguments, stdin=subprocess.PIPE, pass_fds=(read_end,))
    except BaseException:
        os.close(held)
        raise
    finally:
        os.close(read_end)
    assert process.stdin is not None and process.stdout is not None and process.stderr is not None
    stdout_pipe, stderr_pipe = process.stdout, process.stderr
    taken: list[bytes] = []
    reader = threading.Thread(target=lambda: taken.append(stdout_pipe.read()), daemon=True)
    lines: list[str] = []
    errors: list[str] = []
    lifeline: int | None = held
    try:
        with stdout_pipe, stderr_pipe:
            try:
                reader.start()
                try:
                    process.stdin.write(json.dumps(request).encode())
                    process.stdin.close()
                except BrokenPipeError:
                    pass
                for raw in stderr_pipe:
                    line = raw.decode(errors="replace").rstrip("\n")
                    if line.startswith(ERROR_PREFIX):
                        errors.append(line.removeprefix(ERROR_PREFIX))
                    else:
                        lines.append(line)
                        if say is not None:
                            say(line)
                reader.join()
                returncode = process.wait()
            except BaseException:
                os.close(lifeline)
                lifeline = None
                deadline = time.monotonic() + STOP_GRACE_SECONDS
                while process.poll() is None and time.monotonic() < deadline:
                    time.sleep(0.05)
                if process.poll() is None:
                    process.kill()
                    process.wait()
                raise
    finally:
        if lifeline is not None:
            os.close(lifeline)
    if returncode == 0 and not errors:
        return _answer(taken[0] if taken else b"", PLAN_FORMAT if plan else ANSWER_FORMAT, plan)
    if returncode == 1:
        raise sweep_binary.SweepRunError("\n".join(errors) or "sweep-run failed")
    if returncode in STOP_EXITS:
        from engine.tools.artifact_cycle import CycleStopped

        raise CycleStopped(STOP_EXITS[returncode])
    raise sweep_binary.SweepRunError(
        f"the sweep binary exited {returncode} on sweep-run: {chr(10).join([*lines, *errors])}"
    )


def _answer(stdout: bytes, format_: str, plan: bool) -> dict:
    """The one JSON line the binary answered, an object in `format_`. Raises `SweepRunError` for anything else."""
    if not stdout.endswith(b"\n") or b"\n" in stdout[:-1]:
        raise sweep_binary.SweepRunError("sweep-run answered other than one line")
    try:
        found = json.loads(stdout)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise sweep_binary.SweepRunError(f"sweep-run's answer is not JSON: {error}") from None
    if not isinstance(found, dict) or found.get("format") != format_:
        raise sweep_binary.SweepRunError(f"sweep-run answered {str(found)[:300]}")
    if not plan and found.keys() != ANSWER_KEYS:
        raise sweep_binary.SweepRunError(f"sweep-run answered the keys {sorted(found)}")
    return found


def config_result(document: Mapping) -> conform.ConformanceConfigResult:
    """One merged result of the answer as `conform.ConformanceConfigResult`, decoded as `sweep_exec.sweep_font_reaped` decodes a unit's."""
    config = document["config"]
    return conform.ConformanceConfigResult(
        config=config,
        sequences=document["sequences"],
        shaping_runs=document["shaping_runs"],
        divergences_by_kind=dict(document["divergences_by_kind"]),
        exemplars=[
            conform.DivergenceExemplar(
                conform.Divergence(
                    exemplar["text"],
                    config,
                    exemplar["position"],
                    exemplar["expected"],
                    exemplar["got"],
                    exemplar["kind"],
                ),
                exemplar["length"],
                exemplar["rank"],
            )
            for exemplar in document["exemplars"]
        ],
        first_seen={kind: tuple(seen) for kind, seen in document["first_seen"].items()},
        notes=list(document["notes"]),
        modes=list(document["modes"]),
    )


@dataclass(frozen=True)
class Answer:
    """What a run answers: the dict `run_font_conformance` returns (`summary`), the texts each configuration shaped, each configuration's merged result, each configuration's highest unit peak, the driver's own peak footprint and resident peak, the unit count and width, and for the targeted mode each settlement configuration's rules, guard certificates and texts."""

    summary: dict
    sequences_by_config: dict[str, int]
    results: list[conform.ConformanceConfigResult]
    peaks: dict[str, int]
    driver_peak: dict[str, int]
    units: int
    width: int
    targeted: dict[str, dict[str, int]] | None

    @classmethod
    def of(cls, document: Mapping) -> Answer:
        return cls(
            summary=dict(document["summary"]),
            sequences_by_config=dict(document["sequences_by_config"]),
            results=[config_result(result) for result in document["results"]],
            peaks=dict(document["peaks"]),
            driver_peak=dict(document["driver_peak"]),
            units=document["units"],
            width=document["width"],
            targeted=document["targeted"],
        )

    def deep_summary(self) -> dict:
        """The summary `deep_sweep._summary` makes: `run_font_conformance`'s, with the texts each configuration shaped after its sequences."""
        summary = {
            "sequences": self.summary["sequences"],
            "sequences_by_config": dict(self.sequences_by_config),
        }
        summary.update((key, value) for key, value in self.summary.items() if key != "sequences")
        return summary


def _with_facts(
    spec: ResolvedSpec,
    font_path: Path,
    glyphs: Mapping[CellId, GlyphRecord] | None,
    kern_sides: conform.KernSides | None,
    prefix: str,
    ask: Callable[[Path], Answer],
) -> Answer:
    """Build the binary, dump the spec, write the facts for `font_path` into a scratch directory removed once `ask` returns, and return what `ask` answers over them, as the Python drivers prepare their units."""
    sweep_binary.ensure_built()
    kernel_exec._spec_dump(spec)
    with tempfile.TemporaryDirectory(prefix=prefix) as scratch:
        facts = sweep_exec.sweep_facts(Path(scratch) / "facts.json", font_path, spec, glyphs, kern_sides)
        return ask(facts)


def conform_sweep(
    spec: ResolvedSpec,
    out_dir: Path,
    max_length: int,
    jobs: int,
    glyphs: Mapping[CellId, GlyphRecord],
    kern_sides: conform.KernSides,
    summary_name: str = "conform_summary.json",
    *,
    say: Callable[[str], None] | None = console.say,
    unit_program: Path | None = None,
) -> Answer:
    """gate:conform's sweep, `run_build_gates._sweep` with the summary `run_font_conformance` writes and returns: every unit of the font under `out_dir` at `max_length`, `jobs` at a time, the summary written at `out_dir / summary_name`."""
    font_path = out_dir / "Senior-Regular.otf"

    def ask(facts: Path) -> Answer:
        request = request_document(
            spec,
            facts,
            font_path,
            out_dir / summary_name,
            driver="conform",
            jobs=jobs,
            texts=exhaustive_texts(max_length),
            unit_program=unit_program,
        )
        return Answer.of(run(request, say=say))

    return _with_facts(spec, font_path, glyphs, kern_sides, "ams-conform-", ask)


def deep_sweep_run(
    spec: ResolvedSpec,
    glyphs: Mapping,
    kern_sides: conform.KernSides | None,
    letters: Mapping[str, frozenset[str]],
    memo_windows: int,
    out_dir: Path,
    summary_name: str,
    max_length: int,
    jobs: int,
    report_every: float,
    *,
    say: Callable[[str], None] | None = console.say,
    unit_program: Path | None = None,
) -> Answer:
    """`deep_sweep.run_sweep` over the plan `deep_sweep.plan_sweep` makes, given as its parts: the spec, the glyph inventory, the kern assignment, each configuration's trigger letters (`conform.trigger_letters` of the plan's trigger runes), and the window ceiling. The font is `out_dir`'s and the summary is written at `out_dir / summary_name`; `deep_summary` of the answer and its `peaks` are what `run_sweep` returns."""
    font_path = out_dir / "Senior-Regular.otf"

    def ask(facts: Path) -> Answer:
        request = request_document(
            spec,
            facts,
            font_path,
            out_dir / summary_name,
            driver="deep",
            jobs=jobs,
            texts=exhaustive_texts(max_length, letters),
            memo_windows=memo_windows,
            report_seconds=report_every,
            unit_program=unit_program,
        )
        return Answer.of(run(request, say=say))

    return _with_facts(spec, font_path, glyphs, kern_sides, "ams-deep-sweep-", ask)


def targeted_sweep_run(
    spec: ResolvedSpec,
    glyphs: Mapping,
    kern_sides: conform.KernSides | None,
    memo_windows: int,
    out_dir: Path,
    summary_name: str,
    unit_texts: int,
    jobs: int,
    report_every: float,
    *,
    say: Callable[[str], None] | None = console.say,
    unit_program: Path | None = None,
) -> Answer:
    """`deep_sweep.run_targeted` over the plan `deep_sweep.plan_targeted` makes from the tables' heads in `out_dir`, which the binary reads itself: the spec, the glyph inventory, the kern assignment and the window ceiling given, the units cut at `unit_texts` (`deep_sweep.TARGETED_UNIT_TEXTS`), the font `out_dir`'s and the summary written at `out_dir / summary_name`."""
    font_path = out_dir / "Senior-Regular.otf"

    def ask(facts: Path) -> Answer:
        request = request_document(
            spec,
            facts,
            font_path,
            out_dir / summary_name,
            driver="deep",
            jobs=jobs,
            texts=targeted_texts(out_dir, unit_texts),
            memo_windows=memo_windows,
            report_seconds=report_every,
            unit_program=unit_program,
        )
        return Answer.of(run(request, say=say))

    return _with_facts(spec, font_path, glyphs, kern_sides, "ams-deep-sweep-", ask)


def plan(request: Mapping) -> dict:
    """The plan the binary would run `request` with (`--plan`): the width, and each unit's configuration, last symbol, text count, triggers, `sweep-font` arguments and, for a targeted unit, the SHA-256 of its standard input; each configuration's text count; and for the targeted mode each configuration's rules, guards and texts."""
    return run(request, say=None, plan=True)


def texts_digest(texts: Sequence[str]) -> str:
    """The SHA-256 of a targeted unit's texts as its standard input spells them (`sweep_exec._texts_input`), which the plan answers for each targeted unit."""
    import hashlib

    return hashlib.sha256(sweep_exec._texts_input(texts)).hexdigest()
