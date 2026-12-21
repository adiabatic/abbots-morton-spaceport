"""Hold the build's intent as the build crate computes it (`engine/build-rs/src/readback_intent/senior.rs`, from a read-back request's `intent_sources`, `readback_exec.IntentSources`) to the Python it stands beside, `font_intent.senior` over what `font_intent.load_sources` reads: over the same glyph records, glyph files, glyph-name map and rune code points, the two give the same advances, cmap and GDEF glyph classes, each mapping in the same order, or the same refusal in the same words; and read-back answers the same summary for a font whichever of the two its request carries.

`compare` runs one comparison (`Sources` over a `Subject`, the font and plan the read-backs read) and returns what differs, nothing when the two agree. Every binary it runs, it runs through `watched`, which kills the binary itself once it has run `WATCH_SECONDS` or holds more than `WATCH_RESIDENT_LIMIT` resident. `live_subject` makes the live build's comparison: it runs the glyph chain as `run_build._run_glyph_chain` runs it, over the tables of a build directory, which it only reads, compiling Regular and Bold and writing `behavior_classes.json` under a directory of its own, and gives the chain's records and the fonts and plan it made. `mini_subjects` builds the pipeline's mini fixture as `engine/test_mini_fonts.py` builds it: the fonts of runes alone, dispatched and undispatched, and the whole Senior over the mini's runes. `untouched` holds two checkouts' table-reuse inputs equal (`run_build.table_driver_digest`, `run_build.memo_structure_stamp`).

`uv run python -m engine.tools.intent_parity --build <dir> --out <dir> [--mini] [--before <checkout>]` runs the live comparison over a build directory, a copy of `engine/out/build` (it reads the tables there and writes only under `--out`), with the rune files, glyph files and glyph-name map of this checkout, then with `--mini` the mini fixture's, then with `--before` the two stamps against that checkout's. It also compares the Regular and Bold the chain compiled with the build directory's, byte for byte. It prints one line a comparison, each difference under it, and exits 1 when any differs, a font the build directory lacks among them. `engine/test_intent_parity.py` runs the comparisons over the glyph stores of `engine/test_font_intent.py`, a hand-made store for each refusal, and the mini fixture's fonts, and names the cases on which the crate follows the compile and the Python does not (`DEPARTURES`), on which the two are not held equal.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from engine.pipeline import (
    build_exec,
    compile_exec,
    conform,
    emit_exec,
    emit_gpos,
    emit_gsub,
    fixtures,
    font_intent,
    glyph_chain_exec,
    kernel_exec,
    readback_exec,
    run_build,
    spec_load,
)
from engine.pipeline import table as table_module
from engine.pipeline.model import GlyphRecord, ResolvedSpec, VariationSelector
from engine.tools import peak_rss

REPO_ROOT = Path(__file__).resolve().parents[2]
# How long one watched read-back may run, and the most it may hold resident, before `watched` kills it. A read-back of the shipped font takes under a second at about a quarter of a gigabyte.
WATCH_SECONDS = 120.0
WATCH_RESIDENT_LIMIT = 1_000_000_000
WATCH_INTERVAL = 0.02
# The mini fixture's configurations, and the alphabet whose settlement lookup is too small to dispatch, as `engine/test_mini_fonts.py` builds them.
MINI_CONFIGS = ("default", "ss03")
UNDISPATCHED_ALPHABET = ("qsTea", "qsOy", "qsTea_qsOy")
INTENT_MAPS = ("advances", "glyph_classes")


@dataclass(frozen=True)
class Subject:
    """What a read-back reads beside the intent: the compiled font, the plan's bytes, Bold, the variation sequences, and the coverage check's sidecar and runes."""

    font: Path
    plan: bytes
    bold: Path | None = None
    variation_sequences: Mapping[int, Mapping[int, str]] | None = None
    coverage: tuple[str, Iterable[str]] | None = None


@dataclass(frozen=True)
class Sources:
    """What both sides compute an intent from: the glyph records, each modeled rune's code point, and the checkout whose glyph-name map, and with `whole` whose glyph files, they read."""

    records: tuple[GlyphRecord, ...]
    rune_codepoints: Mapping[str, int | None]
    root: Path
    whole: bool

    def crate(self) -> readback_exec.IntentSources:
        return readback_exec.intent_sources(
            self.records, self.rune_codepoints, whole=self.whole, root=self.root
        )

    def python(self) -> font_intent.FontIntent:
        """The Python's intent. Raises `font_intent.FontSourceError` for what it refuses."""
        sources = font_intent.load_sources(self.root) if self.whole else None
        return font_intent.senior(self.records, sources, self.rune_codepoints, root=self.root)


class Watched(build_exec.RunError):
    """`watched` killed the binary: it ran too long or held too much."""


def watched(
    request: Mapping[str, Any],
    *,
    seconds: float = WATCH_SECONDS,
    most_bytes: int = WATCH_RESIDENT_LIMIT,
) -> readback_exec.Answer:
    """Run `ams-build readback` over `request` and decode its answer, as `readback_exec.run` does, with the binary killed once it has run `seconds` or holds more than `most_bytes` resident. Raises `readback_exec.ReadbackRunError` for a refusal, `Watched` for a binary it killed, and `build_exec.RunError` for any other failure."""
    build_exec.ensure_built()
    with tempfile.TemporaryDirectory(prefix="ams-intent-parity-") as scratch:
        path = Path(scratch) / "request.json"
        path.write_text(json.dumps(request) + "\n")
        process = build_exec.spawn(["readback", str(path)], stdin=subprocess.DEVNULL)
        killed: list[str] = []
        done = threading.Event()

        def watch() -> None:
            deadline = time.monotonic() + seconds
            while not done.wait(WATCH_INTERVAL):
                held = peak_rss.resident_bytes(process.pid) or 0
                if held > most_bytes:
                    killed.append(f"it held {held} bytes resident, past {most_bytes}")
                elif time.monotonic() > deadline:
                    killed.append(f"it ran past {seconds} seconds")
                else:
                    continue
                process.kill()
                return

        watcher = threading.Thread(target=watch, daemon=True)
        watcher.start()
        try:
            stdout, stderr = process.communicate()
        except BaseException:
            process.kill()
            process.wait()
            raise
        finally:
            done.set()
            watcher.join()
        peaks = peak_rss.ReapedPeaks(None, None)
    if killed:
        raise Watched(f"the watchdog killed read-back: {killed[0]}")
    errors = stderr.decode(errors="replace").strip()
    if process.returncode == 1:
        raise readback_exec.ReadbackRunError(errors.removeprefix("ams-build: "))
    if process.returncode != 0:
        raise build_exec.RunError(f"the build binary exited {process.returncode} on readback: {errors}")
    return readback_exec.answer_to(request, readback_exec.decode(stdout, peaks))


def read_back(
    subject: Subject,
    scratch: Path,
    *,
    intent: font_intent.FontIntent | None = None,
    intent_sources: readback_exec.IntentSources | None = None,
) -> readback_exec.Answer:
    """One watched read-back of `subject` against `intent`, or against the intent the crate computes from `intent_sources`, its plan written under `scratch`."""
    scratch.mkdir(parents=True, exist_ok=True)
    plan = scratch / "plan.json"
    plan.write_bytes(subject.plan)
    return watched(
        readback_exec.request_document(
            subject.font,
            plan,
            bold=subject.bold,
            variation_sequences=subject.variation_sequences,
            coverage=subject.coverage,
            intent=intent,
            intent_sources=intent_sources,
        )
    )


def map_differences(name: str, python: Mapping[str, int], crate: Mapping[str, int]) -> list[str]:
    """How two of an intent's mappings differ, entries and order: at most five lines of each kind and a count of the rest."""
    lines = [f"{name}: the crate lacks {key}" for key in python if key not in crate]
    lines += [f"{name}: the crate adds {key}" for key in crate if key not in python]
    lines += [
        f"{name}: {key} is {python[key]} in Python and {crate[key]} in the crate"
        for key in python
        if key in crate and python[key] != crate[key]
    ]
    if not lines and list(python) != list(crate):
        at = next(index for index, (one, other) in enumerate(zip(python, crate)) if one != other)
        lines.append(
            f"{name}: the order differs from entry {at}, {list(python)[at]} in Python and {list(crate)[at]} in the crate"
        )
    return lines[:5] + ([f"{name}: … and {len(lines) - 5} more"] if len(lines) > 5 else [])


def intent_differences(python: Mapping[str, Any], crate: Mapping[str, Any]) -> list[str]:
    """How two intents in `FontIntent.document`'s form differ: the advances and the glyph classes entry for entry in their order, and the cmap's pairs."""
    lines: list[str] = []
    for name in INTENT_MAPS:
        lines += map_differences(name, python[name], crate[name])
    if python["cmap"] != crate["cmap"]:
        ours, theirs = ({code: glyph for code, glyph in side["cmap"]} for side in (python, crate))
        differing = sorted(code for code in ours.keys() | theirs.keys() if ours.get(code) != theirs.get(code))
        shown = ", ".join(
            f"U+{code:04X} {ours.get(code)} in Python and {theirs.get(code)} in the crate"
            for code in differing[:5]
        )
        lines.append(
            f"cmap: {len(differing)} code point(s) differ: {shown}"
            if differing
            else "cmap: the pairs' order differs"
        )
    return lines


@dataclass(frozen=True)
class Compared:
    """One comparison's outcome: what differs, nothing when the two sides agree, and what they agreed on, for the line that reports it: the refusal both gave, or the intent's counts and whether the read-back passed."""

    differences: tuple[str, ...]
    agreed: str


def compare(sources: Sources, subject: Subject, scratch: Path, *, commit: str | None = None) -> Compared:
    """Compare the two sides over `sources`, reading `subject` back under `scratch`. Where the Python refuses the sources, the crate's read-back refuses its request in the same words, and where the crate refuses the intent itself, as it refuses an advance past 16 bits, it refuses the Python's in the same words. Otherwise the crate's computed intent is the Python's, its mappings in the Python's order; the summary of a read-back that carries the sources is byte for byte the summary of one that carries the Python's intent; and the `[t] readback` tokens `run_build.readback_tokens` writes for `commit` from the two reports are equal."""
    try:
        python: font_intent.FontIntent | str = sources.python()
    except font_intent.FontSourceError as refused:
        python = str(refused)
    try:
        computed: readback_exec.Answer | str = read_back(
            subject, scratch / "sources", intent_sources=sources.crate()
        )
    except readback_exec.ReadbackRunError as refused:
        computed = str(refused)
    if isinstance(python, str) or isinstance(computed, str):
        if python == computed:
            return Compared((), f"both refuse: {python}")
        if not isinstance(python, str):
            # The crate reads the intent it computed as it reads a given one, so an intent, a font or a plan it refuses, it refuses with either field.
            try:
                read_back(subject, scratch / "intent", intent=python)
            except readback_exec.ReadbackRunError as refused:
                if str(refused) == computed:
                    return Compared((), f"both requests are refused: {computed}")
        ours = f"refuses: {python}" if isinstance(python, str) else "computes an intent"
        theirs = f"refuses: {computed}" if isinstance(computed, str) else "computes an intent"
        return Compared((f"Python {ours}; the crate {theirs}",), "")
    document = python.document()
    differences = (
        ["the crate answered no intent"]
        if computed.intent is None
        else intent_differences(document, computed.intent)
    )
    given = read_back(subject, scratch / "intent", intent=python)
    if given.summary != computed.summary:
        differences.append("the summaries differ between a request with the intent and one with its sources")
    if given.coverage != computed.coverage:
        differences.append("the coverage messages differ between the two requests")
    tokens = [run_build.readback_tokens(answer.report, commit) for answer in (given, computed)]
    if tokens[0] != tokens[1]:
        differences.append(f"the readback tokens differ: {tokens[0]!r} and {tokens[1]!r}")
    agreed = (
        f"{len(document['advances'])} advances, {len(document['cmap'])} code points, {len(document['glyph_classes'])} glyph classes; "
        f"read-back {'passes' if given.report.get('pass') else 'does not pass'} with {given.report.get('divergence_count')} divergence(s), "
        f"{given.report.get('checked', {}).get('intent_divergences')} of the intent's; tokens {tokens[0]!r}"
    )
    return Compared(tuple(differences), agreed)


def head_stamp(build: Path, config: str = "default") -> str:
    """The stamp `config`'s windows head under `build` carries, which every head of one build carries."""
    stamp, _decision = table_module.read_windows_head(Path(build), config, cells_only=True)
    return stamp


def live_subject(spec: ResolvedSpec, build: Path, out: Path) -> tuple[Sources, Subject]:
    """The live build's comparison: the glyph chain run over the tables under `build`, read only, as `run_build._run_glyph_chain` runs it, with its emission and its compile of Regular and Bold, which it writes with `behavior_classes.json` and the `.fea` sidecar under `out`; the records it minted in the order the build hands them to `font_intent.senior`, with the glyph files of this checkout; and the fonts, the plan, the variation sequences and the sidecar a build's read-back reads. Raises what the chain's refusals raise."""
    out.mkdir(parents=True, exist_ok=True)
    font, bold = out / "Senior-Regular.otf", out / run_build.BOLD_FONT
    emit = emit_exec.emit_field(
        None,
        outputs={"behavior_classes": str(out / run_build.BEHAVIOR_CLASSES_JSON)},
        answered=(),
        contexts=False,
    )
    ran = run_build.crate_glyph_chain(
        spec,
        build,
        list(conform.SETTLEMENT_CONFIGS),
        head_stamp(build),
        answered=glyph_chain_exec.ANSWERABLE,
        emit=emit,
        compile=compile_exec.chain_field(font, bold, out / run_build.FEA_FILE),
        piped=("plan",),
    )
    chain, emission, compiled = ran.chain, ran.emission, ran.compiled
    assert emission is not None and compiled is not None
    emit_exec.raise_refusal(emission)
    compile_exec.raise_refusal(compiled)
    groups = chain.glyphs
    records = {
        **groups["cells"],
        **groups["bare"],
        **groups["copies"],
        **groups["cosmetic"],
        **groups["variation"],
        **groups["dots"],
    }
    sources = Sources(
        tuple(records.values()),
        {name: rune.codepoint for name, rune in spec.runes.items()},
        REPO_ROOT,
        whole=True,
    )
    subject = Subject(
        font,
        emission.piped["plan"],
        bold,
        chain.variation_sequences,
        (chain.texts["glyph_facts"], tuple(spec.runes)),
    )
    return sources, subject


def _mini_runes_alone(spec: ResolvedSpec, directory: Path) -> tuple[Sources, Subject]:
    """`spec` compiled as `engine/test_mini_fonts.py`'s `_compiled` compiles it: a font of runes alone, under `directory`."""
    tables: dict[str, tuple] = {
        config: kernel_exec.build_tables(spec, conform.features_for_config(config)) for config in MINI_CONFIGS
    }
    cell_glyphs = run_build.mint_cell_glyphs(spec, tables)
    bare, copies, ss10_copies = run_build.mint_raw_glyphs(spec)
    dots = run_build.namer_dot_glyphs()
    curs_glyphs = {**cell_glyphs, **bare, **copies}
    gsub_plan = emit_gsub.emit_gsub(spec, tables, glyphs={**cell_glyphs, **bare}, ss10_copies=ss10_copies)
    gpos_fea = emit_gpos.emit_gpos(curs_glyphs, spec=spec)
    glyphs = {**curs_glyphs, **dots}
    font = compile_exec.build_font(glyphs, gsub_plan.fea_text + "\n" + gpos_fea, directory / "Senior.otf")
    plan = readback_exec.plan_text(gsub_plan, emit_gpos.cursive_registrations(curs_glyphs, spec=spec), None)
    sources = Sources(
        tuple(glyphs.values()),
        {name: rune.codepoint for name, rune in spec.runes.items()},
        REPO_ROOT,
        whole=False,
    )
    return sources, Subject(font, plan.encode())


def _mini_whole(directory: Path) -> tuple[Sources, Subject]:
    """The mini fixture with a variation sequence that selects ·Tea's half stance, compiled as a build compiles the shipped font, with this checkout's glyph files and Bold beside Regular, under `directory`."""
    base = fixtures.mini_spec()
    selector = VariationSelector(fonts=("senior",), runes={"qsTea": "half"})
    spec = dataclasses.replace(
        base, registry=dataclasses.replace(base.registry, variation_sequences={0xFE01: selector})
    )
    tables: dict[str, tuple] = {
        config: kernel_exec.build_tables(spec, conform.features_for_config(config)) for config in MINI_CONFIGS
    }
    cell_glyphs = run_build.mint_cell_glyphs(spec, tables)
    bare, copies, ss10_copies = run_build.mint_raw_glyphs(spec)
    variation = fixtures.mint_variation_glyphs(spec, cell_glyphs)
    dots = run_build.namer_dot_glyphs()
    curs_glyphs = {**cell_glyphs, **bare, **copies}
    gsub_plan = emit_gsub.emit_gsub(
        spec,
        tables,
        glyphs={**cell_glyphs, **bare, **variation.glyphs},
        ss10_copies=ss10_copies,
        namer_midword=fixtures.midword_glyphs(font_intent.load_sources()),
    )
    glyphs = {**curs_glyphs, **variation.glyphs, **dots}
    font = compile_exec.build_font(
        glyphs,
        gsub_plan.fea_text + "\n" + emit_gpos.emit_gpos(curs_glyphs, spec=spec),
        directory / "Senior-Regular.otf",
        glyph_files=compile_exec.font_data()[0],
        variation_sequences=variation.sequences,
        bold_path=directory / "Senior-Bold.otf",
    )
    plan = readback_exec.plan_text(gsub_plan, emit_gpos.cursive_registrations(curs_glyphs, spec=spec), None)
    sources = Sources(
        tuple(glyphs.values()),
        {name: rune.codepoint for name, rune in spec.runes.items()},
        REPO_ROOT,
        whole=True,
    )
    subject = Subject(font, plan.encode(), directory / "Senior-Bold.otf", variation.sequences)
    return sources, subject


def mini_subjects(directory: Path) -> dict[str, tuple[Sources, Subject]]:
    """The mini fixture's comparisons, each built under its own directory of `directory`: `runes-alone`, the mini fixture's font of runes alone; `undispatched`, the same narrowed to `UNDISPATCHED_ALPHABET`; and `whole`, the mini's runes compiled with this checkout's glyph files as the shipped font is."""
    return {
        "runes-alone": _mini_runes_alone(fixtures.mini_spec(), directory / "runes-alone"),
        "undispatched": _mini_runes_alone(
            spec_load.narrowed(fixtures.mini_spec(), UNDISPATCHED_ALPHABET),
            directory / "undispatched",
        ),
        "whole": _mini_whole(directory / "whole"),
    }


def untouched(spec: ResolvedSpec, before: Path, root: Path = REPO_ROOT) -> list[str]:
    """What moved between the checkout `before` and `root` of the two inputs of the table-reuse key the build's code decides: `run_build.table_driver_digest` and `run_build.memo_structure_stamp` over `spec`. Nothing when both stand."""
    moved = []
    for name, value in (
        ("table_driver_digest", run_build.table_driver_digest),
        (
            "memo_structure_stamp",
            lambda checkout: run_build.memo_structure_stamp(spec, checkout),
        ),
    ):
        was, now = value(before), value(root)
        if was != now:
            moved.append(f"{name} moved from {was} to {now}")
    return moved


def _report(label: str, compared: Compared) -> bool:
    print(f"{label}: {'equal' if not compared.differences else 'DIFFER'}; {compared.agreed}".rstrip("; "))
    for line in compared.differences:
        print(f"  {line}")
    return bool(compared.differences)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m engine.tools.intent_parity", description=__doc__)
    parser.add_argument(
        "--build",
        type=Path,
        required=True,
        help="a copy of engine/out/build, read only",
    )
    parser.add_argument(
        "--out",
        type=Path,
        required=True,
        help="where the fonts and the plans are written",
    )
    parser.add_argument("--mini", action="store_true", help="compare over the mini fixture's fonts too")
    parser.add_argument(
        "--before",
        type=Path,
        help="a checkout whose table-reuse inputs this one's are held to",
    )
    options = parser.parse_args(argv)
    spec = spec_load.load_default_spec()
    out = options.out.resolve()
    build_exec.ensure_built()
    commit = run_build.head_commit()
    sources, subject = live_subject(spec, options.build.resolve(), out / "live")
    failed = _report("live", compare(sources, subject, out / "live", commit=commit))
    for name in ("Senior-Regular.otf", run_build.BOLD_FONT):
        made, held = out / "live" / name, options.build / name
        same = held.is_file() and made.read_bytes() == held.read_bytes()
        failed |= not same
        print(
            f"live {name}: the chain's compile is {'byte for byte' if same else 'NOT'} the build directory's"
        )
    if options.mini:
        for label, (mini_sources, mini_subject) in mini_subjects(out / "mini").items():
            compared = compare(mini_sources, mini_subject, out / "mini" / label, commit=commit)
            failed |= _report(f"mini {label}", compared)
    if options.before is not None:
        moved = untouched(spec, options.before.resolve())
        failed |= bool(moved)
        print(f"table-reuse inputs: {'unmoved' if not moved else 'MOVED'}")
        for line in moved:
            print(f"  {line}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
