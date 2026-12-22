"""Hold `ams-build run` (`engine/build-rs/src/run_build.rs`, whose module docs specify the request, the run, the lines, the order of its reds and the answer), which makes a whole build in one process, to the Python it stands beside: `run_build.run_ligature_outgoing`, then `run_build.run` and the join of its table-only branch, then `run_build.settle_table_reuse`.

Over the same spec, the same directory and the same records, two builds that pass leave the same files, count the same writes, print the same lines but for the seconds, the peaks and the sizes of packed bytes, and answer the same summary. The tables are held as `table_build_parity.contents` holds them, and everything else, the fonts and the summaries among it, by every byte, once each side's own directory is masked in the summaries that name the fonts. Two builds that go red tell the same red: its stage, its exception and its message, and a `KernError`'s issues. A red of the packing's is held to its stage and to the file it names, since the two sides word a failure of the operating system's differently. A red's bucket, what each stage came to, the phases of the glyph chain that ended and the reason the kernel ran are held too, as are the routes and the payloads the binary answers for each configuration, to its lines and its files (`table_build_parity.held_answer`), and each of the binary's peaks to be there exactly where its stage ran to its end and to be a size such a process can have (`peak_differences`). The files of a red build are held both ways (`red_comparison`): each side leaves what the other does, but for `EXCEPTIONS`, each of which some red of the whole set must show. The build before each red has everything it made past the tables written over with a text no build writes (`_age`), so a file a red build leaves from it is not taken for its own, and no red may leave an earlier font where `run_build --conform-only` would sweep it as this build's (`swept`).

`request_document` writes the binary's request as `run` makes the same choices. `python_side` and `crate_side` each run one `Case` into a directory of their own and return a `Side`. `run_sequence` runs one alphabet through `sequence`: a build of nothing, one with nothing moved, a reuse, an edit to the runes, the edit undone, another reuse, and `--fresh-tables`. `alphabets` are the pipeline's mini fixture, whose kern stage refuses it, so that both sides go red over it; the same fixture with one exit declined, which passes; and every alphabet of the fault kit's manifest. `run_reds` runs `red_cases`, the refusals one at a time and two at a time, over the second of those: the kernel is a script that runs the real one but where the case has it find something, fail or spoil a file (`Kernel`), and the glyph chain's refusals come of edits both sides make to its request. `stopped` sends the binary a SIGTERM while each of its kernels runs, and builds once more after it.

`live` compares over two clones of a build directory of the whole alphabet: the reuse path, the record first given this checkout's key, the replay as the directory's own record narrows it, and everything after it; and then once more with one rune moved. No table build may run there, since one takes gigabytes, so the kernel is the script again and refuses `build-tables`, and a record that would have more than `table_gates_parity.MOST_LIVE_FAMILIES` families walked is refused before anything runs.

Every run of the binary is watched and killed past its time or its memory (`engine/tools/parity_harness.py`). Each side runs its walks one at a time and its other kernels at two threads.

`uv run python -m engine.tools.run_parity --out <dir> [--alphabet <name>]… [--build <dir>]` runs every sequence, the reds and the stops, or the sequences of the alphabets named, or with `--build` the comparison over clones of that build directory, which it only reads. It prints a line for each run, each difference under it and the binary's peaks, and exits 1 on any difference. `engine/test_run_parity.py` runs a part of it.
"""

from __future__ import annotations

import argparse
import collections
import concurrent.futures
import contextlib
import gzip
import hashlib
import io
import itertools
import json
import os
import shlex
import shutil
import signal
import subprocess
import sys
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from engine.pipeline import (
    after_tables_exec,
    build_exec,
    conform,
    defects,
    fingerprint,
    glyph_chain_exec,
    kern,
    kernel_exec,
    kernel_io,
    ligature_outgoing_check,
    row_delta,
    run_build,
    run_build_gates,
    spec_load,
)
from engine.pipeline import table as table_module
from engine.pipeline.model import ResolvedSpec
from engine.pipeline.settle import SettleError
from engine.review import landing
from engine.tools import parity_harness as harness
from engine.tools import table_build_parity as tables_parity
from engine.tools import table_gates_parity as gates_parity

REQUEST_FORMAT = "ams-run-build-request/1"
ANSWER_FORMAT = "ams-run-build/1"
ANSWER_KEYS = (
    "format",
    "red",
    "stages",
    "replaced",
    "summary",
    "outgoing",
    "tables",
    "lines",
    "phases",
    "peaks",
    "pending",
)
RED_KEYS = ("stage", "class", "bucket", "message", "issues")
# The stages, in the order their reds are told in.
STAGES = ("outgoing", "tables", "packing", "replay", "witnesses", "shipped_order", "glyph_chain")
KERNABLE = "mini, kernable"
THREADS = 2
WATCH_SECONDS = tables_parity.WATCH_SECONDS
WATCH_RESIDENT_LIMIT = tables_parity.WATCH_RESIDENT_LIMIT
PIPELINE_SUMMARY = after_tables_exec.PIPELINE_SUMMARY
# The summaries, whose text may name the directory they are in.
SUMMARIES = (PIPELINE_SUMMARY, after_tables_exec.READBACK_SUMMARY, *gates_parity.SUMMARIES)
WITNESS_SUMMARY = "witness_summary.json"
# The ones a red run of the binary's removes where the Python leaves an earlier build's.
WITHDRAWN = tuple(name for name in SUMMARIES if name != run_build.REPLAY_SUMMARY)
# The exceptions a finding is; every other one is a stage that did not run to its end.
FINDINGS = (
    SystemExit,
    conform.WitnessError,
    ligature_outgoing_check.LigatureOutgoingError,
    SettleError,
    *after_tables_exec.REFUSED,
)
# What the Python prints for the load of the spec, which the binary's caller does.
_CALLERS = ("[phase] spec_load", "[t] spec_load ")
# The head file a packing fault puts a directory in the place of.
_BLOCKED = "windows-ss03.head.json.gz"
# The glyph chain's phases, by the names of their `[t]` lines.
PHASES = ("glyph_chain", "font_intent", "readback", "kern_inventory")
# What the Python prints before the reason it runs the kernel.
_WHY = "kernel_build_tables: running the crate: "
# The least a process of the build can hold resident, below which a reading is no reading.
LEAST_PEAK = 1_000_000
# Where the files of a red build of the crate's are not the Python's, each by what it is called when it is told (`red_comparison`).
NO_PIPELINE = "pipeline_summary.json, which the crate writes last and removes on a red"
NO_EARLIER_SUMMARY = "a summary of an earlier build's, which the crate removes"
NO_EARLIER_KERNING = (
    "the kern assignment of an earlier build's font, which the crate removes once a head may be this run's"
)
GATES_ENDED = "a gate's summary after a packing's red, which ends the crate's gates and not the Python's"
COMMITS_ENDED = "a windows file of the configuration a packing's red is of or of one after it, which the crate does not commit"
STAGED_LEFT = "the staged head file a packing's red is of, which the crate removes"
EXCEPTIONS = (NO_PIPELINE, NO_EARLIER_SUMMARY, NO_EARLIER_KERNING, GATES_ENDED, COMMITS_ENDED, STAGED_LEFT)
# What a build of the reds stands over in place of what the build before it made (`_age`).
_EARLIER = '{"earlier": true}\n'
# How the lines of one configuration's walk begin, the kernel's own among them.
_WALKS = ("[t] emitted_order[", "[t] replay_emitted")


class ParityError(RuntimeError):
    """A run whose answer or exit is not what `run_build.rs` specifies, or a build directory no comparison can be made over."""


@dataclass
class Red:
    stage: str
    name: str | None
    message: str
    issues: list[list[str]] | None = None
    bucket: str | None = None


@dataclass
class Side:
    """What one side came to on one case: its red, or None; the lines it printed; the ones it keeps for the check line; how it counted its writes; its summary; its files (`held`, or `loose` for a red); whether it reused the tables, and why the kernel ran where it did; the phases of the glyph chain that ended; and what each stage of the binary's came to with its peaks, both empty for the Python."""

    red: Red | None
    lines: list[str]
    kept: list[str]
    counts: list[str]
    summary: Any
    files: dict[str, str]
    reused: bool
    why: str | None = None
    phases: list[str] = field(default_factory=list)
    stages: dict[str, str] = field(default_factory=dict)
    peaks: dict[str, Any] = field(default_factory=dict)


@dataclass
class Case:
    """One build: its spec, its stamp and its runes' digests, whether it is told to run the kernel, the replay's structure stamp, what the kernel does in place of its work (`Kernel`), what both sides change in the glyph chain's request, how it ends: None, or its red's stage and a phrase of its message, and what each stage may come to, every one passing when it is empty."""

    label: str
    spec: ResolvedSpec
    stamp: str
    runes: Mapping[str, str]
    force: bool = False
    structure: str = gates_parity.STRUCTURE
    scripts: Mapping[str, str] = field(default_factory=dict)
    edit: Callable[[dict[str, Any]], None] | None = None
    ends: tuple[str, str] | None = None
    stages: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    # Whether the tables are to be reused, or None where it is not held.
    reused: bool | None = None
    # The stage of the red the build comes after, which left the two sides other files to be kept or changed, or None.
    recovers: str | None = None


@dataclass
class Compared:
    label: str
    differences: list[str]
    crate: Side
    # Which of `EXCEPTIONS` the files of a red build show.
    exceptions: set[str] = field(default_factory=set)
    # What `run_build --conform-only` comes to over what a red build of the crate's leaves (`swept`).
    swept: str | None = None


class Kernel:
    """A script in the kernel's place, under `work`, that runs the shell text of `at.<subcommand>` where there is one, in which `$real` is the kernel, and then the kernel."""

    def __init__(self, work: Path) -> None:
        kernel_exec.ensure_built()
        work.mkdir(parents=True, exist_ok=True)
        self.work = work
        self.path = work / "kernel.sh"
        self.path.write_text(
            "#!/bin/sh\n"
            f"here={shlex.quote(str(work))}\n"
            f"real={shlex.quote(str(kernel_exec.BINARY))}\n"
            'if [ -f "$here/at.$1" ]; then . "$here/at.$1"; fi\n'
            'exec "$real" "$@"\n'
        )
        self.path.chmod(0o755)

    def does(self, scripts: Mapping[str, str]) -> None:
        for held in self.work.glob("at.*"):
            held.unlink()
        for verb, script in scripts.items():
            (self.work / f"at.{verb}").write_text(script)

    @contextlib.contextmanager
    def installed(self) -> Iterator[None]:
        digest = row_delta.file_sha256(self.path)
        with (
            harness.replaced(kernel_exec, "binary_sha256", lambda: digest),
            harness.replaced(kernel_exec, "BINARY", self.path),
            harness.replaced(kernel_exec, "ensure_built", lambda: None),
        ):
            yield


def kernable() -> ResolvedSpec:
    """The mini fixture as `engine/test_glyph_chain_exec.py` edits it, so that the kern stage takes it."""
    from engine import test_glyph_chain_exec

    return test_glyph_chain_exec.kernable_spec()


def alphabets() -> list[str]:
    return ["mini", KERNABLE, *tables_parity.alphabets()]


def alphabet_spec(name: str) -> ResolvedSpec:
    return kernable() if name == KERNABLE else tables_parity.alphabet_spec(name)


@contextlib.contextmanager
def _edited(edit: Callable[[dict[str, Any]], None] | None) -> Iterator[None]:
    """Have `after_tables_exec.request_document` answer its request with `edit` made to it, whichever side asks."""
    if edit is None:
        yield
        return
    whole = after_tables_exec.request_document

    def request(*args: Any, **rest: Any) -> dict[str, Any]:
        document = whole(*args, **rest)
        edit(document)
        return document

    with harness.replaced(after_tables_exec, "request_document", request):
        yield


def request_document(case: Case, directory: Path, work: Path) -> dict[str, Any]:
    """The binary's request for the build `python_side` makes of `case` into `directory`, its dump at `work`'s `spec.json`."""
    spec, spec_path = case.spec, work / "spec.json"
    tables = tables_parity.request_document(
        spec, spec_path, directory, work / "claims", case.stamp, force=case.force
    )
    gates = gates_parity.gates_request(
        spec, spec_path, directory, case.stamp, case.structure, case.runes, None
    )
    after = after_tables_exec.request_document(
        spec,
        directory,
        conform.SETTLEMENT_CONFIGS,
        case.stamp,
        directory,
        namer_dots=glyph_chain_exec.namer_dot_glyphs(),
        allow=defects.read_allow(run_build.CONTACT_ALLOW_YAML),
        commit=run_build.head_commit(),
        inventory=True,
        # A path has the order and its contexts asked for; the run hands them over itself.
        ship="in memory",
    )
    after["ship"] = None
    seconds = tables["seconds"]
    return {
        "format": REQUEST_FORMAT,
        "outgoing": {
            "format": gates_parity.OUTGOING_FORMAT,
            "kernel": tables["kernel"],
            "relink_lock": tables["relink_lock"],
            "spec": str(spec_path),
            "runes": str(spec_load.DEFAULT_RUNES_DIR),
            "configs": list(conform.ACCEPTANCE_CONFIGS),
            "threads": THREADS,
            "modes": gates["modes"],
            "seconds": {**seconds, "kernel": min(kernel_exec.TIMEOUT, WATCH_SECONDS)},
        },
        "tables": tables,
        "gates": gates,
        "after_tables": after,
        "seconds": {"chain": WATCH_SECONDS},
    }


def _summary(path: Path) -> str:
    """A summary's text, its line ends as they are on disk, with its directory masked."""
    return gates_parity.told(path.read_bytes().decode(), path.parent)


def held(directory: Path, *, parts_kept: bool = False) -> dict[str, str]:
    """Every file under `directory` as `table_build_parity.contents` holds it, but for the summaries, whose text is held whole with the directory masked."""
    files = tables_parity.contents(directory, parts_kept=parts_kept)
    for name in SUMMARIES:
        if name in files:
            files[name] = _summary(directory / name)
    return files


def loose(directory: Path) -> dict[str, str]:
    """Every file under `directory` by a digest of its bytes, of what it unpacks to for one of the windows', or a summary's masked text: what is held of a red build, whose tables may be of two builds, so that no configuration's rows are read through its head."""
    if not directory.exists():
        return {}

    def of(path: Path) -> str:
        if path.name in SUMMARIES:
            return _summary(path)
        if path.name.endswith(".head"):
            try:
                return tables_parity._masked_head(directory, path.name)
            except tables_parity.ParityError as error:
                # A head whose head file the case took away.
                return str(error)
        if path.name.startswith("windows-"):
            digest = hashlib.sha256()
            with gzip.open(path) as unpacked:
                while piece := unpacked.read(1 << 20):
                    digest.update(piece)
            return digest.hexdigest()
        return row_delta.file_sha256(path)

    return {path.name: of(path) for path in sorted(directory.iterdir()) if path.is_file()}


def _masked_document(document: Any, directory: Path) -> Any:
    return json.loads(gates_parity.told(json.dumps(document), directory))


def python_side(case: Case, directory: Path, work: Path, *, parts_kept: bool = False) -> Side:
    """Run `case` as `run_build.full_run` runs a build between its key and its own gates, into `directory`, and settle the record of one that passes."""
    work.mkdir(parents=True, exist_ok=True)
    printed = io.StringIO()
    reuse = run_build.TableReuse(force=case.force)
    states: list[Any] = []
    state_class = run_build._TableGateState

    def state() -> Any:
        states.append(state_class())
        return states[-1]

    red: Red | None = None
    summary: Any = None
    run_build._build_phase_lines.clear()
    with (
        harness.counting(work / "counts"),
        tables_parity._claims(work / "claims"),
        harness.replaced(run_build, "replay_structure_stamp", lambda _spec: case.structure),
        harness.replaced(fingerprint, "rune_digests", lambda _root: dict(case.runes)),
        harness.replaced(run_build, "_core_bound_threads", lambda _count: 1),
        harness.replaced(run_build, "record_pool", lambda *_args, **_rest: None),
        harness.replaced(run_build, "_TableGateState", state),
        _edited(case.edit),
        contextlib.redirect_stdout(printed),
        contextlib.redirect_stderr(printed),
    ):
        gates = None
        stage = "outgoing"
        try:
            run_build.run_ligature_outgoing(case.spec)
            stage = "tables"
            summary, gates = run_build.run(
                directory,
                case.spec,
                inputs=case.stamp,
                kernel_threads=THREADS,
                replay_threads=gates_parity.REPLAY_THREADS,
                reuse=reuse,
            )
            gates.join()
            run_build.settle_table_reuse(directory, reuse, case.spec)
        except (Exception, SystemExit) as error:
            summary = None
            if states:
                stage = _stage_of(error, states[0], printed.getvalue())
            red = _python_red(error, stage, directory)
        finally:
            if gates is not None:
                gates.close()
    lines = [line for line in printed.getvalue().splitlines() if not line.startswith(_CALLERS)]
    return Side(
        red,
        lines,
        list(run_build._build_phase_lines),
        tables_parity.counted(work / "counts"),
        _masked_document(summary, directory),
        held(directory, parts_kept=parts_kept) if red is None else loose(directory),
        reuse.reused,
        next((line.removeprefix(_WHY) for line in lines if line.startswith(_WHY)), None),
        ended_phases(lines),
    )


def ended_phases(lines: Sequence[str]) -> list[str]:
    """The glyph chain's phases whose `[t]` lines are among `lines`, in their order."""
    labels = [line.split(" ")[1] for line in lines if line.startswith("[t] ")]
    return [label for label in labels if label in PHASES]


def _stage_of(error: BaseException, state: Any, printed: str) -> str:
    """The stage a red raised once the tables were made is of: the one whose failure the table-only branch holds, or else the glyph chain's."""
    if error is state.pack_red:
        return "packing"
    if error is state.chain_red:
        return "witnesses" if "[phase] rule_witnesses\n" in printed else "replay"
    return "shipped_order" if error is state.emitted_red else "glyph_chain"


def _python_red(error: BaseException, stage: str, directory: Path) -> Red:
    issues = None
    if isinstance(error, kern.KernError):
        issues = [list(issue) for issue in error.issues]
    name = type(error).__name__ if isinstance(error, FINDINGS) else None
    bucket = getattr(error, "bucket", None)
    return Red(stage, name, gates_parity.told(str(error), directory), issues, bucket)


def decode_answer(stdout: bytes) -> dict[str, Any]:
    """The one line of JSON a run answered, held to the keys `run_build.rs` gives it in order, to what a red and a pass each leave null, for a red to its own stage having found it or failed, for a pass to every stage having passed, and to having changed the directory in every run past the outgoing check."""
    text = stdout.decode()
    try:
        answer = json.loads(text)
    except ValueError:
        answer = None
    if not isinstance(answer, dict) or tuple(answer) != ANSWER_KEYS or answer["format"] != ANSWER_FORMAT:
        raise ParityError(f"the binary answered what run_build.rs does not specify: {text[:300]!r}")
    red = answer["red"]
    if (
        text.count("\n") != 1
        or not text.endswith("\n")
        or tuple(answer["stages"]) != STAGES
        or answer["replaced"] is not (red is None or red.get("stage") != "outgoing")
        or (red is None and set(answer["stages"].values()) != {"passed"})
        or (
            red is not None
            and (
                tuple(red) != RED_KEYS
                or answer["stages"].get(red["stage"]) != ("failed" if red["class"] is None else "refused")
            )
        )
        or any((answer[name] is None) != (red is not None) for name in ("summary", "pending"))
    ):
        raise ParityError(f"the binary answered what run_build.rs does not specify: {text[:300]!r}")
    return answer


def _printed_outgoing(stages: Mapping[str, str], lines: Sequence[str]) -> dict[str, int | None] | None:
    """The counts a run answers of its outgoing check, by what the stage came to and the line it printed."""
    if stages["outgoing"] == "refused":
        return {"mappings": None, "windows": None}
    if stages["outgoing"] != "passed":
        return None
    line = next(line for line in lines if line.startswith("[t] ligature_outgoing "))
    told = dict(token.split("=", 1) for token in line.split() if "=" in token)
    return {name: int(told[name]) for name in ("mappings", "windows")}


def _start(request: Path) -> subprocess.Popen:
    """Start the binary as `after_tables_exec` starts the process that makes the font, with the allocator's cache of freed large allocations off, since one process holds every phase here."""
    build_exec.ensure_built()
    return build_exec.spawn(
        ["run", str(request)], stdin=subprocess.DEVNULL, env=kernel_exec._allocator_environment()
    )


def write_request(case: Case, directory: Path, work: Path) -> dict[str, Any]:
    """Write the request over `case` under `work`, its dump beside it, and return it."""
    work.mkdir(parents=True, exist_ok=True)
    (work / "claims").mkdir(exist_ok=True)
    (work / "spec.json").write_bytes(kernel_io.spec_bytes(case.spec))
    with _edited(case.edit):
        request = request_document(case, directory, work)
    (work / "request.json").write_text(json.dumps(request))
    return request


def crate_side(
    case: Case,
    directory: Path,
    work: Path,
    *,
    parts_kept: bool = False,
    seconds: float = WATCH_SECONDS,
    most_bytes: int = WATCH_RESIDENT_LIMIT,
) -> Side:
    """Run `case` through the binary into `directory`, and settle the record of a build that passes."""
    request = write_request(case, directory, work)
    with harness.counting(work / "counts"):
        stdout, stderr, _, status = tables_parity.finish(
            _start(work / "request.json"), seconds=seconds, most_bytes=most_bytes
        )
        if status != 0:
            raise ParityError(f"run exited {status}: {stderr}")
        answer = decode_answer(stdout)
        lines = stderr.splitlines()
        if not set(answer["lines"]) <= set(lines):
            raise ParityError(f"run answered lines it did not print: {answer['lines']!r}")
        printed = _printed_outgoing(answer["stages"], lines)
        if answer["outgoing"] != printed:
            raise ParityError(f"run answered the outgoing counts {answer['outgoing']}, and printed {printed}")
        if answer["tables"] is not None:
            tables_parity.held_answer(directory, answer["tables"], lines, stamped=True)
        if answer["red"] is None:
            tables_parity.printed_sizes(directory, lines)
            settle = {
                "format": tables_parity.SETTLE_FORMAT,
                "directory": str(directory),
                "lines": request["tables"]["reuse"]["lines"],
                "pending": answer["pending"],
            }
            (work / "settle.json").write_text(json.dumps(settle))
            stdout, stderr, _, status = tables_parity.finish(
                tables_parity.start(["--settle", str(work / "settle.json")])
            )
            if status != 0 or json.loads(stdout)["recorded"] is not True:
                raise ParityError(f"build-tables --settle recorded nothing: {stderr}{stdout.decode()}")
            lines += stderr.splitlines()
    red = None
    if answer["red"] is not None:
        told = answer["red"]
        message = gates_parity.told(told["message"], directory)
        red = Red(told["stage"], told["class"], message, told["issues"], told["bucket"])
    phases = [phase["name"] for phase in answer["phases"]]
    if phases != ended_phases(lines):
        raise ParityError(f"run answered the phases {phases}, and printed {ended_phases(lines)}")
    return Side(
        red,
        lines,
        answer["lines"],
        tables_parity.counted(work / "counts"),
        _masked_document(answer["summary"], directory),
        held(directory, parts_kept=parts_kept) if red is None else loose(directory),
        answer["tables"] is not None and answer["tables"]["reused"],
        None if answer["tables"] is None else answer["tables"]["why"],
        phases,
        answer["stages"],
        {**answer["peaks"], "phases": answer["phases"]},
    )


REFUSES_STAMP = "refuses the tables"
REFUSES_KERNING = "refuses for want of the kern assignment"
SWEEPS_OWN = "sweeps this build's font"
SWEEPS_EARLIER = "sweeps an earlier build's font as this one's"


def swept(directory: Path, stamp: str) -> str:
    """What `run_build --conform-only` comes to in `directory`, by what it looks at before it sweeps (`run_build_gates.run_font_conformance`), over the sources a build stamped `stamp` was of. The build before that one is aged (`_age`)."""
    if run_build.serialized_tables(directory, stamp) is None:
        return REFUSES_STAMP
    try:
        run_build_gates.build_kern_classes(directory)
    except SystemExit:
        return REFUSES_KERNING
    font = directory / after_tables_exec.REGULAR_FONT
    return SWEEPS_OWN if font.exists() and font.read_bytes() != _EARLIER.encode() else SWEEPS_EARLIER


def _windows_config(name: str) -> str | None:
    """The configuration the windows file `name` is of, or None for any other file."""
    found = run_build._TABLE_FILE.fullmatch(name)
    return None if found is None else found["head_file"] or found["rows"]


def _blocked(red: Red | None) -> tuple[str, ...]:
    """The configurations a packing's `red` leaves uncommitted, in the commits' order: the one whose windows file it names, and those after it. None for any other red."""
    if red is None or red.stage != "packing":
        return ()
    named = {_windows_config(name) for name in _told(red)[1]}
    configs = conform.SETTLEMENT_CONFIGS
    return next((configs[place:] for place, config in enumerate(configs) if config in named), ())


def red_comparison(before: Mapping[str, str], python: Side, crate: Side) -> tuple[list[str], set[str]]:
    """What is wrong with the files a red build of the crate's left, given the ones there `before` it, and which of `EXCEPTIONS` they show. Every file the Python leaves is there and the same, and no other is, but where one of those says otherwise; `pipeline_summary.json` is not there; no summary is the one from before, whatever the Python leaves; and an outgoing check's red changes nothing."""
    stage = crate.red.stage if crate.red is not None else None
    if stage == "outgoing":
        return ([] if crate.files == before else ["the outgoing check's red changed the directory"]), set()
    differences, shown = [], set()
    blocked = _blocked(crate.red)

    def exception(name: str, ours: str | None, theirs: str | None) -> str | None:
        earlier = ours is not None and ours == before.get(name)
        if name == PIPELINE_SUMMARY:
            return NO_PIPELINE if theirs is None else None
        if name in WITHDRAWN and earlier and theirs is None:
            return NO_EARLIER_SUMMARY
        if name == kern.KERN_CLASSES_JSON and earlier and theirs is None and stage != "tables":
            font = after_tables_exec.REGULAR_FONT
            return NO_EARLIER_KERNING if crate.files.get(font) == before.get(font) else None
        if stage == "packing" and name == run_build.REPLAY_SUMMARY and theirs == before.get(name):
            return GATES_ENDED
        if stage == "packing" and name == WITNESS_SUMMARY and theirs is None:
            return GATES_ENDED
        if (config := _windows_config(name)) in blocked and theirs == before.get(name):
            if theirs is None and name.endswith(".head.json.gz.tmp"):
                return STAGED_LEFT if config == blocked[0] else None
            return COMMITS_ENDED
        return None

    for name in sorted({*python.files, *crate.files}):
        ours, theirs = python.files.get(name), crate.files.get(name)
        if name == PIPELINE_SUMMARY and theirs is not None:
            differences.append(f"{name}: left by a red build")
        elif name in WITHDRAWN and theirs is not None and theirs == before.get(name):
            differences.append(f"{name}: an earlier build's, left by a red build")
        elif ours != theirs:
            excused = exception(name, ours, theirs)
            if excused is None:
                differences.append(f"{name}: Python {ours or 'has none'}, crate {theirs or 'has none'}")
            else:
                shown.add(excused)
    return differences, shown


def peak_differences(side: Side) -> list[str]:
    """What is wrong with the binary's peaks and its phases': one missing where its stage passed or there where none of its kernels ran, and one that is no size a process under the watchdog can have, or below the phase's before it, since each phase reads the same process's."""
    wrong = []
    peaks, stages = side.peaks, side.stages

    def plausible(what: str, held: Mapping[str, Any]) -> None:
        resident, footprint = held["resident"], held["footprint"]
        for reading in (resident, footprint):
            if not isinstance(reading, int) or not LEAST_PEAK <= reading <= WATCH_RESIDENT_LIMIT:
                wrong.append(f"peaks: {what}'s is {dict(held)}")
                return

    walked = '"walked": true' in side.files.get(run_build.REPLAY_SUMMARY, "")
    expected = {
        "outgoing": stages["outgoing"] == "passed",
        "tables": stages["tables"] == "passed" and not side.reused,
        "replay": stages["replay"] == "passed" and walked,
        "witnesses": stages["witnesses"] == "passed",
    }
    for child, there in expected.items():
        held = peaks[child]
        if there and held is None:
            wrong.append(f"peaks: {child} has none, though its stage passed")
        if held is not None:
            if stages[child] in ("not run", "failed") or (child == "tables" and side.reused):
                wrong.append(f"peaks: {child} has one, though its kernel did not run to its end")
            plausible(child, held)
    walks, configs = peaks["walks"], list(conform.SETTLEMENT_CONFIGS)
    if stages["shipped_order"] == "passed" and list(walks) != configs:
        wrong.append(f"peaks: the walks' are of {list(walks)}, not of every configuration")
    if stages["shipped_order"] == "not run" and walks:
        wrong.append("peaks: a walk has one, though none ran")
    for config, held in walks.items():
        plausible(f"the walk of {config}", held)
    plausible("driver", peaks["driver"])
    last = 0
    for phase in (*peaks["phases"], {**peaks["driver"], "name": "driver", "milliseconds": 0}):
        plausible(phase["name"], phase)
        if (phase["resident"] or 0) < last or not 0 <= phase["milliseconds"] <= WATCH_SECONDS * 1000:
            wrong.append(f"phases: {phase['name']} is {phase}, after one of {last} bytes")
        last = phase["resident"] or 0
    return wrong


def _told(red: Red | None) -> Any:
    """What of a red the two sides are held to, as the module docstring says."""
    if red is None or red.stage != "packing":
        return red
    names = [word.strip(":'\"") for word in red.message.split() if "<tables>/" in word]
    # The Python names the staged file beside the one it goes to.
    return red.stage, sorted({name.rpartition("/")[2].removesuffix(".tmp") for name in names})


# What a replay's record holds of the texts that replay walked; the rest of it is what it claims of the tables.
_REPLAY_WALKED = ("families", "walked", "configs")


def _replay_claims(record: str) -> str:
    try:
        document = json.loads(record)
    except ValueError:
        return record
    if not isinstance(document, dict):
        return record
    return json.dumps({key: value for key, value in document.items() if key not in _REPLAY_WALKED})


def side_differences(python: Side, crate: Side, *, recovers: str | None = None) -> list[str]:
    """What the two sides differ in, but for the files of a red build (`red_comparison`). A build that `recovers` from a red of that stage writes as many files on each side, however each was counted. After a red of the packing's, which ends the crate's replay, possibly before its record is written, where the Python's goes on, it may walk other texts as well: its lines are not compared, and of its replay's record only what it claims (`_replay_claims`) is. The lines are compared in no order, since the branches run beside each other. Those of a build that goes red before both branches run to their ends are not compared, since each side ends them at another point, nor on any red are those of each configuration's walk, since the walks beside a red one end or do not start as the two sides' threads have it."""
    pairs: list[tuple[str, Any, Any]] = [
        ("red", _told(python.red), _told(crate.red)),
        ("phases", python.phases, crate.phases),
    ]
    passed = python.red is None and crate.red is None
    apart = recovers == "packing"
    stages = {side.red.stage for side in (python, crate) if side.red is not None}
    if not stages & {"outgoing", "tables", "packing"}:

        def lines(side: Side) -> collections.Counter[str]:
            masked = (tables_parity.masked(line) for line in side.lines)
            return collections.Counter(line for line in masked if passed or not line.startswith(_WALKS))

        ours, theirs = lines(python), lines(crate)

        pairs += [
            ("reused", python.reused, crate.reused),
            ("the reason the kernel ran", python.why, crate.why),
            *([] if apart else [("lines but for the same", sorted(ours - theirs), sorted(theirs - ours))]),
            ("kept lines", tables_parity.labels(python.kept), tables_parity.labels(crate.kept)),
        ]
    if passed:
        pairs += [
            ("counts", *(len(side.counts) if recovers else side.counts for side in (python, crate))),
            ("summary", python.summary, crate.summary),
        ]
    differences = [
        f"{what}: Python {ours!r}, crate {theirs!r}" for what, ours, theirs in pairs if ours != theirs
    ]
    if passed:
        files = [dict(side.files) for side in (python, crate)]
        if apart:
            for held_files in files:
                if run_build.REPLAY_SUMMARY in held_files:
                    held_files[run_build.REPLAY_SUMMARY] = _replay_claims(
                        held_files[run_build.REPLAY_SUMMARY]
                    )
        differences += tables_parity.content_differences(*files)
    return differences


def case_differences(case: Case, side: Side) -> list[str]:
    """What is wrong with how `case` ended, for one that does not do what it is made to."""
    wrong = []
    if case.ends is None:
        reached = side.red is None
    else:
        stage, phrase = case.ends
        reached = side.red is not None and side.red.stage == stage and phrase in side.red.message
    if not reached:
        wrong.append(f"the case is made to end with {case.ends or 'a pass'}, and ended with {side.red}")
    for stage, came_to in side.stages.items():
        expected = case.stages.get(stage, ("passed",))
        if came_to not in expected:
            wrong.append(
                f"the case is made to have {stage} end {' or '.join(expected)}, and it ended {came_to}"
            )
    if case.reused is not None and side.reused != case.reused:
        wrong.append(f"the case is made to {'reuse' if case.reused else 'build'} the tables, and did not")
    return wrong


def _age(directory: Path) -> None:
    """Write `_EARLIER` over everything the build in `directory` made past its tables, but for the replay's record, which narrows the next replay."""
    kept = (run_build.REPLAY_SUMMARY, run_build.TABLE_REUSE_FILENAME)
    for path in directory.iterdir():
        if path.name not in kept and not path.name.startswith(("windows-", "settlement-", "joins-")):
            path.write_text(_EARLIER)


def compare(case: Case, python_dir: Path, crate_dir: Path, work: Path, **rest: Any) -> Compared:
    """Run `case` on both sides, each into its own directory, what the build before made there aged for a case that goes red (`_age`), and return what differs."""
    before = {}
    if case.ends is not None:
        for directory in (python_dir, crate_dir):
            if directory.exists():
                _age(directory)
        before = loose(crate_dir)
    python = python_side(case, python_dir, work / "python", **rest)
    crate = crate_side(case, crate_dir, work / "crate", **rest)
    differences = side_differences(python, crate, recovers=case.recovers)
    differences += case_differences(case, crate) + peak_differences(crate)
    shown: set[str] = set()
    if python.red is not None and crate.red is not None:
        spoiled, shown = red_comparison(before, python, crate)
        differences += spoiled
    sweep = swept(crate_dir, case.stamp) if crate.red is not None else None
    if sweep == SWEEPS_EARLIER:
        differences.append(f"a conformance sweep by hand {sweep}")
    return Compared(case.label, differences, crate, shown, sweep)


def sequence(name: str, spec: ResolvedSpec) -> Iterator[Case]:
    """The builds of one alphabet, each over what the one before it left. The mini fixture's never pass, so none of them reuses the tables."""
    changed = tables_parity.edited(spec)
    moved = [rune for rune in spec.runes if changed.runes.get(rune) != spec.runes[rune]]
    still, edited = gates_parity.digests(spec), gates_parity.digests(changed, moved)
    refused = Fault("", ("glyph_chain", "qsMay.ss10 copies"), ships=False)
    ends = refused.ends if name == "mini" else None
    passes = ends is None
    stages = {} if passes else stages_of([refused])

    def case(label: str, spec: ResolvedSpec, stamp: str, runes: Mapping[str, str], **rest: Any) -> Case:
        return Case(label, spec, stamp, runes, ends=ends, stages=stages, **rest)

    yield case("first", spec, "run-1", still, reused=False)
    yield case("unchanged", spec, "run-1", still, force=True, reused=False)
    yield case("reused", spec, "run-2", still, reused=passes)
    yield case("a rune edit", changed, "run-3", edited, reused=False)
    yield case("the edit undone", spec, "run-4", still, reused=False)
    yield case("reused again", spec, "run-5", still, reused=passes)
    yield case("--fresh-tables", spec, "run-6", still, force=True, reused=False)


def run_sequence(name: str, spec: ResolvedSpec, work: Path) -> Iterator[Compared]:
    """Compare the two sides over `sequence`, from no directory at all."""
    python_dir, crate_dir = work / "tables-python", work / "tables-crate"
    for directory in (python_dir, crate_dir):
        shutil.rmtree(directory, ignore_errors=True)
    for case in sequence(name, spec):
        yield compare(case, python_dir, crate_dir, work)


# What a kernel says of what it finds, as `kernel_exec` tells it from a failure.
_DISAGREES = "ams-kernel: ss03: 1 first-match-wins replay disagreement(s) over the swept texts"
_ANSWERS = "ams-kernel: ss03: shipped-order disagreement"
_MISMATCH = {
    "mismatch": {
        "ligature": "qsTea_qsOy",
        "stance": "sole",
        "source": "qsOy",
        "source_stance": "sole",
        "config": "ss03",
        "left": "edge",
        "right": ["qsPea", "qsPea", "edge", "edge"],
        "expected": "x-height",
        "actual": None,
    }
}
# Reads the witnesses' answer and gives it back with one of the first configuration's rules not fired.
_UNFIRED = """
import json, sys
lines = [json.loads(line) for line in sys.stdin]
lines[0]["witnessed"] -= 1
lines[0]["guards"] = 0
lines[0]["failures"] = [lines[0]["config"] + " rule 0 (qsPea): qsPea"]
print(*(json.dumps(line, separators=(",", ":")) for line in lines), sep="\\n")
"""


def _says(line: str) -> str:
    return f"echo {shlex.quote(line)} >&2\nexit 1\n"


def _walk_of(config: str, script: str) -> str:
    """`script` for the walk of `config` alone."""
    return f'case " $* " in *" --config={config} "*)\n{script};;\nesac\n'


def _unmatched(request: dict[str, Any]) -> None:
    """Give the request a kern record whose follower exits where no cell does."""
    follower = {
        "family": ["qsTea"],
        "klass": None,
        "stance": None,
        "exit": "top",
        "bitmap": None,
        "except_": [],
        "glyph": [],
    }
    request["chain"]["kern"]["runes"]["qsIt"]["records"] = [
        {
            "rune": "qsIt",
            "right": follower,
            "by": -1,
            "stance": None,
            "entry": None,
            "bitmap": None,
            "why": None,
            "provenance": ["glyph_data/runes/qsIt.yaml", "kern[0]"],
        }
    ]


@dataclass
class Fault:
    """One thing that goes wrong: its stage and a phrase of its message, what makes it, whether the glyph chain has handed the shipped order over by then, and whether it is a finding and not a stage that fails."""

    label: str
    ends: tuple[str, str]
    scripts: Mapping[str, str] = field(default_factory=dict)
    edit: Callable[[dict[str, Any]], None] | None = None
    ships: bool = True
    found: bool = True


def stages_of(parts: Sequence[Fault]) -> dict[str, tuple[str, ...]]:
    """What each stage may come to in a build in which `parts` go wrong, as `run_build.rs` says: each its own fault's, the ones its red leaves no way to run not run, and any other passed. Only a packing's red ends what runs beside it, wherever that has got to."""
    came_to: dict[str, tuple[str, ...]] = {
        part.ends[0]: ("refused" if part.found else "failed",) for part in parts
    }
    stages: dict[str, tuple[str, ...]] = {stage: came_to.get(stage, ("passed",)) for stage in STAGES}
    ended = next((STAGES.index(stage) for stage in ("outgoing", "tables") if stage in came_to), None)
    if ended is not None:
        stages.update(dict.fromkeys(STAGES[ended + 1 :], ("not run",)))
        return stages
    if "replay" in came_to:
        stages["witnesses"] = ("not run",)
    if "packing" in came_to:
        stages["replay"] += ("failed",)
        stages["witnesses"] += ("failed", "not run")
        # A chain with a fault of its own may meet it before it is given up.
        stages["glyph_chain"] = ("failed", *came_to.get("glyph_chain", ()))
    if "packing" in came_to or not all(part.ships for part in parts):
        stages["shipped_order"] = ("not run",)
    return stages


def faults(work: Path) -> list[Fault]:
    """Every fault the reds are made of, in the order a run tells them, the files their edits name written under `work`."""
    work.mkdir(parents=True, exist_ok=True)
    listed, page, undrawn = work / "listed.yaml", work / "page.html", work / "undrawn.yaml"
    listed.write_text("- glyphs:\n    b.prop:\n      bitmap: ['#']\n")
    page.write_text("<p>&#1;</p>\n")
    undrawn.write_text("glyphs:\n  uniE000.prop:\n    base: A\n    top: undrawnaccent\n")
    unfired, answer = work / "unfired.py", shlex.quote(str(work / "answer"))
    unfired.write_text(_UNFIRED)
    doctored = f"{shlex.quote(sys.executable)} -I {shlex.quote(str(unfired))}"

    def with_a_list(request: dict[str, Any]) -> None:
        request["chain"]["compile"]["glyph_files"].append(str(listed))

    def with_no_accent(request: dict[str, Any]) -> None:
        request["chain"]["compile"]["glyph_files"].append(str(undrawn))

    def with_a_page(request: dict[str, Any]) -> None:
        request["inventory"]["pages"][0]["path"] = str(page)

    return [
        Fault(
            "an outgoing mismatch",
            ("outgoing", "lost x-height junction"),
            {"ligature-outgoing": f"cat >/dev/null\necho {shlex.quote(json.dumps(_MISMATCH))}\nexit 0\n"},
        ),
        Fault(
            "a failed outgoing check",
            ("outgoing", "broken"),
            {"ligature-outgoing": _says("broken")},
            found=False,
        ),
        Fault("a failed table build", ("tables", "broken"), {"build-tables": _says("broken")}, found=False),
        Fault(
            "a head that cannot be committed",
            ("packing", _BLOCKED),
            {
                "build-tables": f'"$real" "$@" || exit $?\nrm "$3/{_BLOCKED}"\nmkdir -p "$3/{_BLOCKED}/held"\nexit 0\n',
                # Long enough that the red comes while the replay runs.
                "replay-strings": "sleep 1\n",
            },
            found=False,
        ),
        Fault("a replay finding", ("replay", _DISAGREES), {"replay-strings": _says(_DISAGREES)}),
        Fault("a failed replay", ("replay", "broken"), {"replay-strings": _says("broken")}, found=False),
        Fault(
            "a certificate that does not fire",
            ("witnesses", "1 rule(s) whose certificate does not fire them"),
            {"witness-rules": f'"$real" "$@" >{answer} || exit $?\n{doctored} <{answer}\nexit $?\n'},
        ),
        Fault(
            "a failed witness stage",
            ("witnesses", "broken"),
            {"witness-rules": _says("broken")},
            found=False,
        ),
        Fault(
            "a walk's finding",
            ("shipped_order", _ANSWERS),
            {"replay-emitted": _walk_of("ss03", _says(_ANSWERS))},
        ),
        Fault(
            "a failed walk",
            ("shipped_order", "broken"),
            {"replay-emitted": _walk_of("ss03", _says("broken"))},
            found=False,
        ),
        Fault("a glyph file that is a list", ("glyph_chain", "listed.yaml"), edit=with_a_list, ships=False),
        Fault("an unmatched kern record", ("glyph_chain", "E-KERN-UNMATCHED"), edit=_unmatched, ships=False),
        Fault("an accent that is not drawn", ("glyph_chain", "undrawnaccent"), edit=with_no_accent),
        Fault("a page that does not read", ("glyph_chain", "names no character"), edit=with_a_page),
    ]


def red_cases(spec: ResolvedSpec, work: Path) -> Iterator[Case]:
    """Each fault alone, and each two of different stages that can both happen. Of two, the earlier in the order is the one told, but for a walk's beside a glyph chain that ends before it hands an order over, where no walk runs."""
    listed = faults(work)
    still = gates_parity.digests(spec)

    def case(*parts: Fault) -> Case:
        silent = parts[0].ends[0] == "shipped_order" and not all(part.ships for part in parts)
        scripts = {verb: script for part in parts for verb, script in part.scripts.items()}
        edit = next((part.edit for part in parts if part.edit is not None), None)
        return Case(
            ", and ".join(part.label for part in parts),
            spec,
            "run-red",
            still,
            force=True,
            scripts=scripts,
            edit=edit,
            ends=parts[1 if silent else 0].ends,
            stages=stages_of(parts),
        )

    for fault in listed:
        yield case(fault)
    beside = [fault for fault in listed if fault.ends[0] not in ("outgoing", "tables")]
    for first, second in itertools.combinations(beside, 2):
        if first.ends[0] != second.ends[0]:
            yield case(first, second)


def run_reds(work: Path, *, only: Callable[[Case], bool] = lambda _case: True) -> Iterator[Compared]:
    """Run each of `red_cases` that `only` picks over a copy of a build that passed on each side, its runes all moved since so that the replay walks, and then a build over what it left, which passes: nothing a red build leaves spoils the next one. The reds that ran must have shown every one of `EXCEPTIONS`."""
    spec = kernable()
    kernel = Kernel(work / "kernel")
    built = {side: work / f"built-{side}" for side in ("python", "crate")}
    directories = {side: work / f"tables-{side}" for side in built}
    for directory in built.values():
        shutil.rmtree(directory, ignore_errors=True)
    still = gates_parity.digests(spec)
    with kernel.installed():
        kernel.does({})
        whole = Case("the build before the reds", spec, "run-1", gates_parity.digests(spec, list(spec.runes)))
        first = compare(whole, built["python"], built["crate"], work)
        yield first
        shown: set[str] = set()
        for case in red_cases(spec, work / "faults"):
            if not only(case):
                continue
            for side, directory in directories.items():
                shutil.rmtree(directory, ignore_errors=True)
                shutil.copytree(built[side], directory)
            kernel.does(case.scripts)
            red = compare(case, directories["python"], directories["crate"], work)
            shown |= red.exceptions
            yield red
            kernel.does({})
            for directory in directories.values():
                blocked = directory / _BLOCKED
                if blocked.is_dir():
                    shutil.rmtree(blocked)
            assert case.ends is not None
            after = Case(f"the build after {case.label}", spec, "run-after", still, recovers=case.ends[0])
            yield compare(after, directories["python"], directories["crate"], work)
    unshown = [f"no red shows {exception}" for exception in EXCEPTIONS if exception not in shown]
    yield Compared("the exceptions the reds are to show", unshown, first.crate)


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


STOPPED_AT = ("ligature-outgoing", "build-tables", "replay-strings", "witness-rules", "replay-emitted")


def stopped(work: Path, verbs: Sequence[str] = STOPPED_AT) -> Iterator[tuple[str, list[str]]]:
    """Send the binary a SIGTERM while each of its kernels runs, over a build that passed and is aged (`_age`), and yield what is wrong with how it ended: another exit status, an answer, a kernel left alive, an earlier build's summary left to be read as this one's, `pipeline_summary.json` at all, a head committed when the stop came before any was, an earlier build's font left to be swept as this one's (`swept`), or a next build that does not pass."""
    spec = kernable()
    kernel = Kernel(work / "kernel")
    directory = work / "tables"
    still = gates_parity.digests(spec)
    with kernel.installed():
        for verb in verbs:
            shutil.rmtree(directory, ignore_errors=True)
            kernel.does({})
            first = crate_side(Case("before", spec, "run-1", still), directory, work)
            if first.red is not None:
                raise ParityError(f"the build before a stop went red: {first.red}")
            _age(directory)
            # Without a record the replay walks.
            (directory / run_build.REPLAY_SUMMARY).unlink()
            before = loose(directory)
            running = work / "running"
            running.unlink(missing_ok=True)
            noted = shlex.quote(str(running))
            kernel.does({verb: f"echo $$ >{noted}.new\nmv {noted}.new {noted}\nexec sleep 60\n"})
            write_request(Case("stopped", spec, "run-2", still, force=True), directory, work)
            process = _start(work / "request.json")
            with concurrent.futures.ThreadPoolExecutor(1) as pool:
                # It is watched and drained from its start, by the thread that reaps it, so this one never asks `process` for its status.
                ending = pool.submit(tables_parity.finish, process)
                while not running.exists() and not ending.done():
                    time.sleep(0.01)
                if not ending.done():
                    with contextlib.suppress(ProcessLookupError):
                        os.kill(process.pid, signal.SIGTERM)
                stdout, stderr, _, status = ending.result()
            after = loose(directory)
            wrong = []
            if not running.exists():
                wrong.append("the kernel was never seen to run")
            elif _alive(int(running.read_text())):
                wrong.append("its kernel is still a process")
            if status != 128 + signal.SIGTERM or "ams-build: stopped by SIGTERM" not in stderr or stdout:
                wrong.append(f"it exited {status} with {stdout[:80]!r}: {stderr}")
            if verb == "ligature-outgoing":
                if after != before:
                    wrong.append("it changed the directory")
            else:
                wrong += [
                    f"it left an earlier build's {name}" for name in WITHDRAWN if after.get(name) == _EARLIER
                ]
                if PIPELINE_SUMMARY in after:
                    wrong.append(f"it left {PIPELINE_SUMMARY}")
            if verb == "build-tables":
                wrong += [
                    f"it left another {name} than the last build's"
                    for name, digest in before.items()
                    if name.startswith("windows-") and after.get(name) != digest
                ]
            if swept(directory, "run-2") == SWEEPS_EARLIER:
                wrong.append(f"a conformance sweep by hand {SWEEPS_EARLIER}")
            kernel.does({})
            again = crate_side(Case("after", spec, "run-3", still), directory, work)
            if again.red is not None:
                wrong.append(f"the next build went red: {again.red}")
            yield f"a SIGTERM during {verb}", wrong


def live(build: Path, work: Path) -> Iterator[Compared]:
    """Compare over two clones of the build directory `build`, as the module docstring says. `work` is a directory with nothing in it (`harness.emptied`)."""
    spec = spec_load.load_default_spec()
    runes = fingerprint.rune_digests(run_build.REPO_ROOT)
    kernel = Kernel(work / "kernel")
    directories = (work / "live-python", work / "live-crate")
    with kernel.installed():
        kernel.does({"build-tables": _says("the comparison over a build directory builds no tables")})
        dump = hashlib.sha256(kernel_io.spec_bytes(spec)).hexdigest()
        structure = run_build.table_build_record(spec, THREADS).structure
        lines = run_build.table_reuse_lines(dump, conform.SETTLEMENT_CONFIGS, structure)
        first, second = directories
        landing.clone_tree(build, first)
        for path in first.iterdir():
            # A build's own outputs are files; a directory there is another step's.
            if path.is_dir():
                shutil.rmtree(path)
        tables_parity._edit_record(first, lambda document: document.update(lines=lines))
        record = gates_parity._live_record(first, runes)
        # A clone of the first: `build` may be another build's by the time it is read again.
        landing.clone_tree(first, second)
        stamp = table_module.windows_head(directories[0], "default").stamps[table_module.INPUTS_STAMP]
        for label, moved in (
            ("as its record narrows it", ()),
            ("with one rune moved", (gates_parity.LIVE_MOVED,)),
        ):
            named = {rune: "0" * 64 if rune in moved else digest for rune, digest in runes.items()}
            narrowed = gates_parity.plan(
                spec, directories[1], work / "plan", named, stamp=stamp, structure=record["structure"]
            )
            families = narrowed["families"]
            if families is None or len(families) > gates_parity.MOST_LIVE_FAMILIES:
                raise ParityError(f"{label}, the replay would walk {families or 'every text'}")
            case = Case(
                f"{label}, {len(families)} families",
                spec,
                f"run-live-{len(moved)}",
                named,
                structure=record["structure"],
                reused=True,
            )
            yield compare(case, *directories, work, parts_kept=True)
            stamp = case.stamp


def _shown(peaks: Mapping[str, Any]) -> str:
    """The binary's peaks and its kernels', each resident and then footprint, in megabytes."""

    def megabytes(held: Mapping[str, Any]) -> str:
        return "/".join(
            "?" if held[name] is None else f"{held[name] / 1e6:.0f}" for name in ("resident", "footprint")
        )

    named = [(child, peaks[child]) for child in ("driver", "outgoing", "tables", "replay", "witnesses")]
    walks = peaks["walks"].values()
    if walks:
        named.append(("largest walk", max(walks, key=lambda held: held["resident"] or 0)))
    return ", ".join(f"{child} {megabytes(held)}" for child, held in named if held is not None)


def _report(name: str, compared: Compared) -> bool:
    red = compared.crate.red
    ended = "reused" if compared.crate.reused else "built"
    if red is not None:
        ended = f"red: {red.stage}, {red.name or 'failed'}"
    verdict = "same" if not compared.differences else "DIFFERS"
    if compared.swept is not None:
        ended += f"; --conform-only {compared.swept}"
    print(f"{name}, {compared.label}: {verdict} ({ended}; MB: {_shown(compared.crate.peaks)})", flush=True)
    for line in compared.differences:
        print(f"  {line}")
    return bool(compared.differences)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m engine.tools.run_parity", description=__doc__)
    parser.add_argument("--out", type=Path, required=True, help="where each side's files are written")
    parser.add_argument("--alphabet", action="append", help="one of the alphabets by its name, or its runes")
    parser.add_argument("--build", type=Path, help="a build directory to compare over clones of, read only")
    options = parser.parse_args(argv)
    out = options.out.resolve()
    read = [path for path in (options.build, spec_load.DEFAULT_RUNES_DIR) if path is not None]
    for held in read:
        try:
            harness.refuse_overlap(held, out)
        except ValueError as error:
            parser.error(f"{held} and --out overlap: {error}")
    known = alphabets()
    names = options.alphabet or ([] if options.build is not None else known)
    unknown = [name for name in names if name not in known]
    if unknown:
        parser.error(f"no such alphabet: {unknown[0]} (of {'; '.join(known)})")
    build_exec.ensure_built()
    failed = False

    def own(name: str) -> Path:
        try:
            return harness.emptied(out / name, *read)
        except ValueError as error:
            parser.error(str(error))

    for place, name in enumerate(names):
        for compared in run_sequence(name, alphabet_spec(name), own(f"alphabet-{place}")):
            failed |= _report(name, compared)
    if not options.alphabet and options.build is None:
        for compared in run_reds(own("reds")):
            failed |= _report("reds", compared)
        for label, wrong in stopped(own("stopped")):
            failed |= bool(wrong)
            print(f"{label}: {'as specified' if not wrong else 'WRONG'}", flush=True)
            for line in wrong:
                print(f"  {line}")
    if options.build is not None:
        for compared in live(options.build.resolve(), own("live")):
            failed |= _report("live", compared)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
