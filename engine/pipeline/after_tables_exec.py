"""Run `ams-build after-tables` (`engine/build-blood/after_tables.blood`, whose opening comment specifies the run, the files, the lines and the answer, and `engine/build-blood/after_request.blood`, whose opening comment specifies the request), everything a build does once its tables are written, in one process of the build binary: the glyph chain with its emission and its compile of Senior Regular and Bold, read-back of the two fonts, and the kern inventory. A `--kern-only` pass and the accept's remake run it (`run_build._run_glyph_chain`), and so does `engine/tools/scratch_build.py`. A whole build makes the same run inside its own process (`run_build_exec`), whose request holds this one's.

`request_document` writes the request: the glyph chain's (`glyph_chain_exec.request_document`) with the build's emission and the compile of the whole Senior, the path of every file the run writes under the build directory, the layout-base leftover it removes, the commit its `[t] readback` line names, the checkout the glyph files lie under, and the kern inventory's section for a run that keeps or writes one. `run` writes it beside the spec's dump (`kernel_exec._spec_dump`) and runs the process to its end (`build_exec.follow`) with this process's settlement modes on its command line and the kernel verbs' allocator environment (`kernel_exec._allocator_environment`, `MallocLargeCache=0` on macOS, without which the process keeps the pages its earlier phases freed, and more of them resident). Its `[phase]`, `[t]` and `[warn]` lines go to `say` as they come; any other line before a failure's message is a failure of its own. Its answer is decoded by `decode_answer`, which refuses anything that comment does not specify.

**What it raises.** A refusal the process answers is the exception its class names (`REFUSALS`, and `kern.KernError` with the authoring errors): an error of the sources, which a build records red with its message (`REFUSED`). Everything else is `AfterTablesRunError`, a failure of the run and of no source, which propagates: an exit other than 0, exit 1 (a request or a file of its own the process cannot use) among them, a signal, no answer within the timeout, or an answer outside the specification. An error of `say` is raised as it is. A run that ends with no answer, whatever ended it, once its `[phase] readback` line is out and before its `[t] readback` line leaves `readback_exec.failure_summary` in place of `readback_summary.json`, with the failure under `error`, so a run that ends inside read-back never leaves an earlier build's summary beside its font; one that ends before that line leaves the summary that was there. The process writes the summary of a font it refuses itself.
"""

from __future__ import annotations

import json
import math
import tempfile
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from engine.pipeline import (
    build_exec,
    compile_exec,
    every_set,
    glyph_chain_exec,
    glyph_facts,
    kern,
    kern_inventory,
    kernel_exec,
    output_sink,
    readback,
    readback_exec,
)
from engine.pipeline.model import CellId, GlyphRecord, ResolvedSpec
from engine.tools import console
from engine.tools.peak_rss import ReapedPeaks

REPO_ROOT = Path(__file__).resolve().parents[2]
REQUEST_FORMAT = "ams-after-tables-request/1"
ANSWER_FORMAT = "ams-after-tables/1"
REGULAR_FONT = "Senior-Regular.otf"
BOLD_FONT = "Senior-Bold.otf"
FEA_FILE = "Senior.fea"
# A file nothing writes or reads beside Senior: a kept GDEF and GSUB's key, which a build directory of a checkout may still hold and the run removes once it has compiled the fonts, so no reader takes it for one that describes them.
LAYOUT_BASE_LEFTOVER = "Senior-Regular.layout-base.json"
# The behavior-class record the emission writes beside the font, which `artifact_cycle.BEHAVIOR_CLASSES` reads.
BEHAVIOR_CLASSES_JSON = "behavior_classes.json"
READBACK_SUMMARY = "readback_summary.json"
PIPELINE_SUMMARY = "pipeline_summary.json"
# The texts an emission can write or answer, each named in a request's `emit.outputs` (`engine/build-blood/emit.blood`).
EMITTED = ("substitution", "cursive", "kern", "behavior_classes", "emitted_order", "plan")
ANSWER_KEYS = ("format", "phases")
PHASE_KEYS = ("name", "seconds", "resident", "footprint")
PHASES = ("glyph_chain", "font_intent", "readback", "kern_inventory")
# The keys of the answer's summary, `pipeline_summary.json`'s, in that file's order.
SUMMARY_KEYS = (
    "configs",
    "rules_per_config",
    "settled_cell_glyphs",
    "total_glyphs",
    "gsub_rule_count",
    "kern_facing_pairs",
    "kern_rules",
    *glyph_chain_exec.DEFECT_SUMMARY_KEYS,
    "variation_sequences",
    "font",
    "bold_font",
)


class EmitError(Exception):
    """The emission refuses the build's tables: a font of the rows they fold into would not settle its letters as the tables do, or the rows name a glyph the font does not hold (`engine/build-blood/emit_gsub.blood`, `engine/build-blood/emit_gpos.blood`)."""


# The exception each class of an answer's refusal is raised as, with its message; `kern.KernError` is made from its issues instead.
REFUSALS: dict[str, type[Exception]] = {
    "GlyphChainError": glyph_chain_exec.GlyphChainError,
    "KernInternalError": kern.KernInternalError,
    "KernPlanError": kern.KernPlanError,
    "EmitError": EmitError,
    "FontCompileError": compile_exec.FontCompileError,
    "FontSourceError": readback.FontSourceError,
    "ReadbackRunError": readback_exec.ReadbackRunError,
    "ReadbackError": readback.ReadbackError,
    "GlyphFactsError": glyph_facts.GlyphFactsError,
    "KernInventoryRefusal": kern_inventory.KernInventoryRefusal,
    "KernInventoryError": kern_inventory.KernInventoryError,
}
# What a refusal raises, for a caller that records one red with its message.
REFUSED: tuple[type[Exception], ...] = (kern.KernError, *REFUSALS.values())
# How many of `PHASES` have run to their end when a refusal of each class ends the run. The kern stage refuses in the chain and in the inventory.
REFUSED_AFTER: dict[str, tuple[int, ...]] = {
    "GlyphChainError": (0,),
    "KernError": (0, 3),
    "KernInternalError": (0, 3),
    "KernPlanError": (1,),
    "EmitError": (1,),
    "FontCompileError": (1,),
    "FontSourceError": (1,),
    "ReadbackRunError": (2,),
    "ReadbackError": (3,),
    "GlyphFactsError": (3,),
    "KernInventoryRefusal": (3,),
    "KernInventoryError": (3,),
}
# The refusals the kern inventory's phase ends with, once the three before it have ended: a run asked for no inventory answers none of them there.
INVENTORY_REFUSALS = ("KernError", "KernInternalError", "KernInventoryRefusal", "KernInventoryError")
# The prefixes of the lines the process writes on stderr as it runs (`engine/tools/console.py`'s protocol).
FORWARDED = (console.PHASE, console.TIMING, console.WARN)
# How long the process may take from its spawn to its exit before it is killed. Over the shipped font's tables it takes under ten seconds (its `[t]` lines), so this stops a process that has hung, not a slow one, with room for a loaded machine.
TIMEOUT = 900
# How long a process that has been told to stop is waited for before it is killed: it holds no kernel and takes nothing back, so it ends at once.
STOP_SECONDS = 10.0


class AfterTablesRunError(build_exec.RunError):
    """The process failed other than by refusing its input, or answered what its module docs do not specify."""


@dataclass(frozen=True)
class Phase:
    """One phase that ran to its end: its seconds, and the process's resident peak and peak footprint in bytes when it ended, each None where it could not be read. A peak is the process's highest so far, so it is no phase's own: a later phase that holds less reads the one before it."""

    name: str
    seconds: float
    resident: int | None
    footprint: int | None


@dataclass(frozen=True)
class Answer:
    """What a run that wrote everything came to: the object `pipeline_summary.json` holds, its phases, and the reaped process's peaks."""

    summary: dict[str, Any]
    phases: tuple[Phase, ...]
    peaks: ReapedPeaks


def request_document(
    spec: ResolvedSpec,
    tables_dir: Path,
    configs: Sequence[str],
    inputs: str,
    out_dir: Path,
    *,
    namer_dots: Mapping[CellId, GlyphRecord],
    allow: Collection[str],
    commit: str | None,
    inventory: bool,
    ship: bool,
    root: Path = REPO_ROOT,
) -> dict[str, Any]:
    """The request over `configs`' tables under `tables_dir`, stamped `inputs`, for a run that writes under `out_dir`, as the module docstring says: the namer dot's drawings `namer_dots` and the reviewed contact allow-list `allow`, which the glyph chain's request carries; `commit`, or None for a run that names none; with `inventory`, the kern inventory kept or written; and `ship`, whether the emission answers the shipped order and its contexts, which a whole build hands to its walks in memory. The path the request can name for the order is null. The glyph files, the glyph-name map and the Manual pages are the checkout `root`'s."""
    out_dir, root = Path(out_dir), Path(root)
    glyph_files, names = compile_exec.font_data(root)
    outputs = {**dict.fromkeys(EMITTED), "behavior_classes": str(out_dir / BEHAVIOR_CLASSES_JSON)}
    chain = glyph_chain_exec.request_document(
        spec,
        tables_dir,
        every_set.tables(configs),
        inputs,
        namer_dots=namer_dots,
        allow=allow,
        emit={
            # Null, so the run takes the namer dot's mid-word glyphs from the compile's glyph files.
            "midword": None,
            "outputs": outputs,
            "answered": ["emitted_order", "plan"] if ship else ["plan"],
            "contexts": ship,
            **every_set.emission(configs),
        },
        compile={
            "glyph_files": [str(path) for path in glyph_files],
            "glyph_names": str(names),
            "outputs": {"regular": str(out_dir / REGULAR_FONT), "bold": str(out_dir / BOLD_FONT)},
            "fea": str(out_dir / FEA_FILE),
        },
    )
    return {
        "format": REQUEST_FORMAT,
        "chain": chain,
        "outputs": {
            "kern_tsv": str(out_dir / kern.KERN_TSV),
            "readback_summary": str(out_dir / READBACK_SUMMARY),
            "kern_classes": str(out_dir / kern.KERN_CLASSES_JSON),
            "glyph_facts": str(out_dir / glyph_facts.FILE_NAME),
            "pipeline_summary": str(out_dir / PIPELINE_SUMMARY),
        },
        "leftover": str(out_dir / LAYOUT_BASE_LEFTOVER),
        "ship": None,
        "commit": commit,
        "root": str(root),
        "inventory": (
            {
                "pages": [{"name": name, "path": str(root / name)} for name in kern_inventory.MANUAL_PAGES],
                "glyph_names": str(root / kern_inventory.GLYPH_NAMES.name),
                "target": str(out_dir / kern_inventory.KERN_INVENTORY_JSON),
            }
            if inventory
            else None
        ),
    }


def is_count(value: Any) -> bool:
    return type(value) is int and value >= 0


def _refuse(what: str, value: object) -> AfterTablesRunError:
    return AfterTablesRunError(
        f"after-tables answered {what} that is not what after_tables.blood specifies: {value!r:.300}"
    )


def decoded_summary(summary: Any, configs: Sequence[str], out_dir: Path) -> dict[str, Any]:
    """The summary of a run over `configs`' tables that wrote into `out_dir`, held to `pipeline_summary.json`'s keys in order and to each one's type. Raises `AfterTablesRunError` for any other."""
    held = isinstance(summary, dict) and every_set.summary_taken(summary, configs, AfterTablesRunError)
    if not held or tuple(held) != SUMMARY_KEYS:
        raise _refuse("a summary", summary)
    try:
        glyph_chain_exec.decode_summary({key: summary[key] for key in glyph_chain_exec.SUMMARY_KEYS})
    except glyph_chain_exec.GlyphChainAnswerError as error:
        raise AfterTablesRunError(f"after-tables answered a summary of another form: {error}") from None
    if (
        summary["configs"] != list(configs)
        or not all(is_count(summary[key]) for key in ("gsub_rule_count", "kern_rules"))
        or summary["font"] != str(out_dir / REGULAR_FONT)
        or summary["bold_font"] != str(out_dir / BOLD_FONT)
    ):
        raise _refuse("a summary of another run", summary)
    return summary


def _decoded_refusal(refused: Any) -> tuple[str, Exception]:
    """A refusal's class and the exception it is raised as."""
    if not isinstance(refused, dict):
        raise _refuse("a refusal", refused)
    name, message, issues = (refused.get(key) for key in ("class", "message", "issues"))
    keys = ("class", "message", "issues") if name == "KernError" else ("class", "message")
    if not isinstance(name, str) or not isinstance(message, str):
        raise _refuse("a refusal", refused)
    if name not in REFUSED_AFTER or tuple(refused) != keys:
        raise _refuse("a refusal", refused)
    if name != "KernError":
        return name, REFUSALS[name](message)
    if (
        not isinstance(issues, list)
        or not issues
        or not all(
            isinstance(issue, list) and len(issue) == 2 and all(isinstance(part, str) for part in issue)
            for issue in issues
        )
    ):
        raise _refuse("kern issues", issues)
    return name, kern.KernError([(code, text) for code, text in issues])


def decode_answer(
    stdout: bytes, configs: Sequence[str], out_dir: Path, *, inventory: bool
) -> tuple[tuple[Phase, ...], dict[str, Any] | None, tuple[str, Exception] | None]:
    """The answer line of a run over `configs`' tables into `out_dir`, with or without a kern inventory: the phases that ran, and its summary, or its refusal as the class and the exception it is raised as. Raises `AfterTablesRunError` for a line `engine/build-blood/after_tables.blood` does not specify, one with a field twice and one whose phases are not the ones its ending comes after among them: every phase of the run for a summary, and the ones `REFUSED_AFTER` gives for a refusal, less the inventory's (`INVENTORY_REFUSALS`) in a run without one."""
    text = stdout.decode(errors="replace")
    try:
        answer = json.loads(text, object_pairs_hook=glyph_chain_exec.unique_fields)
    except ValueError:
        answer = None
    if isinstance(answer, dict):
        answer = every_set.ships_taken(answer, configs, AfterTablesRunError)
    if (
        text.count("\n") != 1
        or not text.endswith("\n")
        or not isinstance(answer, dict)
        or tuple(answer) not in ((*ANSWER_KEYS, "summary"), (*ANSWER_KEYS, "refused"))
        or answer["format"] != ANSWER_FORMAT
        or not isinstance(answer["phases"], list)
    ):
        raise _refuse("a line", text)
    for phase in answer["phases"]:
        if (
            not isinstance(phase, dict)
            or tuple(phase) != PHASE_KEYS
            or type(phase["seconds"]) not in (int, float)
            or not 0 <= phase["seconds"] < math.inf
            or not all(phase[key] is None or is_count(phase[key]) for key in ("resident", "footprint"))
        ):
            raise _refuse("a phase", phase)
    phases = tuple(Phase(**phase) for phase in answer["phases"])
    whole = len(PHASES) if inventory else len(PHASES) - 1
    summary, refused = None, None
    if "summary" in answer:
        summary = decoded_summary(answer["summary"], configs, out_dir)
        ended, after = "a summary", (whole,)
    else:
        refused = _decoded_refusal(answer["refused"])
        ended, after = f"a {refused[0]}", REFUSED_AFTER[refused[0]]
        if not inventory and refused[0] in INVENTORY_REFUSALS:
            after = tuple(count for count in after if count < whole)
    names = [phase.name for phase in phases]
    if names not in [list(PHASES[:count]) for count in after]:
        raise AfterTablesRunError(f"after-tables answered {ended} after the phases {names!r}")
    return phases, summary, refused


def _leave_failure(out_dir: Path, error: BaseException) -> None:
    """Write `readback_exec.failure_summary` for a run that `error` ended inside read-back with no answer. A summary that cannot be written, as when that is what stopped the run, is noted on `error`, which is the failure to report."""
    if isinstance(error, AfterTablesRunError):
        failure = error
    else:
        failure = AfterTablesRunError(f"the run was stopped inside read-back by {error!r}")
    try:
        output_sink.write_output(
            out_dir / READBACK_SUMMARY,
            readback_exec.failure_summary(out_dir / REGULAR_FONT, failure),
            keep_if_equal=True,
        )
    except OSError as unwritten:
        error.add_note(f"{out_dir / READBACK_SUMMARY} could not be written: {unwritten}")


def run(
    spec: ResolvedSpec,
    tables_dir: Path,
    configs: Sequence[str],
    inputs: str,
    out_dir: Path,
    *,
    namer_dots: Mapping[CellId, GlyphRecord],
    allow: Collection[str],
    commit: str | None = None,
    inventory: bool = False,
    say: Callable[[str], None] = console.say,
    root: Path = REPO_ROOT,
    timeout: float = TIMEOUT,
) -> Answer:
    """Run the process over `configs`' tables under `tables_dir`, stamped `inputs`, into the directory `out_dir`, and return what it came to, as the module docstring says. The arguments are `request_document`'s, but for `say`, which is called with each console line as it comes, on a thread of this call's own, and `timeout`, in seconds."""
    out_dir = Path(out_dir)
    strays: list[str] = []
    reading_back = False

    def follow(line: str) -> None:
        nonlocal reading_back
        if not line.startswith(FORWARDED):
            strays.append(line)
            return
        if line == f"{console.PHASE}readback":
            reading_back = True
        elif line.startswith(f"{console.TIMING}readback "):
            reading_back = False
        say(line)

    try:
        build_exec.ensure_built()
        dump = kernel_exec._spec_dump(spec)
        with tempfile.TemporaryDirectory() as scratch:
            request = request_document(
                spec,
                tables_dir,
                configs,
                inputs,
                out_dir,
                namer_dots=namer_dots,
                allow=allow,
                commit=commit,
                inventory=inventory,
                ship=False,
                root=root,
            )
            path = Path(scratch) / "request.json"
            path.write_text(json.dumps(request) + "\n")
            ran = build_exec.follow(
                ["after-tables", str(dump), str(path), *kernel_exec.settlement_flags(), "--timings"],
                say=follow,
                timeout=timeout,
                grace=STOP_SECONDS,
                env=kernel_exec._allocator_environment(),
                error=AfterTablesRunError,
            )
        if ran.status != 0:
            said = "\n".join([*strays, ran.message]).strip()
            raise AfterTablesRunError(f"the build binary exited {ran.status} on after-tables: {said}")
        if strays or ran.message:
            said = "\n".join([*strays, ran.message]).strip()
            raise AfterTablesRunError(
                f"the build binary wrote to stderr on a clean after-tables exit: {said}"
            )
        phases, summary, refused = decode_answer(ran.stdout, configs, out_dir, inventory=inventory)
    except BaseException as error:
        if reading_back:
            _leave_failure(out_dir, error)
        raise
    if refused is not None:
        raise refused[1]
    assert summary is not None
    return Answer(summary, phases, ran.peaks)
