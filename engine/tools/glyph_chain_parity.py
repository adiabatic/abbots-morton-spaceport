"""Hold `ams-build glyph-chain` (`engine/build-rs/src/glyph_chain.rs`, run through `engine/tools/glyph_chain_exec.py`) equal to the Python stages it ports, the first half of `run_build._run_glyph_chain`: the minting (`run_build.mint_cell_glyphs`, `mint_raw_glyphs`, `mint_cosmetic_glyphs`, `mint_variation_glyphs` and the namer dot's pair), the kern stage (`kern.resolve`, `kern.kern_tsv`, `kern.classes_document`), the defect gates (`defects.run_gates` with every kerned break at its kerned offset, and `run_build._defect_summary_fields`) and the glyph-facts document (`glyph_facts.document`).

`python_chain` and `crate_chain` run each over one build directory's tables and return a `Chain`: every minted glyph record by group and cell, the letters' ss10 copies and each copy's source cell, the cosmetic substitutions and each cosmetic copy's source cell, the variation sequences (each compared in its order, which emission reads), the texts of `kern.tsv`, `kern-classes.json`, the glyph-facts sidecar and the summary fields, each gate's findings in report order, the kern stage's resolution as `resolve-kern` answers it, or the kern stage's refusal by type and message. `differences` names where two chains differ, record by record and field by field.

`engine/test_glyph_chain_parity.py` runs the comparison over kernel builds of the pipeline's mini fixture. The engine suite reads no live artifact (`engine/conftest.py`), so the comparison over the build is this module's command: `uv run python -m engine.tools.glyph_chain_parity [--build <dir>]` reads the tables `run_build` left under the build directory (`engine/out/build` by default), runs both chains, compares them, and holds the crate's files to the build's own: `kern.tsv` and `kern-classes.json` byte for byte, the defect fields of `pipeline_summary.json` and the fields beside them the chain decides as `json.dumps` writes them, and the glyph-facts sidecar. It prints the record counts, the files' sizes, each side's stage timings and the crate's resident peak, and exits 1 on any difference.

This module and the test are the parity harness of the glyph chain's port, which its cutover deletes.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from engine.pipeline import (
    conform,
    defects,
    glyph_facts,
    kern,
    kernel_exec,
    kernel_io,
    run_build,
    spec_load,
)
from engine.pipeline import table as table_module
from engine.pipeline.model import CellId, GlyphRecord, ResolvedSpec, is_kern_glyph_cell
from engine.tools import build_exec, glyph_chain_exec
from engine.tools.peak_rss import format_gb, reap_peaks_bytes

SUMMARY_DEFECT_KEYS = ("defect_errors", "defect_flags", "unused_records", "waiting_on_absent_family", "notes")


@dataclass
class Chain:
    """What one implementation made of one build, as the module docstring says; `refusal` is `(type name, message)` for a kern stage that refused, with everything else empty. `seconds` holds each stage's wall time."""

    glyphs: dict[str, dict[CellId, GlyphRecord]] = field(default_factory=dict)
    ss10_copies: dict[str, str] = field(default_factory=dict)
    ss10_sources: dict[str, CellId] = field(default_factory=dict)
    cosmetic_sources: dict[str, CellId] = field(default_factory=dict)
    cosmetic_substitutions: dict[str, dict[str, str]] = field(default_factory=dict)
    variation_sequences: dict[int, dict[int, str]] = field(default_factory=dict)
    kern_tsv: str = ""
    kern_classes: str = ""
    glyph_facts: str = ""
    summary: str = ""
    findings: dict[str, tuple] = field(default_factory=dict)
    resolution: object = None
    refusal: tuple[str, str] | None = None
    seconds: dict[str, float] = field(default_factory=dict)
    stderr: str = ""
    peak_rss: int | None = None


def _refusal(error: Exception) -> tuple[str, str]:
    return (type(error).__name__, str(error))


def read_tables(
    out_dir: Path, configs: Sequence[str], joins: Mapping[str, Path] | None = None
) -> tuple[str, dict[str, tuple]]:
    """Each configuration's decision table, read from its head file through its windows head (`table.read_windows_head`), and its join table, the build's or the one `joins` names for it, as `run_build.build_tables` hands them to the glyph chain, beside the stamp every head carries."""
    named = joins or {}
    tables: dict[str, tuple] = {}
    stamps = set()
    for config in configs:
        stamp, decision = table_module.read_windows_head(out_dir, config)
        stamps.add(stamp)
        tables[config] = (
            decision,
            table_module.read_join_tsv(named.get(config, out_dir / f"joins-{config}.tsv")),
        )
    if len(stamps) != 1:
        raise ValueError(f"the heads under {out_dir} carry the stamps {sorted(stamps)}, not one")
    return stamps.pop(), tables


def python_chain(
    spec: ResolvedSpec,
    tables: Mapping[str, tuple],
    allow: Collection[str],
    namer_dots: Mapping[CellId, GlyphRecord],
) -> Chain:
    """The Python stages over `tables`, as `run_build._run_glyph_chain` runs them."""
    chain = Chain()
    start = time.perf_counter()
    cell_glyphs = run_build.mint_cell_glyphs(spec, tables)
    bare, copies, ss10_copies = run_build.mint_raw_glyphs(spec)
    cosmetic, substitutions = run_build.mint_cosmetic_glyphs(spec, cell_glyphs)
    variation = run_build.mint_variation_glyphs(spec, cell_glyphs)
    chain.seconds["glyph_minting"] = time.perf_counter() - start
    start = time.perf_counter()
    try:
        resolution = kern.resolve(spec, tables, cell_glyphs, ss10_copies)
    except (kern.KernError, kern.KernInternalError) as error:
        chain.refusal = _refusal(error)
        return chain
    chain.kern_tsv = kern.kern_tsv(resolution)
    chain.kern_classes = json.dumps(kern.classes_document(resolution, cell_glyphs), indent=1) + "\n"
    chain.seconds["kern"] = time.perf_counter() - start
    sources, realized, inputs = kern._crate_inputs(spec, tables, cell_glyphs, ss10_copies)
    answer, _peaks = kernel_exec._kern_output("resolve-kern", spec, *inputs, cargo=True)
    chain.resolution = json.loads(answer)
    start = time.perf_counter()
    report = defects.run_gates(
        spec,
        tables,
        cell_glyphs,
        allow=frozenset(allow),
        kern=resolution.member_values(),
        extra_records=resolution.realized,
    )
    chain.seconds["defect_gates"] = time.perf_counter() - start
    start = time.perf_counter()
    facts = glyph_facts.document(
        spec,
        cell_glyphs,
        {**bare, **copies, **cosmetic},
        variation.glyphs,
        (dot.name for dot in namer_dots.values()),
    )
    chain.glyph_facts = json.dumps(facts, indent=1, sort_keys=True) + "\n"
    chain.seconds["glyph_facts"] = time.perf_counter() - start
    every = {**cell_glyphs, **bare, **copies, **cosmetic, **variation.glyphs, **namer_dots}
    summary = {
        "configs": list(tables),
        "rules_per_config": {config: len(decision.rules) for config, (decision, _joins) in tables.items()},
        "settled_cell_glyphs": len(cell_glyphs),
        "total_glyphs": len(every),
        "kern_facing_pairs": len(resolution.pairs),
        **run_build._defect_summary_fields(report),
        "variation_sequences": list(variation.report),
    }
    chain.summary = json.dumps(summary, indent=2) + "\n"
    chain.glyphs = {
        "cells": dict(cell_glyphs),
        "bare": bare,
        "copies": copies,
        "cosmetic": cosmetic,
        "variation": variation.glyphs,
        "dots": dict(namer_dots),
        "realized": {cell: record for cell, record in realized.items() if not is_kern_glyph_cell(cell)},
    }
    chain.ss10_copies = ss10_copies
    chain.ss10_sources = dict(sources)
    chain.cosmetic_sources = dict(resolution.cosmetic_sources)
    chain.cosmetic_substitutions = substitutions
    chain.variation_sequences = variation.sequences
    chain.findings = {
        "errors": tuple(report.errors),
        "flags": tuple(report.flags),
        "blessed": tuple(report.blessed),
        "unused_records": tuple(report.unused_records),
        "waiting_on_absent_family": tuple(report.waiting_on_absent_family),
    }
    return chain


def _run_measured(arguments: Sequence[str]) -> tuple[subprocess.CompletedProcess[bytes], int | None]:
    """Run the build binary to completion as `build_exec.invoke` does, draining its pipes on threads and reaping it with its resident peak (`peak_rss.reap_peaks_bytes`)."""
    process = build_exec.spawn(arguments, stdin=subprocess.DEVNULL)
    drained: dict[str, bytes] = {}

    def drain(name: str, stream) -> None:
        drained[name] = stream.read()

    threads = [
        threading.Thread(target=drain, args=(name, stream))
        for name, stream in (("stdout", process.stdout), ("stderr", process.stderr))
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    peaks = reap_peaks_bytes(process)
    returncode = process.returncode if process.returncode is not None else 0
    return (
        subprocess.CompletedProcess(list(arguments), returncode, drained["stdout"], drained["stderr"]),
        peaks.resident,
    )


def crate_chain(
    spec: ResolvedSpec,
    out_dir: Path,
    configs: Sequence[str],
    inputs: str,
    allow: Collection[str],
    namer_dots: Mapping[CellId, GlyphRecord],
    scratch: Path,
    *,
    joins: Mapping[str, Path] | None = None,
    measure: bool = False,
) -> Chain:
    """`ams-build glyph-chain` over the same tables, `kern.tsv` and the summary written under `scratch` and `kern-classes.json` and the glyph-facts sidecar answered, as a build asks for them. With `measure`, the binary is spawned here so its resident peak can be read (`_run_measured`) and its stage timings are kept."""
    chain = Chain()
    scratch.mkdir(parents=True, exist_ok=True)
    outputs = glyph_chain_exec.Outputs(kern_tsv=scratch / "kern.tsv", summary=scratch / "summary.json")
    request = glyph_chain_exec.request_document(
        spec,
        out_dir,
        configs,
        inputs,
        namer_dots=namer_dots,
        allow=allow,
        outputs=outputs,
        answered=glyph_chain_exec.ANSWERABLE,
        joins=joins,
    )
    try:
        if measure:
            build_exec.ensure_built()
            dump = scratch / "spec.json"
            kernel_io.write_spec(spec, dump)
            request_path = scratch / "request.json"
            request_path.write_text(json.dumps(request) + "\n")
            start = time.perf_counter()
            finished, chain.peak_rss = _run_measured(
                ["glyph-chain", str(dump), str(request_path), "--timings"]
            )
            chain.seconds["wall"] = time.perf_counter() - start
            if finished.returncode != 0:
                raise glyph_chain_exec.GlyphChainError(finished.stderr.decode(errors="replace").strip())
            answer = glyph_chain_exec.decode(finished.stdout)
            chain.stderr = finished.stderr.decode()
        else:
            answer, chain.stderr = glyph_chain_exec.run(spec, request)
    except (kern.KernError, kern.KernInternalError) as error:
        chain.refusal = _refusal(error)
        return chain
    chain.glyphs = answer.glyphs
    chain.ss10_copies = answer.ss10_copies
    chain.ss10_sources = answer.ss10_sources
    chain.cosmetic_sources = answer.cosmetic_sources
    chain.cosmetic_substitutions = answer.cosmetic_substitutions
    chain.variation_sequences = answer.variation_sequences
    chain.kern_tsv = outputs.kern_tsv.read_text() if outputs.kern_tsv else ""
    chain.kern_classes = answer.texts["kern_classes"]
    chain.glyph_facts = answer.texts["glyph_facts"]
    chain.summary = outputs.summary.read_text() if outputs.summary else ""
    if json.loads(chain.summary) != answer.summary:
        raise glyph_chain_exec.GlyphChainAnswerError("the summary file is not the answer's summary")
    chain.findings = {
        "errors": answer.errors,
        "flags": answer.flags,
        "blessed": answer.blessed,
        "unused_records": answer.unused_records,
        "waiting_on_absent_family": answer.waiting_on_absent_family,
    }
    chain.resolution = answer.resolution
    return chain


def _first_line_difference(name: str, left: str, right: str) -> str | None:
    if left == right:
        return None
    a, b = left.splitlines(keepends=True), right.splitlines(keepends=True)
    for number, (one, other) in enumerate(zip(a, b), start=1):
        if one != other:
            return f"{name}: line {number} differs: python {one!r:.200} crate {other!r:.200}"
    return f"{name}: python has {len(a)} lines ({len(left)} bytes), the crate {len(b)} ({len(right)} bytes)"


def _ordered(value: object) -> object:
    """`value` with every mapping in it as the list of its items, so two mappings compare equal only in the same order."""
    if isinstance(value, dict):
        return [(key, _ordered(item)) for key, item in value.items()]
    return value


def differences(python: Chain, crate: Chain) -> list[str]:
    """Where the two chains differ, one line each: the refusal, each glyph group's cells in order and each record's fields, the copies, substitutions and sequences, each text by its first differing line, each gate's findings by position, and the resolution."""
    found: list[str] = []
    if python.refusal != crate.refusal:
        found.append(f"refusal: python {python.refusal!r} crate {crate.refusal!r}")
    if python.refusal is not None or crate.refusal is not None:
        return found
    for group in glyph_chain_exec.GLYPH_GROUPS:
        ours, theirs = python.glyphs.get(group, {}), crate.glyphs.get(group, {})
        if list(ours) != list(theirs):
            missing = [cell for cell in ours if cell not in theirs][:3]
            extra = [cell for cell in theirs if cell not in ours][:3]
            found.append(
                f"glyphs.{group}: python {len(ours)} cells, crate {len(theirs)}; the order differs or python alone has {missing} and the crate alone {extra}"
            )
            continue
        for cell, record in ours.items():
            other = theirs[cell]
            for name in glyph_chain_exec.RECORD_KEYS:
                if getattr(record, name) != getattr(other, name):
                    found.append(
                        f"glyphs.{group}[{cell}].{name}: python {getattr(record, name)!r} crate {getattr(other, name)!r}"
                    )
    for name in (
        "ss10_copies",
        "ss10_sources",
        "cosmetic_substitutions",
        "cosmetic_sources",
        "variation_sequences",
    ):
        if _ordered(getattr(python, name)) != _ordered(getattr(crate, name)):
            found.append(f"{name}: python {getattr(python, name)!r:.300} crate {getattr(crate, name)!r:.300}")
    for name in ("kern_tsv", "kern_classes", "glyph_facts", "summary"):
        line = _first_line_difference(name, getattr(python, name), getattr(crate, name))
        if line is not None:
            found.append(line)
    for name, ours in python.findings.items():
        theirs = crate.findings.get(name, ())
        if ours != theirs:
            at = next(
                (i for i, (a, b) in enumerate(zip(ours, theirs)) if a != b), min(len(ours), len(theirs))
            )
            found.append(
                f"defects.{name}: python {len(ours)} crate {len(theirs)}, first difference at {at}: python {ours[at:at + 1]!r:.300} crate {theirs[at:at + 1]!r:.300}"
            )
    if python.resolution != crate.resolution:
        found.append("resolution: the crate's resolution is not the one resolve-kern answers")
    return found


def counts(chain: Chain) -> str:
    """The records of each group, and each text's size."""
    groups = ", ".join(
        f"{group} {len(chain.glyphs.get(group, {}))}" for group in glyph_chain_exec.GLYPH_GROUPS
    )
    sizes = ", ".join(
        f"{name} {len(getattr(chain, name).encode())} B"
        for name in ("kern_tsv", "kern_classes", "glyph_facts", "summary")
    )
    findings = ", ".join(f"{name} {len(items)}" for name, items in chain.findings.items())
    return f"records: {groups}\nsizes: {sizes}\nfindings: {findings}"


def build_files_differences(build: Path, crate: Chain) -> list[str]:
    """Where the crate's files differ from the ones the build wrote under `build`: `kern.tsv`, `kern-classes.json` and the glyph-facts sidecar byte for byte, and the `pipeline_summary.json` fields the chain decides as `json.dumps` writes that file, after checking that it writes the file back as it stands."""
    found: list[str] = []
    for name, ours in (
        (kern.KERN_TSV, crate.kern_tsv),
        (kern.KERN_CLASSES_JSON, crate.kern_classes),
        (glyph_facts.FILE_NAME, crate.glyph_facts),
    ):
        line = _first_line_difference(f"{name} (build, crate)", (build / name).read_text(), ours)
        if line is not None:
            found.append(line)
    raw = (build / "pipeline_summary.json").read_text()
    written = json.loads(raw)
    if json.dumps(written, indent=2) + "\n" != raw:
        found.append("pipeline_summary.json: json.dumps does not write the file back as it stands")
    decided = json.loads(crate.summary)
    kept = {key: written[key] for key in written if key in decided}
    if list(kept) != list(decided):
        found.append(
            f"pipeline_summary.json: the build's fields {list(kept)} are not the crate's {list(decided)}"
        )
    line = _first_line_difference(
        "pipeline_summary.json's fields (build, crate)", json.dumps(kept, indent=2) + "\n", crate.summary
    )
    if line is not None:
        found.append(line)
    return found


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n", 1)[0])
    parser.add_argument(
        "--build", type=Path, default=run_build.OUT_DIR, help="the build directory (default: %(default)s)"
    )
    args = parser.parse_args(argv)
    spec = spec_load.load_default_spec()
    configs = conform.SETTLEMENT_CONFIGS
    inputs, tables = read_tables(args.build, configs)
    allow = defects.read_allow(run_build.CONTACT_ALLOW_YAML)
    namer_dots = run_build.namer_dot_glyphs()
    python = python_chain(spec, tables, allow, namer_dots)
    with tempfile.TemporaryDirectory() as scratch:
        crate = crate_chain(spec, args.build, configs, inputs, allow, namer_dots, Path(scratch), measure=True)
    found = differences(python, crate)
    if crate.refusal is None:
        found += build_files_differences(args.build, crate)
    print(counts(crate))
    print("python: " + ", ".join(f"{name} {seconds:.2f}s" for name, seconds in python.seconds.items()))
    print(
        f"crate: wall {crate.seconds.get('wall', 0.0):.2f}s, resident peak {format_gb(crate.peak_rss or 0)} GB"
    )
    sys.stdout.write("".join(f"  {line}\n" for line in crate.stderr.splitlines()))
    for line in found:
        print(line)
    print("parity: " + ("equal" if not found else f"{len(found)} difference(s)"))
    return 1 if found else 0


if __name__ == "__main__":
    raise SystemExit(main())
