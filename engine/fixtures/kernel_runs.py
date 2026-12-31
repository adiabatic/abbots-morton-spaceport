"""The kernel's commands (`ams kernel <command>`, `engine/kernel-blood`) as the tests run them over specs they make: `run` and `answer` for any of them, the settlement of windows and of whole texts (`settle-cases`), the late-formation guard's verdicts (`guard-sweep`), and the kernel's own kern inventory (`kern-inventory`). A build settles in the kernel's own process, and what production starts of the kernel is in `engine/pipeline/kernel_exec.py`.

`settle_cases` is the raw form of settlement: one tab-separated case line per independent window (`case_line` writes one), answered with the kernel's whole trace of each, which `trace_of` reads. `settle_sequences` settles texts. The command takes independent windows, but a sequence's next left context is the previous window's result, so a batch of sequences advances in waves: every sequence's first position, then every second position using the first wave's results. Boundary positions are settled here because their results are model constants. A window the kernel refuses is a `settlement.SettleError` with the kernel's error code as its bucket and its message.
"""

from __future__ import annotations

import functools
import json
import subprocess
import tempfile
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from engine.fixtures import settlement
from engine.fixtures.settlement import FormationGuard, RightToken, Settled, TransitionTrace
from engine.pipeline import kernel_exec, kernel_io, table
from engine.pipeline.model import CellId, GlyphRecord, Provenance, ResolvedSpec
from engine.tools import ams_program

# How `guard-sweep` spells each token that is no letter.
TAIL_TOKENS = {
    token.kind: token
    for token in (
        settlement.EDGE,
        settlement.SPACE,
        settlement.ZWNJ,
        settlement.NAMER_DOT,
        settlement.UNKNOWN,
    )
}
# The index of the rune being settled among a case line's tab-separated fields: the left's kind and its seven record fields come first, the four right slots after.
CASE_INPUT_FIELD = 8


def run(*arguments: object, stdin: bytes | None = None) -> subprocess.CompletedProcess[bytes]:
    """`ams kernel` with `arguments`, run to its end with `stdin` on its standard input: its exit status, stdout and stderr, whatever the status."""
    ams_program.ensure_built()
    words = [*kernel_exec.COMMAND, *map(str, arguments)]
    process = ams_program.spawn(words, stdin=subprocess.DEVNULL if stdin is None else subprocess.PIPE)
    try:
        stdout, stderr = process.communicate(stdin, timeout=kernel_exec.TIMEOUT)
    except BaseException:
        process.kill()
        process.communicate()
        raise
    return subprocess.CompletedProcess(words, process.returncode, stdout, stderr)


def answer(command: str, *arguments: object, stdin: bytes | None = None) -> str:
    """The stdout of a run of `command` that succeeds and says nothing on stderr. Raises `kernel_exec.KernelRunError`, with what it says, for any other."""
    done = run(command, *arguments, stdin=stdin)
    errors = done.stderr.decode(errors="replace").strip()
    if done.returncode != 0 or errors:
        raise kernel_exec.KernelRunError(f"the kernel exited {done.returncode} on {command}: {errors}")
    return done.stdout.decode()


def settle_cases(spec: ResolvedSpec, cases: Sequence[str], features: Iterable[str] = ()) -> list[Any]:
    """Settle a batch of windows in one run of `settle-cases`: each case line's result, parsed, in the order of the case lines, each of which the kernel echoes before its result."""
    flags = [f"--features={','.join(sorted(features))}"] if features else []
    lines = answer(
        "settle-cases",
        kernel_exec._spec_dump(spec),
        "-",
        *flags,
        stdin="".join(f"{case}\n" for case in cases).encode(),
    ).splitlines()
    assert len(lines) == len(cases)
    parsed: dict[str, Any] = {}
    results = []
    for line, case in zip(lines, cases):
        echoed, _tab, result = line.rpartition("\t")
        assert echoed == case
        if result not in parsed:
            parsed[result] = json.loads(result)
        results.append(parsed[result])
    return results


def case_line(left: settlement.LeftContext, token: RightToken, rights: Sequence[RightToken]) -> str:
    """One independent window as a `settle-cases` case line, tab-separated: the left's kind and its record (rune, stance, entry, exit, comma-joined adjustments, junction, extension; all seven empty for a left with no record, and a height or junction empty where there is none), then the rune being settled and the four raw slots after it, each a rune name or the kind name of a boundary or unknown slot."""
    record = [""] * 7
    if left.settled is not None:
        cell = left.settled.cell
        record = [
            cell.rune,
            cell.stance,
            cell.entry or "",
            cell.exit or "",
            ",".join(cell.adjustments),
            left.settled.junction or "",
            str(left.settled.extension),
        ]
    slots = [right.letter if right.kind == "letter" else right.kind for right in rights]
    return "\t".join([left.kind, *record, token.letter, *slots])


@functools.lru_cache(maxsize=8192)
def _settled(cell: tuple, junction: str | None, extension: int) -> Settled:
    return Settled(CellId(*cell), junction, extension)


def _provenance(pointer: str | None) -> Provenance | None:
    return None if pointer is None else Provenance(*pointer.rsplit(":", 1))


def trace_of(result: Mapping[str, Any]) -> TransitionTrace:
    """One case's parsed result as the trace of its window: the settled cell, the ranked candidates, the eliminations with their YAML provenance, the deciding stage, the runner-up and the notes. Raises `settlement.SettleError` for a refusal, `{"raise", "message"}`."""
    if "raise" in result:
        raise settlement.SettleError(result["message"], result["raise"])
    *cell, adjustments = result["settled"]["cell"]
    runner_up = result["runner_up"]
    return TransitionTrace(
        settled=_settled(
            (*cell, tuple(adjustments)), result["settled"]["junction"], result["settled"]["extension"]
        ),
        joint_tiebreak=result["joint_tiebreak"],
        prospect=result["prospect"],
        ranked=tuple(
            settlement.RankedCandidate(settlement.Candidate(*candidate), joins, prospect)
            for candidate, joins, prospect in result["ranked"]
        ),
        eliminations=tuple(
            settlement.Elimination(stage, description, _provenance(pointer))
            for stage, description, pointer in result["eliminations"]
        ),
        decided_stage=result["decided_stage"],
        runner_up=None if runner_up is None else settlement.Candidate(*runner_up),
        notes=tuple(result["notes"]),
    )


@dataclass
class _Sequence:
    tokens: tuple[RightToken, ...]
    features: frozenset[str]
    traces: list[TransitionTrace] = field(default_factory=list)
    left: settlement.LeftContext = settlement.LeftContext("edge")


def settle_sequences(
    spec: ResolvedSpec, requests: Sequence[tuple[Sequence[RightToken], Iterable[str]]]
) -> list[list[TransitionTrace]]:
    """A trace per position for each already-formed token sequence under its features, in the order the sequences were given. Each wave costs one run a feature configuration instead of one a sequence. A refusal raises at the wave that met it."""
    sequences = [_Sequence(tuple(tokens), frozenset(features)) for tokens, features in requests]
    for position in range(max((len(one.tokens) for one in sequences), default=0)):
        batches: dict[frozenset[str], list[tuple[_Sequence, str]]] = {}
        for one in sequences:
            if position >= len(one.tokens):
                continue
            token = one.tokens[position]
            if token.kind != "letter":
                settled = settlement.boundary_settled(token.kind)
                one.traces.append(TransitionTrace(settled, False, 0, (), (), "boundary", None, ()))
                one.left = settlement.LeftContext(token.kind)
                continue
            rights = (*one.tokens[position + 1 : position + 5], *[settlement.EDGE] * 4)[:4]
            batches.setdefault(one.features, []).append((one, case_line(one.left, token, rights)))
        for features, pending in batches.items():
            results = settle_cases(spec, [case for _one, case in pending], features)
            for (one, _case), result in zip(pending, results):
                trace = trace_of(result)
                one.traces.append(trace)
                one.left = settlement.LeftContext("letter", trace.settled)
    return [one.traces for one in sequences]


# The last guard sweeps, by spec identity. Each entry holds its spec, so its id stays its own.
_SWEEPS: dict[int, tuple[ResolvedSpec, FormationGuard]] = {}


def guard_sweep(spec: ResolvedSpec) -> FormationGuard:
    """The complete mapping from `(ligature, first raw slot, second raw slot)` to the late-formation guard's configuration-independent verdict, True where it blocks the ligature. One run a spec in a process: treat the mapping as read-only."""
    held = _SWEEPS.get(id(spec))
    if held is None or held[0] is not spec:
        held = _SWEEPS[id(spec)] = (spec, _guard_verdicts(spec))
        while len(_SWEEPS) > 4:
            del _SWEEPS[next(iter(_SWEEPS))]
    return held[1]


def guard_sweep_under(spec: ResolvedSpec, features: Iterable[str]) -> FormationGuard:
    """The guard's verdicts as the configuration that turns on `features` alone gives them, with the same keys as `guard_sweep`'s."""
    return _guard_verdicts(spec, f"--config={'+'.join(sorted(features)) or 'default'}")


def _guard_verdicts(spec: ResolvedSpec, *flags: str) -> FormationGuard:
    verdicts: FormationGuard = {}
    for line in answer("guard-sweep", kernel_exec._spec_dump(spec), *flags).splitlines():
        ligature, first, second, verdict = line.split("\t")
        key = (ligature, RightToken("letter", first), TAIL_TOKENS.get(second, RightToken("letter", second)))
        assert key not in verdicts and verdict in ("blocked", "free"), line
        verdicts[key] = verdict == "blocked"
    return verdicts


def with_inventory(
    request: str, words: Sequence[Sequence[int]], marks: Mapping[str, int], stamp: Mapping[str, str]
) -> str:
    """The kern request `request` (`kernel_io.kern_request_json`) with the inventory section `kern-inventory` reads: the Manual's words as code point lists, each kern glyph's code point in the order of `marks`, the spec's kern glyphs in their order, and the stamp the document carries, `tables` and `manual`."""
    section = {"words": [list(word) for word in words], "marks": dict(marks), "stamp": dict(stamp)}
    return json.dumps({**json.loads(request), "inventory": section}, separators=(",", ":"))


def kern_inventory(
    spec: ResolvedSpec,
    cells: Sequence[tuple[CellId, GlyphRecord]],
    configs: Sequence[str],
    pair: kernel_exec.KernTableInput,
    *,
    answers: Sequence[tuple[str | None, Sequence[int], Sequence[CellId | str] | None]] | None = None,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """The kern inventory the kernel makes of `spec` over the minted `cells` and the table `pair`, with no word of the Manual's and no mark: its summary line and its document, or the refusal it answers and None. It settles each candidate text itself, or takes it from `answers`: each the configuration it is for, None for every one, the text's code points and its slots, a letter's cell or a boundary's label, or None for a refusal. A text the answers lack fails the run."""

    def slot(value: CellId | str) -> Any:
        if isinstance(value, str):
            return value
        return [value.rune, value.stance, value.entry, value.exit, list(value.adjustments)]

    with tempfile.TemporaryDirectory() as scratch:
        joins, request = Path(scratch) / "joins.tsv", Path(scratch) / "request.json"
        joins.write_text(table.join_tsv(pair[1]))
        asked = kernel_io.kern_request_json(
            spec, cells, [], configs, kernel_exec._kern_table(str(joins), pair), []
        )
        request.write_text(with_inventory(asked, [], {}, {"tables": "t", "manual": "m"}) + "\n")
        flags = []
        if answers is not None:
            canned = {
                "format": "ams-settle-answers/1",
                "unlisted": "error",
                "answers": [
                    [config, list(text), None if slots is None else [slot(one) for one in slots]]
                    for config, text, slots in answers
                ],
            }
            path = Path(scratch) / "answers.json"
            path.write_text(json.dumps(canned))
            flags = [f"--settle-answers={path}"]
        said = answer("kern-inventory", kernel_exec._spec_dump(spec), request, *flags)
    summary, _newline, document = said.partition("\n")
    return json.loads(summary), json.loads(document) if document else None
