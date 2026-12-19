"""Hold the sweep driver in the sweep binary (`ams-sweep sweep-run`, `engine/tools/sweep_run_exec.py`) to the Python drivers it stands beside: gate:conform's sweep (`run_build_gates._sweep`, with the summary `run_font_conformance` writes and returns) and `make conform-deep`'s, exhaustive (`deep_sweep.run_sweep`) and targeted (`deep_sweep.run_targeted`). Each side runs over the same spec, glyph inventory, kern assignment and font, and `compare` lists every difference in what a caller reads: the summary dict, each configuration's merged result, the summary file's bytes, and which configurations record a unit peak. The peaks' values and the run's time are measured, not compared.

The Python side's merged results are read as its driver makes them, by watching `conform.merge_unit_results` for the length of the run, and its peaks as `sweep_runner.run_units` returns them, so neither driver is changed to be compared. `plan_units` holds the binary's plan (`--plan`) to the Python's units, text counts and `sweep-font` arguments; `targeted_plan` holds its targeted units to `deep_sweep.targeted_units`' by each unit's configuration, count and the SHA-256 of its texts.

`delaying_program` writes a stand-in for the sweep binary that sleeps a time fixed by its arguments before it runs the binary, so the units finish in another order than they start, in either driver.

Run as `uv run python -m engine.tools.sweep_run_parity live-conform --build <directory> --jobs 4` to compare the two drivers over a build's tables and font, or `live-plan --build <directory>` to compare their plans over a build's heads and the live alphabet; the build directory is read and the summaries are written beside it, so give it a copy of `engine/out/build`.
"""

from __future__ import annotations

import argparse
import contextlib
import dataclasses
import json
import sys
import tempfile
import time
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path

from engine.pipeline import conform, run_build, run_build_gates, table
from engine.pipeline.model import ResolvedSpec
from engine.tools import deep_sweep, peak_rss, sweep_binary, sweep_exec, sweep_run_exec, sweep_runner


@dataclasses.dataclass
class Side:
    """What one driver gave: the summary dict its caller reads, each configuration's merged result, the summary file's bytes, each configuration's highest unit peak, the driver's own peak where it is read, and the seconds it took."""

    summary: dict
    results: list[conform.ConformanceConfigResult]
    summary_bytes: bytes
    peaks: dict[str, int]
    driver_peak: int | None
    seconds: float


@contextlib.contextmanager
def _swapped(owner: object, name: str, value: object) -> Iterator[None]:
    """`owner.name` set to `value` for the length of the block."""
    original = getattr(owner, name)
    setattr(owner, name, value)
    try:
        yield
    finally:
        setattr(owner, name, original)


@contextlib.contextmanager
def _watched(merged: list[conform.ConformanceConfigResult], peaks: dict[str, int]) -> Iterator[None]:
    """Record every merged result `conform.merge_unit_results` returns and the peaks `sweep_runner.run_units` returns, for the length of the block."""
    merge = conform.merge_unit_results
    run_units = sweep_runner.run_units

    def merging(config, results):
        result = merge(config, results)
        merged.append(result)
        return result

    def running(*args, **kwargs):
        collected, found = run_units(*args, **kwargs)
        peaks.update(found)
        return collected, found

    with _swapped(conform, "merge_unit_results", merging), _swapped(sweep_runner, "run_units", running):
        yield


@contextlib.contextmanager
def _program(program: Path | None) -> Iterator[None]:
    """The sweep binary's path set to `program` for the Python driver's spawns, when one is given."""
    if program is None:
        yield
        return
    sweep_binary.ensure_built()
    with _swapped(sweep_binary, "BINARY", program):
        yield


def conform_form(summary: dict) -> dict:
    """`deep_sweep._summary`'s dict less the texts by configuration, which is the dict `run_font_conformance` returns."""
    return {key: value for key, value in summary.items() if key != "sequences_by_config"}


def python_conform(
    spec: ResolvedSpec,
    out_dir: Path,
    max_length: int,
    jobs: int,
    glyphs: Mapping,
    kern_sides: conform.KernSides,
    summary_name: str,
    *,
    program: Path | None = None,
) -> Side:
    """gate:conform's sweep in Python: `run_build_gates._sweep`, its report written at `out_dir / summary_name` as `run_font_conformance` writes it. Its pool record is caught, not written, and gives the driver's peak."""
    merged: list[conform.ConformanceConfigResult] = []
    peaks: dict[str, int] = {}
    pools: list[dict] = []
    started = time.perf_counter()
    with (
        _watched(merged, peaks),
        _program(program),
        _swapped(run_build_gates, "record_pool", lambda _name, **fields: pools.append(fields)),
    ):
        report = run_build_gates._sweep(spec, out_dir, max_length, jobs, glyphs, kern_sides)
    report.write(out_dir / summary_name)
    seconds = time.perf_counter() - started
    return Side(
        summary=conform_form(deep_sweep._summary(report, merged)),
        results=merged,
        summary_bytes=(out_dir / summary_name).read_bytes(),
        peaks=peaks,
        driver_peak=pools[0]["controller_peak_bytes"] if pools else peak_rss.peak_rss_self_bytes(),
        seconds=seconds,
    )


def rust_conform(
    spec: ResolvedSpec,
    out_dir: Path,
    max_length: int,
    jobs: int,
    glyphs: Mapping,
    kern_sides: conform.KernSides,
    summary_name: str,
    *,
    program: Path | None = None,
    say: Callable[[str], None] | None = None,
) -> tuple[Side, sweep_run_exec.Answer]:
    """gate:conform's sweep in the binary (`sweep_run_exec.conform_sweep`)."""
    started = time.perf_counter()
    answer = sweep_run_exec.conform_sweep(
        spec, out_dir, max_length, jobs, glyphs, kern_sides, summary_name, say=say, unit_program=program
    )
    seconds = time.perf_counter() - started
    return (
        Side(
            summary=answer.summary,
            results=answer.results,
            summary_bytes=(out_dir / summary_name).read_bytes(),
            peaks=answer.peaks,
            driver_peak=answer.driver_peak["footprint"],
            seconds=seconds,
        ),
        answer,
    )


def python_deep(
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
    program: Path | None = None,
) -> Side:
    """`deep_sweep.run_sweep` over a plan of `spec`'s units with `letters` as their trigger letters, the font and the summary in `out_dir`."""
    plan = deep_sweep.SweepPlan(
        spec=spec,
        glyphs=glyphs,
        units=run_build_gates.sweep_units(conform.spec_alphabet(spec), max_length, letters),
        memo_windows=memo_windows,
        kern_sides=kern_sides,
    )
    merged: list[conform.ConformanceConfigResult] = []
    peaks: dict[str, int] = {}
    started = time.perf_counter()
    with (
        _watched(merged, peaks),
        _program(program),
        _swapped(run_build, "OUT_DIR", out_dir),
        _swapped(deep_sweep, "SUMMARY_NAME", summary_name),
    ):
        summary, _peaks = deep_sweep.run_sweep(plan, max_length, jobs, report_every)
    return Side(
        summary=summary,
        results=merged,
        summary_bytes=(out_dir / summary_name).read_bytes(),
        peaks=peaks,
        driver_peak=None,
        seconds=time.perf_counter() - started,
    )


def rust_deep(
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
    program: Path | None = None,
    say: Callable[[str], None] | None = None,
) -> tuple[Side, sweep_run_exec.Answer]:
    """`deep_sweep.run_sweep`'s run in the binary (`sweep_run_exec.deep_sweep_run`)."""
    started = time.perf_counter()
    answer = sweep_run_exec.deep_sweep_run(
        spec,
        glyphs,
        kern_sides,
        letters,
        memo_windows,
        out_dir,
        summary_name,
        max_length,
        jobs,
        report_every,
        say=say,
        unit_program=program,
    )
    return (
        Side(
            summary=answer.deep_summary(),
            results=answer.results,
            summary_bytes=(out_dir / summary_name).read_bytes(),
            peaks=answer.peaks,
            driver_peak=answer.driver_peak["footprint"],
            seconds=time.perf_counter() - started,
        ),
        answer,
    )


def python_targeted(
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
    program: Path | None = None,
) -> Side:
    """`deep_sweep.run_targeted` over the plan the heads in `out_dir` give (`deep_sweep.targeted_texts`, `targeted_units` at `unit_texts`), the font and the summary in `out_dir`."""
    tables = {config: table.read_windows_head(out_dir, config)[1] for config in conform.SETTLEMENT_CONFIGS}
    texts = deep_sweep.targeted_texts(spec, tables)
    del tables
    units, slices = deep_sweep.targeted_units(conform.spec_alphabet(spec), texts.groups, unit_texts)
    plan = deep_sweep.TargetedPlan(spec, glyphs, texts, units, slices, memo_windows, kern_sides)
    merged: list[conform.ConformanceConfigResult] = []
    peaks: dict[str, int] = {}
    started = time.perf_counter()
    with (
        _watched(merged, peaks),
        _program(program),
        _swapped(run_build, "OUT_DIR", out_dir),
        _swapped(deep_sweep, "TARGETED_SUMMARY_NAME", summary_name),
    ):
        summary, _peaks = deep_sweep.run_targeted(plan, jobs, report_every)
    return Side(
        summary=summary,
        results=merged,
        summary_bytes=(out_dir / summary_name).read_bytes(),
        peaks=peaks,
        driver_peak=None,
        seconds=time.perf_counter() - started,
    )


def rust_targeted(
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
    program: Path | None = None,
    say: Callable[[str], None] | None = None,
) -> tuple[Side, sweep_run_exec.Answer]:
    """`deep_sweep.run_targeted`'s run in the binary (`sweep_run_exec.targeted_sweep_run`)."""
    started = time.perf_counter()
    answer = sweep_run_exec.targeted_sweep_run(
        spec,
        glyphs,
        kern_sides,
        memo_windows,
        out_dir,
        summary_name,
        unit_texts,
        jobs,
        report_every,
        say=say,
        unit_program=program,
    )
    return (
        Side(
            summary=answer.deep_summary(),
            results=answer.results,
            summary_bytes=(out_dir / summary_name).read_bytes(),
            peaks=answer.peaks,
            driver_peak=answer.driver_peak["footprint"],
            seconds=time.perf_counter() - started,
        ),
        answer,
    )


def compare(python: Side, rust: Side) -> list[str]:
    """Every difference between the two sides in what a caller reads: the summary dict, each configuration's merged result, the summary file's bytes, and which configurations record a unit peak."""
    differences = []
    if python.summary != rust.summary:
        differences.append(f"the summaries differ: {python.summary} against {rust.summary}")
    if [result.config for result in python.results] != [result.config for result in rust.results]:
        differences.append("the merged results are of other configurations")
    for ours, theirs in zip(python.results, rust.results):
        if ours != theirs:
            differences.append(f"{ours.config}'s merged results differ: {ours} against {theirs}")
    if python.summary_bytes != rust.summary_bytes:
        differences.append("the summary files differ")
    if set(python.peaks) != set(rust.peaks):
        differences.append(f"the peaks are of {sorted(python.peaks)} against {sorted(rust.peaks)}")
    return differences


class _Arguments(Exception):
    """Carries the arguments a stubbed spawn was asked for."""

    def __init__(self, arguments: list[str]) -> None:
        super().__init__(arguments)
        self.arguments = arguments


def python_arguments(
    spec: ResolvedSpec, facts: Path, font_path: Path, unit, max_length: int, memo_windows
) -> list[str]:
    """The `sweep-font` arguments `sweep_exec.sweep_font_reaped` builds for an exhaustive unit, caught at its spawn."""

    def caught(arguments, *_args, **_kwargs):
        raise _Arguments(list(arguments))

    with _swapped(sweep_binary, "run_reaped", caught), _swapped(sweep_binary, "ensure_built", lambda: None):
        try:
            sweep_exec.sweep_font_reaped(
                spec,
                facts,
                font_path,
                unit.config,
                max_length,
                last=unit.last,
                triggers=unit.triggers,
                max_windows=memo_windows,
                progress=lambda _count: None,
            )
        except _Arguments as asked:
            return asked.arguments
    raise AssertionError("sweep_font_reaped spawned nothing")


def plan_units(
    spec: ResolvedSpec,
    facts: Path,
    font_path: Path,
    max_length: int,
    letters: Mapping[str, frozenset[str]] | None,
    *,
    driver: str,
    jobs: int,
    memo_windows: int | None = None,
) -> list[str]:
    """Every difference between the binary's plan (`--plan`) and the Python's for the exhaustive mode: each unit's configuration, last symbol, text count, triggers and `sweep-font` arguments (`run_build_gates.sweep_units`, `sweep_exec.sweep_font_reaped`), each configuration's text count (`run_build_gates.config_texts`), and the width."""
    request = sweep_run_exec.request_document(
        spec,
        facts,
        font_path,
        font_path.with_name("unused-summary.json"),
        driver=driver,
        jobs=jobs,
        texts=sweep_run_exec.exhaustive_texts(max_length, letters),
        memo_windows=memo_windows,
    )
    found = sweep_run_exec.plan(request)
    units = run_build_gates.sweep_units(conform.spec_alphabet(spec), max_length, letters)
    expected_units = [
        {
            "config": unit.config,
            "last": None if unit.last is None else ord(unit.last),
            "texts": unit.texts,
            "triggers": sorted(ord(ch) for ch in unit.triggers),
            "arguments": python_arguments(spec, facts, font_path, unit, max_length, memo_windows),
            "digest": None,
        }
        for unit in units
    ]
    differences = []
    if found["units"] != expected_units:
        for at, (ours, theirs) in enumerate(zip(expected_units, found["units"])):
            if ours != theirs:
                differences.append(f"unit {at}: {ours} against {theirs}")
                break
        if len(found["units"]) != len(expected_units):
            differences.append(f"{len(expected_units)} units against {len(found['units'])}")
    if found["config_texts"] != run_build_gates.config_texts(spec, max_length, letters):
        differences.append(f"the text counts differ: {found['config_texts']}")
    if found["width"] != max(1, min(jobs, len(units))):
        differences.append(f"the width is {found['width']}")
    return differences


def targeted_plan(
    spec: ResolvedSpec, facts: Path, font_path: Path, build: Path, unit_texts: int
) -> tuple[list[str], dict]:
    """Every difference between the binary's targeted plan and the Python's over the heads in `build`: each unit's configuration, text count and the SHA-256 of its texts, and each configuration's rules, guard certificates and texts; and the binary's plan."""
    request = sweep_run_exec.request_document(
        spec,
        facts,
        font_path,
        font_path.with_name("unused-summary.json"),
        driver="deep",
        jobs=1,
        texts=sweep_run_exec.targeted_texts(build, unit_texts),
        memo_windows=deep_sweep.DEEP_SWEEP_MEMO_WINDOWS,
    )
    found = sweep_run_exec.plan(request)
    tables = {config: table.read_windows_head(build, config)[1] for config in conform.SETTLEMENT_CONFIGS}
    texts = deep_sweep.targeted_texts(spec, tables)
    del tables
    units, slices = deep_sweep.targeted_units(conform.spec_alphabet(spec), texts.groups, unit_texts)
    expected = [
        (unit.config, unit.texts, sweep_run_exec.texts_digest(unit_slice))
        for unit, unit_slice in zip(units, slices)
    ]
    given = [(unit["config"], unit["texts"], unit["digest"]) for unit in found["units"]]
    differences = []
    if given != expected:
        mismatched = next(
            (at for at, (ours, theirs) in enumerate(zip(expected, given)) if ours != theirs), None
        )
        differences.append(f"{len(expected)} units against {len(given)}, the first differing at {mismatched}")
    counts = {
        config: {
            "rules": texts.rules[config],
            "guards": texts.guards[config],
            "texts": sum(len(group) for group in texts.groups[config]),
        }
        for config in conform.SETTLEMENT_CONFIGS
    }
    if found["targeted"] != counts:
        differences.append(f"the configurations' counts differ: {counts} against {found['targeted']}")
    return differences, found


def delaying_program(directory: Path, binary: Path = sweep_binary.BINARY, most_ms: int = 90) -> Path:
    """Write a stand-in for the sweep binary into `directory` that sleeps up to `most_ms` milliseconds, a time fixed by a checksum of its arguments, before it runs `binary` with them, and return its path."""
    program = directory / "delayed-ams-sweep"
    program.write_text(
        "#!/bin/sh\n"
        f'wait=$(( $(printf "%s" "$*" | cksum | cut -d " " -f 1) % {most_ms + 1} ))\n'
        'sleep "$(printf "0.%03d" "$wait")"\n'
        f'exec "{binary}" "$@"\n'
    )
    program.chmod(0o755)
    return program


def minimal_facts(spec: ResolvedSpec, path: Path) -> Path:
    """A facts file holding only its format and the spec's alphabet, which is all a plan reads."""
    path.write_text(
        json.dumps(
            {"format": sweep_exec.FACTS_FORMAT, "alphabet": [ord(ch) for ch in conform.spec_alphabet(spec)]}
        )
    )
    return path


def _live_conform(build: Path, jobs: int, max_length: int, stamp_root: Path | None) -> int:
    """Compare the two drivers over the build in `build`, one after the other, Python's first, and print their times and peaks. The tables must carry the stamp of this checkout's sources, or with `stamp_root` of that checkout's, for a build another checkout made from the same data (`fingerprint.tables_value`)."""
    from engine.pipeline import fingerprint
    from engine.pipeline.spec_load import load_default_spec

    spec = load_default_spec()
    inputs = run_build.tables_inputs()
    if stamp_root is not None:
        inputs = inputs.replace(
            fingerprint.tables_value(run_build.REPO_ROOT), fingerprint.tables_value(stamp_root), 1
        )
    serialized = run_build.serialized_tables(build, inputs)
    if serialized is None:
        print(f"the tables under {build} are not stamped with the sources on disk", file=sys.stderr)
        return 1
    glyphs = run_build.mint_cell_glyphs(spec, serialized)
    del serialized
    kern_sides = run_build_gates.load_build_kern_sides(build)
    python = python_conform(spec, build, max_length, jobs, glyphs, kern_sides, "conform_summary.python.json")
    rust, answer = rust_conform(
        spec, build, max_length, jobs, glyphs, kern_sides, "conform_summary.rust.json"
    )
    differences = compare(python, rust)

    def megabytes(count: int) -> str:
        return f"{count / 1e6:.1f}"

    for side, name in ((python, "python"), (rust, "rust")):
        peaks = ", ".join(f"{config} {megabytes(peak)}" for config, peak in sorted(side.peaks.items()))
        driver = "unread" if side.driver_peak is None else f"{megabytes(side.driver_peak)} MB"
        print(f"{name}: {side.seconds:.1f}s, driver peak {driver}, unit peaks (MB): {peaks}")
    print(f"rust driver: resident peak {megabytes(answer.driver_peak['resident'])} MB, width {answer.width}")
    print(json.dumps(rust.summary, indent=2))
    for difference in differences:
        print(f"DIFFERENCE: {difference}")
    print("summary files equal" if python.summary_bytes == rust.summary_bytes else "summary files DIFFER")
    return 1 if differences else 0


def _live_plan(build: Path, unit_texts: int) -> int:
    """Compare the two drivers' plans over the live alphabet, with and without the deep sweep's triggers, and their targeted plans over the heads in `build`."""
    from engine.pipeline.spec_load import load_default_spec

    spec = load_default_spec()
    with tempfile.TemporaryDirectory(prefix="ams-sweep-plan-") as scratch:
        facts = minimal_facts(spec, Path(scratch) / "facts.json")
        font_path = build / "Senior-Regular.otf"
        trigger_runes, _unconfined = deep_sweep.sweep_triggers(spec)
        letters = {config: conform.trigger_letters(spec, runes) for config, runes in trigger_runes.items()}
        failed = False
        for max_length, given, driver, memo in ((4, None, "conform", None), (5, letters, "deep", 7_340_032)):
            started = time.perf_counter()
            found = plan_units(
                spec, facts, font_path, max_length, given, driver=driver, jobs=4, memo_windows=memo
            )
            print(
                f"exhaustive plan at {max_length} ({driver}): {len(found)} differences, {time.perf_counter() - started:.1f}s"
            )
            for difference in found:
                print(f"DIFFERENCE: {difference}")
            failed = failed or bool(found)
        started = time.perf_counter()
        differences, plan = targeted_plan(spec, facts, font_path, build, unit_texts)
        print(
            f"targeted plan: {len(plan['units'])} units, {sum(unit['texts'] for unit in plan['units'])} texts, {len(differences)} differences, {time.perf_counter() - started:.1f}s"
        )
        print(json.dumps(plan["targeted"]))
        for difference in differences:
            print(f"DIFFERENCE: {difference}")
        return 1 if failed or differences else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Compare ams-sweep sweep-run with the Python sweep drivers.")
    commands = parser.add_subparsers(dest="command", required=True)
    live = commands.add_parser("live-conform", help="gate:conform's sweep over a build, by both drivers")
    live.add_argument("--build", type=Path, required=True)
    live.add_argument("--jobs", type=int, default=4)
    live.add_argument("--max-length", type=int, default=conform.SWEEP_MAX_LENGTH)
    live.add_argument(
        "--stamp-root",
        type=Path,
        default=None,
        help="the checkout whose sources the tables' stamp is held to, when another checkout made the build",
    )
    planned = commands.add_parser(
        "live-plan", help="both drivers' plans over the live alphabet and a build's heads"
    )
    planned.add_argument("--build", type=Path, required=True)
    planned.add_argument("--unit-texts", type=int, default=deep_sweep.TARGETED_UNIT_TEXTS)
    args = parser.parse_args(argv)
    sweep_binary.ensure_built()
    if args.command == "live-conform":
        return _live_conform(args.build, args.jobs, args.max_length, args.stamp_root)
    return _live_plan(args.build, args.unit_texts)


if __name__ == "__main__":
    raise SystemExit(main())
