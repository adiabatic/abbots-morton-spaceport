"""Hold `ams-build table-gates` (`engine/build-rs/src/table_gates.rs`) and `ams-build ligature-outgoing` (`engine/build-rs/src/outgoing.rs`), whose module docs specify the requests, the runs, the lines and the answers, to the Python they stand beside: `run_build._run_table_gates`, with its three stages, and `ligature_outgoing_check.validate_ligature_outgoing`.

Over the same tables, the same shipped order and the same last record, the two write the same `replay_summary.json`, `witness_summary.json` and `emitted_order_summary.json` byte for byte, count the same writes, print the same lines but for the seconds and the peaks, and end with the same finding or the same failure. Over the same spec they answer the same imports digest, rune closure and replay families (`--plan`). Over the same rune files they answer the same outgoing mappings, windows and configurations, or the same refusal.

`gates_python` and `gates_crate` each run one `Case` over a directory of its own and return a `Side`. `alphabet_cases` are the cases of one alphabet, run on copies of tables this tool builds: every text walked, nothing moved, one rune moved, a last record that is no base, and tables, certificates and orders doctored so that each stage finds something or fails. The Python's walks run one at a time, since its summary lists whichever walks ended before the finding, and the crate's lists the ones before it in the configurations' order, which at that width are the same. `outgoing_cases` are the calls `engine/test_ligature_outgoing_check.py` makes of the check, each recorded with its spec, its declarations and its canned answers, and `outgoing_differences` runs one on both sides. Where the crate refuses tables the Python hands its kernel, the settlement tables that are not their head lines', a case names both ends (`Case.strict`).

`uv run python -m engine.tools.table_gates_parity --out <scratch>` runs the mini fixture, every alphabet of the fault kit's manifest and the outgoing cases, and exits 1 on any difference. `--build <directory>` compares over two clones of a build directory instead, which it only reads, the second made of the first so that both hold the same record and stamps: the replay as the directory's own record narrows it, and again with one rune moved. A record that is no base for that is refused, so no such run walks every text. Each run of the binary is watched and killed past its time or its memory (`engine/tools/parity_harness.py`).
"""

from __future__ import annotations

import argparse
import collections
import contextlib
import copy
import dataclasses
import gzip
import inspect
import io
import json
import re
import shutil
import subprocess
import sys
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from engine.pipeline import (
    build_exec,
    conform,
    fingerprint,
    fixtures,
    kernel_exec,
    kernel_io,
    ligature_outgoing_check,
    row_delta,
    run_build,
    spec_load,
    witness,
)
from engine.pipeline import table as table_module
from engine.pipeline.model import ResolvedSpec
from engine.pipeline.settle import SettleError
from engine.tools import parity_harness as harness
from engine.tools import table_build_parity
from engine.tools.table_build_parity import WATCH_RESIDENT_LIMIT, WATCH_SECONDS, alphabet_spec, alphabets

GATES_FORMAT = "ams-table-gates-request/1"
GATES_ANSWER = "ams-table-gates/1"
PLAN_ANSWER = "ams-table-gates-plan/1"
OUTGOING_FORMAT = "ams-ligature-outgoing-request/1"
OUTGOING_ANSWER = "ams-ligature-outgoing/1"
SUMMARIES = (run_build.REPLAY_SUMMARY, "witness_summary.json", run_build.EMITTED_ORDER_SUMMARY)
STAMP = "gates-parity"
STRUCTURE = "5" * 64
REPLAY_THREADS = 2
GRACE_SECONDS = 20.0
# The exceptions a finding is; every other one is a stage that did not run to its end.
FINDINGS = (SystemExit, conform.WitnessError)
# The most families a comparison over a build directory walks, of the whole alphabet's.
MOST_LIVE_FAMILIES = 8
# The rune a comparison over a build directory moves.
LIVE_MOVED = "qsZoo"


# How the kernel names the dump it reads, at the head of a message.
_SPEC_PATH = re.compile(r"ams-kernel: (?:/dev/fd/[0-9]+|\S+/spec\.json): ")
# A line a shipped-order walk of one configuration prints.
_WALK_LINE = re.compile(r"\[t\] (?:emitted_order|replay_emitted)\[(?P<config>[^\]]+)\] ")
_WALK_TOTAL = "[t] replay_emitted_total "


class ParityError(RuntimeError):
    """A run whose answer or exit is not what the module docs specify, or a case that does not do what it is made to."""


@dataclass
class Side:
    """What one side came to: the finding, as its exception's name and message, or the failure's message; the lines it printed; how it counted its writes; the bytes of each summary there afterwards; and what each stage came to, as the crate's answer names it, or None for a failure, which the crate gives no answer for."""

    finding: tuple[str, str] | None
    failure: str | None
    lines: list[str]
    counts: list[str]
    summaries: dict[str, bytes]
    stages: dict[str, str] | None = None


@dataclass
class Case:
    """One run of the gates: what is done to each side's directory before it, what is done to the shipped order, the runes' digests, and how it ends: `pass`, or the finding's or the failure's phrase."""

    label: str
    runes: Mapping[str, str]
    prepare: Callable[[Path], object] | None = None
    order: Callable[[run_build.ShippedOrder], run_build.ShippedOrder | None] = lambda shipped: shipped
    ends: str = "pass"
    # The scope the replay's line gives, or None where it is not held.
    scope: str | None = "full"
    # The configuration whose walk does not pass, for a case where one does not: the crate takes up none after it has ended, and the Python walks them all.
    stops: str | None = None
    # The phrase of the crate's own failure, for tables it refuses before any kernel starts and the Python does not: `ends` is then the Python's end alone.
    strict: str | None = None


def digests(spec: ResolvedSpec, moved: Sequence[str] = ()) -> dict[str, str]:
    """A digest for each rune of `spec`, another one for each of `moved`."""
    return {name: ("b" if name in moved else "a") * 64 for name in sorted(spec.runes)}


def _seconds(**kernel: float) -> dict[str, float]:
    return {
        **{name: min(limit, WATCH_SECONDS) for name, limit in kernel.items()},
        "relink": WATCH_SECONDS,
        "grace": GRACE_SECONDS,
    }


def gates_request(
    spec: ResolvedSpec,
    spec_path: Path,
    directory: Path,
    stamp: str,
    structure: str,
    runes: Mapping[str, str],
    shipped: Path | None,
) -> dict[str, Any]:
    """The binary's request for the gates `_run_table_gates` runs over `directory`, its dump at `spec_path`."""
    configs = list(conform.SETTLEMENT_CONFIGS)
    return {
        "format": GATES_FORMAT,
        "kernel": str(kernel_exec.BINARY),
        "relink_lock": str(kernel_exec.LOCK_PATH),
        "spec": str(spec_path),
        "directory": str(directory),
        "configs": configs,
        "settlement_configs": configs,
        "inputs": stamp,
        "structure": structure,
        "runes": dict(runes),
        "max_length": run_build.REPLAY_MAX_LENGTH,
        "shipped": None if shipped is None else str(shipped),
        "threads": {"replay": REPLAY_THREADS, "witnesses": 1, "walks": 1},
        "modes": list(kernel_exec.settlement_flags()),
        "seconds": _seconds(
            replay=kernel_exec.replay_timeout(
                symbols=len(conform.spec_alphabet(spec)),
                max_length=run_build.REPLAY_MAX_LENGTH,
                configs=len(configs),
                threads=REPLAY_THREADS,
                last=False,
            ),
            witnesses=kernel_exec.TIMEOUT,
            walk=kernel_exec.TIMEOUT,
        ),
    }


def shipped_bytes(shipped: run_build.ShippedOrder) -> bytes:
    """The shipped order as `after-tables` writes it (`Shipped::write` in `engine/build-rs/src/after_tables.rs`)."""
    header = {
        "format": "ams-shipped-order/1",
        "order": len(shipped.order),
        "contexts": [[config, len(text)] for config, text in shipped.contexts.items()],
    }
    line = json.dumps(header, separators=(",", ":")).encode() + b"\n"
    return b"".join([line, shipped.order, *shipped.contexts.values()])


def _start(verb: str, arguments: Sequence[str]) -> subprocess.Popen:
    build_exec.ensure_built()
    return build_exec.spawn([verb, *arguments], stdin=subprocess.DEVNULL)


def _answer(stdout: bytes, form: str, keys: Sequence[str]) -> dict[str, Any]:
    """The one line of JSON a run answered, held to its format and its keys in order."""
    text = stdout.decode()
    try:
        answer = json.loads(text)
    except ValueError:
        answer = None
    if (
        not isinstance(answer, dict)
        or text.count("\n") != 1
        or not text.endswith("\n")
        or tuple(answer) != tuple(keys)
        or answer["format"] != form
    ):
        raise ParityError(f"the binary answered what its module docs do not specify: {text[:300]!r}")
    return answer


def _failure(stderr: str) -> tuple[str, list[str]]:
    """The message of a run that exited 1, and the lines before it."""
    lines = stderr.splitlines()
    place = next((at for at, line in enumerate(lines) if line.startswith("ams-build: ")), None)
    if place is None:
        raise ParityError(f"a run failed and said nothing: {stderr[:300]!r}")
    return "\n".join(lines[place:]).removeprefix("ams-build: "), lines[:place]


def told(text: str, directory: Path) -> str:
    """`text` with the paths the two sides name differently masked: the directory, and the spec dump, a temporary file the Python hands the kernel and a pipe the crate does."""
    return _SPEC_PATH.sub("ams-kernel: <spec>: ", text.replace(str(directory), "<tables>"))


def _summaries(directory: Path) -> dict[str, bytes]:
    return {
        name: told((directory / name).read_bytes().decode(), directory).encode()
        for name in SUMMARIES
        if (directory / name).exists()
    }


def gates_crate(
    spec: ResolvedSpec,
    directory: Path,
    work: Path,
    runes: Mapping[str, str],
    shipped: run_build.ShippedOrder | None,
    *,
    stamp: str = STAMP,
    structure: str = STRUCTURE,
    seconds: float = WATCH_SECONDS,
    most_bytes: int = WATCH_RESIDENT_LIMIT,
) -> Side:
    """Run the gates through the binary over `directory`."""
    request_path = write_request(spec, directory, work, runes, shipped, stamp=stamp, structure=structure)
    counts = work / "counts"
    with harness.counting(counts):
        stdout, stderr, _, status = table_build_parity.finish(
            _start("table-gates", ["--timings", str(request_path)]), seconds=seconds, most_bytes=most_bytes
        )
    if status not in (0, 1):
        raise ParityError(f"table-gates exited {status}: {stderr}")
    finding = failure = stages = None
    lines = stderr.splitlines()
    if status == 1:
        failure, lines = _failure(stderr)
        failure = told(failure, directory)
        if stdout:
            raise ParityError(f"table-gates failed and answered {stdout[:300]!r}")
    else:
        answer = _answer(
            stdout, GATES_ANSWER, ("format", "refused", "stages", "lines", "replay", "witnesses", "driver")
        )
        if answer["refused"] is not None:
            refused = answer["refused"]
            finding = (refused["class"], told(refused["message"], directory))
        stages = answer["stages"]
        if sorted(answer["lines"]) != sorted(line for line in lines if line.startswith("[t] ")):
            raise ParityError(f"table-gates answered other lines than it printed: {answer['lines']!r}")
    return Side(finding, failure, lines, table_build_parity.counted(counts), _summaries(directory), stages)


def write_request(
    spec: ResolvedSpec,
    directory: Path,
    work: Path,
    runes: Mapping[str, str],
    shipped: run_build.ShippedOrder | None,
    *,
    stamp: str = STAMP,
    structure: str = STRUCTURE,
) -> Path:
    """Write the binary's request over `directory`, its dump and its shipped order under `work`, and return where it is."""
    work.mkdir(parents=True, exist_ok=True)
    (work / "spec.json").write_bytes(kernel_io.spec_bytes(spec))
    order = None
    if shipped is not None:
        order = work / "shipped"
        order.write_bytes(shipped_bytes(shipped))
    path = work / "request.json"
    request = gates_request(spec, work / "spec.json", directory, stamp, structure, runes, order)
    path.write_text(json.dumps(request))
    return path


def read_tables(directory: Path) -> dict[str, tuple]:
    """Every settlement configuration's table as its head line gives it, in the form `build_tables` returns them."""
    return {
        config: (table_module.read_windows_head(directory, config)[1],)
        for config in conform.SETTLEMENT_CONFIGS
    }


def gates_python(
    spec: ResolvedSpec,
    directory: Path,
    work: Path,
    runes: Mapping[str, str],
    shipped: run_build.ShippedOrder | None,
    *,
    stamp: str = STAMP,
    structure: str = STRUCTURE,
) -> Side:
    """Run `run_build._run_table_gates` over `directory`, its walks one at a time."""
    work.mkdir(parents=True, exist_ok=True)
    tables = read_tables(directory)
    state = run_build._TableGateState()
    handoff = run_build.ShippedHandoff()
    handoff.give(shipped)
    printed = io.StringIO()
    counts = work / "counts"
    with (
        harness.counting(counts),
        harness.replaced(run_build, "replay_structure_stamp", lambda _spec: structure),
        harness.replaced(fingerprint, "rune_digests", lambda _root: dict(runes)),
        harness.replaced(run_build, "_core_bound_threads", lambda _count: 1),
        harness.replaced(run_build, "record_pool", lambda *_args, **_rest: None),
        contextlib.redirect_stdout(printed),
        contextlib.redirect_stderr(printed),
    ):
        run_build._run_table_gates(
            spec, tables, directory, stamp, run_build.Packing(1), REPLAY_THREADS, state, handoff
        )
    if state.pack_red is not None:
        raise ParityError(f"the packing of nothing failed: {state.pack_red}")
    red = state.chain_red or state.emitted_red
    finding = failure = None
    if isinstance(red, FINDINGS):
        finding = (type(red).__name__, told(str(red), directory))
    elif red is not None:
        failure = told(str(red), directory)
    return Side(
        finding,
        failure,
        printed.getvalue().splitlines(),
        table_build_parity.counted(counts),
        _summaries(directory),
        None if failure is not None else stages_of(state, walks=shipped is not None),
    )


def stages_of(state: run_build._TableGateState, *, walks: bool) -> dict[str, str]:
    """What each stage of gates that ended as `state` came to, in the crate's words, where the chain of the replay and the witnesses ended clean or with a finding: the replay's is a `SystemExit`, after which the witnesses do not run, and the witnesses' a `WitnessError`. `walks` is whether there was a shipped order to walk."""
    replayed = not isinstance(state.chain_red, SystemExit)
    walked = "passed"
    if not walks:
        walked = "not run"
    elif state.emitted_red is not None:
        walked = "refused" if isinstance(state.emitted_red, FINDINGS) else "failed"
    return {
        "replay": "passed" if replayed else "refused",
        "witnesses": "not run" if not replayed else "passed" if state.chain_red is None else "refused",
        "shipped_order": walked,
    }


def _walked_until(lines: Sequence[str], stops: str) -> list[str]:
    """The Python's `lines` without those of the walks after the configuration `stops`, each of which prints one total."""
    configs = conform.SETTLEMENT_CONFIGS
    later = configs[configs.index(stops) + 1 :]
    kept, dropped = [], 0
    for line in lines:
        walk = _WALK_LINE.match(line)
        if walk is None or walk["config"] not in later:
            kept.append(line)
        else:
            dropped += line.startswith("[t] replay_emitted[")
    totals = [line for line in kept if line.startswith(_WALK_TOTAL)]
    for line in totals[len(totals) - dropped :]:
        kept.remove(line)
    return kept


def side_differences(python: Side, crate: Side, stops: str | None = None) -> list[str]:
    """What the two sides differ in, where the crate starts no walk after the configuration `stops`. The lines are compared in no order, since the walks run beside the replay."""
    if stops is not None:
        python = dataclasses.replace(python, lines=_walked_until(python.lines, stops))

    def lines(side: Side) -> list[str]:
        return sorted(harness.masked(line) for line in side.lines)

    pairs = [
        ("finding", python.finding, crate.finding),
        ("failure", python.failure, crate.failure),
        ("stages", python.stages, crate.stages),
        ("lines", lines(python), lines(crate)),
        ("counts", python.counts, crate.counts),
        *((name, python.summaries.get(name), crate.summaries.get(name)) for name in SUMMARIES),
    ]
    return [f"{what}: Python {ours!r}, crate {theirs!r}" for what, ours, theirs in pairs if ours != theirs]


def case_differences(case: Case, side: Side) -> list[str]:
    """What is wrong with how `case` ended, for a case that does not reach what it is made to."""
    found = side.finding[1] if side.finding is not None else side.failure
    wrong = []
    if (found is None) != (case.ends == "pass") or (found is not None and case.ends not in found):
        wrong.append(f"the case is made to end with {case.ends!r}, and ended with {found!r}")
    if case.scope is not None and not any(f"scope={case.scope} " in line for line in side.lines):
        wrong.append(f"the replay's scope is not {case.scope}")
    return wrong


def strict_differences(case: Case, python: Side, crate: Side) -> list[str]:
    """What is wrong with how a case the crate refuses by itself ended: the Python as the case says, and the crate as it says too, with no summary written over tables that had none."""
    wrong = case_differences(case, python)
    if case.strict is None or crate.failure is None or case.strict not in crate.failure or crate.summaries:
        wrong.append(f"the crate is made to fail with {case.strict!r} and write nothing: {crate!r}")
    return wrong


def plan(
    spec: ResolvedSpec, directory: Path, work: Path, runes: Mapping[str, str], **rest: Any
) -> dict[str, Any]:
    """What the binary answers the replay would walk."""
    path = write_request(spec, directory, work, runes, None, **rest)
    stdout, stderr, _, status = table_build_parity.finish(_start("table-gates", ["--plan", str(path)]))
    if status != 0:
        raise ParityError(f"table-gates --plan exited {status}: {stderr}")
    return _answer(stdout, PLAN_ANSWER, ("format", "imports", "families", "closure"))


def plan_differences(
    spec: ResolvedSpec,
    directory: Path,
    work: Path,
    runes: Mapping[str, str],
    *,
    stamp: str = STAMP,
    structure: str = STRUCTURE,
) -> list[str]:
    """What `--plan` answers other than the Python over `directory`: the imports digest, the closure and the families."""
    answer = plan(spec, directory, work, runes, stamp=stamp, structure=structure)
    imports = run_build.imports_digest(read_tables(directory))
    record = run_build.read_replay_record(directory)
    closure = {name: sorted(reads) for name, reads in spec_load.rune_closure(spec).items()}
    pairs = [
        ("imports", imports, answer["imports"]),
        (
            "families",
            run_build.replay_families(spec, record, structure, runes, imports),
            answer["families"],
        ),
        ("closure", closure, answer["closure"]),
    ]
    return [f"{what}: Python {ours!r}, crate {theirs!r}" for what, ours, theirs in pairs if ours != theirs]


def rewrite_head(directory: Path, config: str, edit: Callable[[dict[str, Any]], None]) -> None:
    """Edit one configuration's head line and commit the head file it packs to, as a build that wrote that line would leave it."""
    path = table_module.windows_head_file(directory, config)
    line = gzip.decompress(path.read_bytes())
    marker, body = line[: len(table_module.WINDOWS_MARKER)], line[len(table_module.WINDOWS_MARKER) :]
    document = json.loads(body)
    edit(document)
    path.write_bytes(gzip.compress(marker + json.dumps(document, separators=(",", ":")).encode() + b"\n"))
    head_path = table_module.windows_head_path(directory, config)
    head = json.loads(head_path.read_text())
    head["stamps"][table_module.HEAD_FILE_STAMP].update(
        size=path.stat().st_size, sha256=row_delta.file_sha256(path)
    )
    head_path.write_text(json.dumps(head, indent=1) + "\n")


def _settlement_rows(directory: Path, config: str, edit: Callable[[list[str]], None]) -> None:
    path = directory / f"settlement-{config}.tsv"
    lines = path.read_text().splitlines(keepends=True)
    head, rows = lines[:2], lines[2:]
    edit(rows)
    path.write_text("".join([*head, *rows]))


def _settles_differently(directory: Path, config: str) -> None:
    """Give the first rule another outcome (`_other_outcome`) in the settlement table and in the head line, as a build that made that table would."""
    outcome = ""

    def edit(rows: list[str]) -> None:
        nonlocal outcome
        _other_outcome(rows)
        outcome = rows[0].split("\t")[6]

    _settlement_rows(directory, config, edit)
    rewrite_head(directory, config, lambda document: document["rules"][0].__setitem__(6, outcome))


def _other_outcome(rows: list[str]) -> None:
    """Give the first rule the outcome of the first rule that has another one for the same input, or a made-up one."""
    first = rows[0].split("\t")
    others = (row.split("\t") for row in rows[1:])
    first[6] = next((row[6] for row in others if row[0] == first[0] and row[6] != first[6]), first[0] + ".no")
    rows[0] = "\t".join(first)


def _record(directory: Path, **changed: Any) -> None:
    path = directory / run_build.REPLAY_SUMMARY
    record = json.loads(path.read_text())
    record.update(changed)
    path.write_text(json.dumps(record, indent=2) + "\n")


def _poisoned(shipped: run_build.ShippedOrder) -> run_build.ShippedOrder:
    """The order with a rule first that answers its first rule's input with an outcome no table wrote."""
    lines = shipped.order.decode().splitlines(keepends=True)
    fields = lines[2].split("\t")
    bogus = [fields[0], "-", "-", "-", "-", "-", f"{fields[0]}.perturbed", *fields[7:]]
    return dataclasses.replace(shipped, order="".join([*lines[:2], "\t".join(bogus), *lines[2:]]).encode())


def _certificate(
    place: int | None, tokens: Callable[[list[str]], list[str]]
) -> Callable[[dict[str, Any]], None]:
    """An edit of a head line's certificates: the one at `place`, or every one."""

    def edit(document: dict[str, Any]) -> None:
        held = document["certificates"]
        for at in range(len(held)) if place is None else [place]:
            held[at] = tokens(held[at])

    return edit


def alphabet_cases(spec: ResolvedSpec) -> Iterator[tuple[bool, Case]]:
    """The cases of one alphabet, each with whether it runs over what the case before it left rather than over fresh copies of the tables."""
    still = digests(spec)
    name = sorted(spec.runes)[0]
    config = conform.SETTLEMENT_CONFIGS[1]
    yield False, Case("every text", still)
    yield True, Case("nothing moved", still, scope="narrowed")
    yield True, Case("one rune moved", digests(spec, [name]), scope="narrowed")
    for label, changed in (
        ("a record of another format", {"format": "ams-replay/0"}),
        ("a record that failed", {"pass": False}),
        ("a record of another structure", {"structure": "6" * 64}),
        ("a record of other imports", {"imports": "7" * 64}),
        ("a record of a rune the spec has not", {"runes": {**still, "qsNowhere": "a" * 64}}),
        ("a record whose runes are a list", {"runes": []}),
    ):
        yield True, Case(
            label, still, prepare=lambda directory, changed=changed: _record(directory, **changed)
        )
    yield (
        True,
        Case(
            "a record that does not read",
            still,
            prepare=lambda directory: (directory / run_build.REPLAY_SUMMARY).write_text("{"),
        ),
    )
    yield False, Case("no shipped order", still, order=lambda _shipped: None)
    yield (
        False,
        Case(
            "a rule that settles differently",
            still,
            prepare=lambda directory: _settles_differently(directory, config),
            ends="the string replay found the tables incomplete: ",
        ),
    )
    yield (
        False,
        Case(
            "a settlement table that is not its head line's",
            still,
            prepare=lambda directory: _settlement_rows(directory, config, _other_outcome),
            ends="the string replay found the tables incomplete: ",
            strict="does not hold the rules its configuration's head line holds",
        ),
    )
    yield (
        False,
        Case(
            "a table with no settlement file",
            still,
            prepare=lambda directory: (directory / f"settlement-{config}.tsv").unlink(),
            ends="the kernel exited 1 on replay-strings: ",
            strict=f"settlement-{config}.tsv: No such file",
            scope=None,
        ),
    )
    yield (
        False,
        Case(
            "a certificate of another letter",
            still,
            prepare=lambda directory: rewrite_head(
                directory, config, _certificate(0, lambda _tokens: ["space"])
            ),
            ends="1 rule(s) whose certificate does not fire them; see <tables>/witness_summary.json",
        ),
    )
    yield (
        False,
        Case(
            "certificates of no rune",
            still,
            prepare=lambda directory: [
                rewrite_head(directory, held, _certificate(None, lambda _tokens: ["qsNowhere"]))
                for held in conform.SETTLEMENT_CONFIGS
            ],
            ends="rule(s) whose certificate does not fire them",
        ),
    )
    yield (
        False,
        Case(
            "a certificate too few",
            still,
            prepare=lambda directory: rewrite_head(
                directory, config, lambda document: document["certificates"].pop()
            ),
            ends="1 rule(s) whose certificate does not fire them",
        ),
    )
    yield (
        False,
        Case(
            "guard certificates",
            still,
            prepare=lambda directory: rewrite_head(
                directory,
                config,
                _certificate(
                    None,
                    lambda tokens: (
                        tokens
                        if tokens[:1] == [witness.GUARD_MARKER]
                        else [witness.GUARD_MARKER, config, *tokens]
                    ),
                ),
            ),
        ),
    )
    yield (
        False,
        Case(
            "guard certificates of no configuration",
            still,
            prepare=lambda directory: rewrite_head(
                directory, config, _certificate(0, lambda tokens: [witness.GUARD_MARKER, "ss09", *tokens])
            ),
            ends="1 rule(s) whose certificate does not fire them",
        ),
    )
    yield (
        False,
        Case(
            "an order that answers a row differently",
            still,
            order=_poisoned,
            ends="the shipped settlement order answers a row differently from its table: ",
        ),
    )
    yield (
        False,
        Case(
            "a later configuration's table the order answers differently",
            still,
            prepare=lambda directory: _settles_differently(directory, config),
            order=_poisoned,
            ends="the string replay found the tables incomplete: ",
        ),
    )
    yield (
        False,
        Case(
            "a missing part",
            still,
            prepare=lambda directory: (
                directory / table_module.windows_head(directory, config).base.name
            ).unlink(),
            ends=".base is missing",
            stops=config,
        ),
    )
    yield (
        False,
        Case(
            "a part cut short",
            still,
            prepare=lambda directory: _cut(
                directory / table_module.windows_head(directory, config).base.name
            ),
            ends="bytes its head records",
            stops=config,
        ),
    )


def _cut(path: Path) -> None:
    path.write_bytes(path.read_bytes()[:-1])


def in_memory_order(spec: ResolvedSpec, tables: Mapping[str, tuple]) -> run_build.ShippedOrder:
    """The shipped order over tables held in memory (`fixtures.emitted_order_tsv`)."""
    return run_build.ShippedOrder(
        fixtures.emitted_order_tsv(spec, tables).encode(),
        {config: fixtures.emitted_context_tsv(spec, config, tables[config][0]).encode() for config in tables},
    )


def run_alphabet(
    name: str, spec: ResolvedSpec, work: Path, *, only: Callable[[Case], bool] = lambda _case: True
) -> Iterator[tuple[str, list[str]]]:
    """Build one alphabet's tables, run `alphabet_cases` over copies of them on both sides, and yield what differs in each; then hold `--plan` to the Python for each rune moved alone. `only` picks among the cases that run over fresh copies. `work` is a directory with nothing in it (`harness.emptied`)."""
    built = work / "built"
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        tables, _ = run_build.build_tables(spec, built, STAMP, REPLAY_THREADS)
    shipped = in_memory_order(spec, tables)
    sides = [work / "python", work / "crate"]
    ran = False
    for carried, case in alphabet_cases(spec):
        ran = ran if carried else only(case)
        if not ran:
            continue
        for directory in sides:
            if not carried:
                shutil.rmtree(directory, ignore_errors=True)
                shutil.copytree(built, directory)
            if case.prepare is not None:
                case.prepare(directory)
        order = case.order(shipped)
        python = gates_python(spec, sides[0], work / "python-work", case.runes, order)
        crate = gates_crate(spec, sides[1], work / "crate-work", case.runes, order)
        if case.strict is not None:
            yield case.label, strict_differences(case, python, crate)
            continue
        yield case.label, side_differences(python, crate, case.stops) + case_differences(case, crate)
    directory = work / "planned"
    shutil.copytree(built, directory)
    first = gates_python(spec, directory, work / "python-work", digests(spec), None)
    if first.finding or first.failure:
        raise ParityError(f"{name}: the tables of the plan did not pass: {first.finding or first.failure}")
    differences = []
    for moved in [[], *([rune] for rune in sorted(spec.runes))]:
        differences += plan_differences(spec, directory, work / "plan", digests(spec, moved))
    yield "each rune moved alone, planned", differences


def _live_record(directory: Path, runes: Mapping[str, str]) -> dict[str, Any]:
    record = run_build.read_replay_record(directory)
    if record is None or not record.get("pass") or not isinstance(record.get("structure"), str):
        raise ParityError(f"{directory} holds no record of a green replay, so a replay would walk every text")
    if record.get("runes", {}).keys() != runes.keys():
        raise ParityError(f"{directory}'s record names other runes than this checkout has")
    return record


def live(build: Path, work: Path) -> Iterator[tuple[str, list[str]]]:
    """Compare over two clones of the build directory `build`, whose own record narrows the replay, under that record's structure stamp: once as the record and the rune files on disk narrow it, and once with one more rune moved, the glyph chain of this checkout making the shipped order. `work` is a directory with nothing in it (`harness.emptied`)."""
    spec = spec_load.load_default_spec()
    runes = fingerprint.rune_digests(run_build.REPO_ROOT)
    sides = [work / "live-python", work / "live-crate"]
    # The second side is a clone of the first: `build` may be another build's by the time it is read again.
    for source, directory in zip([build, sides[0]], sides):
        directory.mkdir()
        # The tables and the three summaries alone: the rest of a build directory is other steps'.
        for path in sorted(source.iterdir()):
            if path.name in SUMMARIES or run_build._TABLE_FILE.fullmatch(path.name):
                table_build_parity._clone_file(path, directory / path.name)
    structure = _live_record(sides[0], runes)["structure"]
    stamps = {
        table_module.windows_head(sides[0], config).stamps[table_module.INPUTS_STAMP]
        for config in conform.SETTLEMENT_CONFIGS
    }
    if len(stamps) != 1:
        raise ParityError(f"{build}'s heads carry {len(stamps)} stamps: a build is under way there")
    (stamp,) = stamps
    chain = work / "live-chain"
    chain.mkdir()
    handed: list[run_build.ShippedOrder | None] = []
    with contextlib.redirect_stdout(io.StringIO()):
        run_build._run_glyph_chain(
            spec,
            dict.fromkeys(conform.SETTLEMENT_CONFIGS, ()),
            chain,
            None,
            stamp,
            tables_dir=sides[0],
            ship=handed.append,
        )
    if len(handed) != 1 or handed[0] is None:
        raise ParityError("the glyph chain handed no shipped order over")
    for label, moved in (("as its record narrows it", ()), ("with one rune moved", (LIVE_MOVED,))):
        named = {rune: "0" * 64 if rune in moved else digest for rune, digest in runes.items()}
        answer = plan(spec, sides[1], work / "live-plan", named, stamp=stamp, structure=structure)
        families = answer["families"]
        if families is None or len(families) > MOST_LIVE_FAMILIES:
            raise ParityError(f"{label}, the replay would walk {families or 'every text'}")
        differences = plan_differences(
            spec, sides[1], work / "live-plan", named, stamp=stamp, structure=structure
        )
        python = gates_python(
            spec, sides[0], work / "live-python-work", named, handed[0], stamp=stamp, structure=structure
        )
        crate = gates_crate(
            spec, sides[1], work / "live-crate-work", named, handed[0], stamp=stamp, structure=structure
        )
        case = Case(label, named, scope="narrowed")
        differences += side_differences(python, crate) + case_differences(case, crate)
        yield f"{label}, {len(families)} families", differences


@dataclass
class OutgoingCase:
    """One call of the outgoing check: its spec, each ligature's declarations as its rune file gives them, and the canned answers it settles from, if any."""

    label: str
    spec: ResolvedSpec
    raws: dict[str, Any]
    answers: Any = None


@dataclass
class Outgoing:
    """What the check came to on one side: the exception's name, bucket and message, or the counts, the tokens of its line and the configurations."""

    refused: tuple[str, str | None, str] | None = None
    tokens: str = ""
    counts: tuple[int, int] | None = None
    configurations: list[str] = field(default_factory=list)
    overlays: list[str] = field(default_factory=list)


def outgoing_python(case: OutgoingCase, threads: int) -> Outgoing:
    try:
        summary = ligature_outgoing_check.validate_ligature_outgoing(
            case.spec, case.raws, threads=threads, answers=case.answers
        )
    except (ligature_outgoing_check.LigatureOutgoingError, SettleError) as error:
        return Outgoing((type(error).__name__, getattr(error, "bucket", None), str(error)))
    line = harness.masked(f"[t] ligature_outgoing 0.0s {summary.tokens()}")
    return Outgoing(
        None,
        line,
        (summary.mappings, summary.windows),
        list(summary.configurations),
        list(summary.overlay_configurations),
    )


def outgoing_crate(case: OutgoingCase, threads: int, work: Path, *, runes: Path | None = None) -> Outgoing:
    """Run the check through the binary, each ligature's declarations written as a rune file under `work`, or read from the rune files of `runes`."""
    work.mkdir(parents=True, exist_ok=True)
    if runes is None:
        runes = harness.emptied(work / "runes", spec_load.DEFAULT_RUNES_DIR)
        for name, raw in case.raws.items():
            # JSON is YAML, and quotes every string.
            (runes / f"{name}.yaml").write_text(json.dumps(raw))
    (work / "spec.json").write_bytes(kernel_io.spec_bytes(case.spec))
    request = {
        "format": OUTGOING_FORMAT,
        "kernel": str(kernel_exec.BINARY),
        "relink_lock": str(kernel_exec.LOCK_PATH),
        "spec": str(work / "spec.json"),
        "runes": str(runes),
        "configs": list(conform.ACCEPTANCE_CONFIGS),
        "threads": threads,
        "modes": list(kernel_exec.settlement_flags()),
        "seconds": _seconds(kernel=kernel_exec.TIMEOUT),
    }
    (work / "request.json").write_text(json.dumps(request))
    arguments = ["--timings", str(work / "request.json")]
    if case.answers is not None:
        (work / "answers.json").write_text(kernel_io.outgoing_answers_json(case.answers) + "\n")
        arguments.append(f"--settle-answers={work / 'answers.json'}")
    stdout, stderr, _, status = table_build_parity.finish(_start("ligature-outgoing", arguments))
    if status != 0:
        raise ParityError(f"ligature-outgoing exited {status}: {stderr}")
    answer = _answer(
        stdout,
        OUTGOING_ANSWER,
        (
            "format",
            "refused",
            "mappings",
            "windows",
            "configurations",
            "overlay_configurations",
            "lines",
            "kernel",
            "driver",
        ),
    )
    printed = ["[phase] ligature_outgoing", *answer["lines"]]
    if stderr.splitlines() != printed:
        raise ParityError(f"ligature-outgoing printed other lines than it answered: {stderr!r}")
    if answer["refused"] is not None:
        refused = answer["refused"]
        return Outgoing((refused["class"], refused["bucket"], refused["message"]))
    return Outgoing(
        None,
        harness.masked(answer["lines"][0]),
        (answer["mappings"], answer["windows"]),
        answer["configurations"],
        answer["overlay_configurations"],
    )


def outgoing_differences(
    case: OutgoingCase, work: Path, *, threads: int = 2, runes: Path | None = None
) -> list[str]:
    python = outgoing_python(case, threads)
    crate = outgoing_crate(case, threads, work, runes=runes)
    return [] if python == crate else [f"Python {python!r}, crate {crate!r}"]


def _real_alphabet() -> tuple[ResolvedSpec, dict[str, Any]]:
    paths = sorted(spec_load.DEFAULT_RUNES_DIR.glob("*.yaml"))
    values = spec_load.yaml_values([path.read_text() for path in paths])
    return spec_load.load_default_spec(), {path.stem: value for path, value in zip(paths, values)}


def outgoing_cases(*, alphabet: bool = True) -> list[OutgoingCase]:
    """Every call `engine/test_ligature_outgoing_check.py`'s tests make of the check, each test run with the check replaced by one that records what it is given and then makes the call, so a case that is added there is held here. Each has a label of its own: the test's name with its parameter, and the number of the call after the first of a test that makes several. Without `alphabet`, the ones over the real alphabet are left out."""
    from engine import test_ligature_outgoing_check as tests

    recorded: list[OutgoingCase] = []
    calls_of: collections.Counter[str] = collections.Counter()
    validate = ligature_outgoing_check.validate_ligature_outgoing
    label = ""

    def record(spec: ResolvedSpec, raws: Any, **rest: Any) -> Any:
        case = OutgoingCase(label, spec, copy.deepcopy(dict(raws)), rest.get("answers"))
        held = recorded[-1] if calls_of[label] else None
        # A test that runs one call at several widths makes one case.
        if held is None or held.spec is not spec or (held.raws, held.answers) != (case.raws, case.answers):
            calls_of[label] += 1
            if calls_of[label] > 1:
                case.label += f" ({calls_of[label]})"
            recorded.append(case)
        return validate(spec, raws, **rest)

    found = [(name, value) for name, value in vars(tests).items() if name.startswith("test_")]
    if alphabet:
        real = tests.TestTheRealAlphabet()
        found += [(name, getattr(real, name)) for name in dir(real) if name.startswith("test_")]
    real_alphabet = _real_alphabet() if alphabet else None
    with harness.replaced(tests, "validate_ligature_outgoing", record):
        for name, test in found:
            parameters = [
                parameter for parameter in inspect.signature(test).parameters if parameter != "self"
            ]
            marks = [mark for mark in getattr(test, "pytestmark", ()) if mark.name == "parametrize"]
            if parameters == ["alphabet"]:
                calls = [{"alphabet": real_alphabet}]
            elif marks:
                argument, values = marks[0].args
                calls = [{argument: value} for value in values]
            elif parameters:
                raise ParityError(f"{name} takes {parameters}, which nothing here gives it")
            else:
                calls = [{}]
            for call in calls:
                label = name + "".join(f"[{value}]" for value in call.values() if isinstance(value, str))
                test(**call)
    return recorded


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m engine.tools.table_gates_parity", description=__doc__)
    parser.add_argument(
        "--out", type=Path, required=True, help="where each side's tables and summaries are written"
    )
    parser.add_argument("--alphabet", action="append", help="mini, or a fault-kit alphabet's runes")
    parser.add_argument("--build", type=Path, help="a build directory to compare over a clone of, read only")
    options = parser.parse_args(argv)
    out = options.out.resolve()
    read = [path for path in (options.build, spec_load.DEFAULT_RUNES_DIR) if path is not None]
    for held in read:
        try:
            harness.refuse_overlap(held, out)
        except ValueError as error:
            parser.error(f"{held} and --out overlap: {error}")
    known = ["mini", *alphabets()]
    names = options.alphabet or ([] if options.build is not None else known)
    unknown = [name for name in names if name not in known]
    if unknown:
        parser.error(f"no such alphabet: {unknown[0]} (of {', '.join(known)})")
    build_exec.ensure_built()
    failed = False

    def own(name: str) -> Path:
        try:
            return harness.emptied(out / name, *read)
        except ValueError as error:
            parser.error(str(error))

    def report(name: str, label: str, differences: list[str]) -> None:
        nonlocal failed
        failed |= bool(differences)
        print(f"{name}, {label}: {'same' if not differences else 'DIFFERS'}", flush=True)
        for line in differences:
            print(f"  {line}")

    for place, name in enumerate(names):
        for label, differences in run_alphabet(name, alphabet_spec(name), own(f"alphabet-{place}")):
            report(name, label, differences)
    if options.build is not None:
        for label, differences in live(options.build.resolve(), own("live")):
            report("live", label, differences)
    if not options.alphabet:
        spec, raws = _real_alphabet()
        work = own("outgoing")
        case = OutgoingCase("the rune files", spec, raws)
        differences = outgoing_differences(case, work, runes=spec_load.DEFAULT_RUNES_DIR)
        report("outgoing", case.label, differences)
        if options.build is None:
            for case in outgoing_cases():
                report("outgoing", case.label, outgoing_differences(case, work))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
