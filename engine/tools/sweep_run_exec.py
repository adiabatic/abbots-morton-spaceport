"""Run the sweep driver in the sweep binary, `ams-sweep sweep-run` (`engine/sweep-blood/sweep_run.blood`, whose head describes the run and its stops; `sweep_request.blood` beside it reads the request, and `sweep_merge.blood` writes the answer): gate:conform's sweep (`run_build_gates.run_font_conformance`) and `make conform-deep`'s, exhaustive and targeted (`engine/tools/deep_sweep.py`).

`facts_written` writes the facts file every unit reads into a scratch directory it removes when its block ends, through the build binary (`sweep_facts_exec.sweep_facts`, over the settlement tables a build left and the kern assignment beside its font). `request_document` writes the request over those facts, `plan` asks the binary for the units it would run (`--plan`), and `run` runs it and returns its answer, which `Answer.of` reads and refuses unless every field the driver writes is there and its counts agree with one another. `conform_sweep` is gate:conform's whole sweep: the facts, the request and the run.

`run` passes the binary a lifeline (`--lifeline`), the read end of a pipe whose write end this process holds until the binary is reaped and passes to no other child, so however this process ends the binary stops and kills its units, and each unit stops through a lifeline of its own if the binary itself is killed outright. Each line the binary writes to stderr that is not its error, the `[progress]` lines and the deep sweep's report, goes to `say` as it arrives, `console.say` by default, so the lines reach this process's stdout as the run makes them. An exception that ends the wait, a stop signal's `KeyboardInterrupt` among them (`artifact_cycle.CycleStopped`, which `artifact_cycle.stop_signals` raises), forwards the stop to the binary by closing the lifeline and then the request's standard input, so a binary still reading its request meets the end of it, and gives the binary `STOP_GRACE_SECONDS` to kill its units, wait for their pipes to close and exit before it is killed, and the exception then propagates.

What was asked holds the answer: `expected_texts` counts here, apart from the driver, the texts each configuration's units shape between them, `plan_texts` reads a plan's counts and refuses one for other configurations, `expected_units` the units gate:conform's sweep cuts, and `Answer.held_to` refuses an answer for other configurations, other counts of texts, another count of units or, in the targeted mode, other counts of rules, guards or texts than were planned, so a driver that swept something other than what it was asked to gives no green whatever its summary says.

The binary's exit decides what is raised: 1, a unit that failed, a count that did not add up or a request it refused, raises `sweep_binary.SweepRunError` with the binary's message; 128 plus SIGINT's, SIGTERM's or SIGHUP's number, a stop signal that reached the binary, raises `artifact_cycle.CycleStopped` with that signal, as `deep_sweep.main` catches it; and anything else, the lifeline's 3 among them, or exit 0 beside an error line (`ams-sweep: `) on stderr, raises `SweepRunError` naming the status and the binary's lines. A binary that does not build or start raises `SweepRunError` too, so a caller handles one error for every way the sweep ends without an answer. Exit 0 says only that the run finished: a run whose units diverged exits 0 too, and only the answer's `summary["pass"]` says whether the font passed, so every caller reads `pass`.

The module lives under `engine/tools` and is gate-side code (`fingerprint.GATE_SIDE_CODE_MODULES`): it is in the run_build skip key and the sweeps' keys (`artifact_cycle.SWEEP_CODE_FILES`), and out of the tables' stamp.
"""

from __future__ import annotations

import io
import json
import os
import signal
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from itertools import combinations
from pathlib import Path
from typing import IO, cast

from engine.pipeline import conform, every_set, kernel_exec
from engine.pipeline.labels import features_for_config
from engine.pipeline.model import (
    ResolvedSpec,
    isolated_overlay_active,
    settlement_features,
)
from engine.tools import console, sweep_binary, sweep_facts_exec

REQUEST_FORMAT = "ams-sweep-run-request/2"
ANSWER_FORMAT = "ams-sweep-run/1"
PLAN_FORMAT = "ams-sweep-run-plan/2"
ERROR_PREFIX = "ams-sweep: "
# The font a build leaves under its directory, which every sweep shapes.
FONT_NAME = "Senior-Regular.otf"
# How long a binary whose lifeline this process closed is given to kill its units and exit before it is killed.
STOP_GRACE_SECONDS = 5.0
# The exits a stop signal that reached the binary gives it: 128 plus the signal's number.
STOP_EXITS = {128 + int(stop): int(stop) for stop in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)}
# The fields of the answer, of its summary, which holds `divergence_exemplars` too when a unit kept an exemplar, of each configuration's merged result and of each exemplar, as `answer_line` and `write_result` in `engine/sweep-blood/sweep_merge.blood` write them.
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
SUMMARY_KEYS = frozenset({"sequences", "shaping_runs", "divergences", "pass", "notes"})
EXEMPLARS_KEY = "divergence_exemplars"
RESULT_KEYS = frozenset(
    {
        "config",
        "sequences",
        "shaping_runs",
        "divergences_by_kind",
        "first_seen",
        "exemplars",
        "notes",
        "modes",
    }
)
EXEMPLAR_KEYS = frozenset({"text", "position", "expected", "got", "kind", "length", "rank"})
DRIVER_PEAK_KEYS = frozenset({"footprint", "resident"})
TARGETED_KEYS = frozenset({"rules", "guards", "texts"})
PLAN_KEYS = frozenset({"format", "width", "units", "config_texts", "targeted"})


def settle_features(spec: ResolvedSpec, features: frozenset[str]) -> frozenset[str]:
    """The features a configuration's walk settles under: its settlement features (`model.settlement_features`) less any the spec's registry does not know, as a pinned spec that predates a cosmetic set does not."""
    return settlement_features(spec, features) & frozenset(spec.registry.features)


def rosters(spec: ResolvedSpec) -> dict[str, str]:
    """The roster each configuration the sweeps cover is listed in, in `conform.swept_configs` order: `settlement`, `overlay`, `cosmetic` or `combined`, which decides how the driver cuts its units and how long its texts go."""
    combined = frozenset(conform.combined_configs(spec))

    def roster(config: str) -> str:
        if config in conform.SETTLEMENT_CONFIGS:
            return "settlement"
        if config in conform.OVERLAY_CONFIGS:
            return "overlay"
        return "combined" if config in combined else "cosmetic"

    return {config: roster(config) for config in conform.swept_configs(spec)}


def config_entries(spec: ResolvedSpec) -> list[dict]:
    """Each configuration the sweeps cover as the request lists it, in `conform.swept_configs` order: its roster (`rosters`), its features and settlement features (`settle_features`), and whether it is a cosmetic configuration, whose features differ from its settlement features, and whether the isolated overlay is active under it, which decide its units' arguments."""
    entries = []
    for config, roster in rosters(spec).items():
        features = features_for_config(config)
        settle = settle_features(spec, features)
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


def exhaustive_texts(max_length: int, triggers: Mapping[str, Sequence[frozenset[str]]] | None = None) -> dict:
    """The exhaustive mode: every text up to `max_length` symbols, a configuration that `triggers` maps to groups of letters shaping only the texts that hold a letter of each group."""
    return {
        "kind": "exhaustive",
        "max_length": max_length,
        "triggers": {
            config: [sorted(ord(ch) for ch in letters) for letters in groups]
            for config, groups in (triggers or {}).items()
        },
    }


def texts_holding(alphabet: Collection[str], groups: Sequence[frozenset[str]], length: int) -> int:
    """How many texts of `length` symbols over `alphabet` hold a letter of each of `groups`, every text when there is none: every text, less the texts that hold no letter of one group, plus the ones that hold none of two, and so on over every subset of the groups."""
    symbols = frozenset(alphabet)
    return sum(
        (-1) ** count * len(symbols.difference(*missing)) ** length
        for count in range(len(groups) + 1)
        for missing in combinations(groups, count)
    )


def expected_texts(
    spec: ResolvedSpec, max_length: int, triggers: Mapping[str, Sequence[frozenset[str]]] | None = None
) -> dict[str, int]:
    """How many texts each swept configuration's units shape between them in the exhaustive mode, in `conform.swept_configs` order, counted here from the spec's alphabet rather than read from the driver: every text of one symbol up to the configuration's maximum length, which is `max_length` for a settlement configuration, `conform.OVERLAY_MAX_LENGTH` for an overlay, `conform.COSMETIC_MAX_LENGTH` for a cosmetic one and `max_length` up to `conform.COMBINED_MAX_LENGTH` for a combined one, and for a configuration that `triggers` maps to groups of letters, only the texts that hold a letter of each (`texts_holding`)."""
    alphabet = conform.spec_alphabet(spec)
    longest = {
        "settlement": max_length,
        "overlay": conform.OVERLAY_MAX_LENGTH,
        "cosmetic": conform.COSMETIC_MAX_LENGTH,
        "combined": min(max_length, conform.COMBINED_MAX_LENGTH),
    }
    return {
        config: sum(
            texts_holding(alphabet, (triggers or {}).get(config, ()), length)
            for length in range(1, longest[roster] + 1)
        )
        for config, roster in rosters(spec).items()
    }


def expected_units(spec: ResolvedSpec) -> int:
    """How many units gate:conform's sweep cuts, counted here from the spec's alphabet: each overlay, each cosmetic and each combined configuration whole, and each settlement configuration once per symbol its texts end in."""
    symbols = len(conform.spec_alphabet(spec))
    return sum(symbols if roster == "settlement" else 1 for roster in rosters(spec).values())


def _unplanned(what: str, answered: object, asked: object) -> list[str]:
    return [] if answered == asked else [f"{what} {answered}, not the {asked} asked for"]


def plan_texts(planned: Mapping, configs: Sequence[str]) -> dict[str, int]:
    """The texts a plan of the driver's (`plan`) counts for each configuration, which must be exactly `configs`, in that order. Raises `sweep_binary.SweepRunError` for a plan that counts other configurations."""
    counts = dict(planned["config_texts"])
    wrong = _unplanned("it planned the configurations", list(counts), list(configs))
    if wrong:
        raise sweep_binary.SweepRunError(f"sweep-run planned other than it was asked to: {'; '.join(wrong)}")
    return counts


def targeted_texts(build: Path, unit_texts: int) -> dict:
    """The targeted mode: the `settle:bk1-la4` rules' texts read from the settlement tables' heads in `build`, or from the head of `every-set` alone where a build ships that table (`every_set.field`), cut into units of at least `unit_texts` texts (`deep_sweep.TARGETED_UNIT_TEXTS`)."""
    return {
        "kind": "targeted",
        "build": str(build),
        "unit_texts": unit_texts,
        **every_set.field(conform.SETTLEMENT_CONFIGS),
    }


@contextmanager
def facts_written(
    spec: ResolvedSpec, out_dir: Path, inputs: str, kern_classes: Path | None, prefix: str
) -> Iterator[Path]:
    """Write the facts every unit reads for the font under `out_dir` into a scratch directory named with `prefix`, removed when the block ends, and yield their path: the build binary's (`sweep_facts_exec.sweep_facts`) over every settlement configuration's tables under `out_dir`, which must carry the stamp `inputs`, and the kern assignment at `kern_classes`. Raises `sweep_facts_exec.SweepFactsRunError` when the binary refuses them or they cannot be written."""
    try:
        directory = tempfile.TemporaryDirectory(prefix=prefix)
    except OSError as error:
        raise sweep_facts_exec.SweepFactsRunError(str(error)) from None
    with directory as scratch:
        yield sweep_facts_exec.sweep_facts(
            Path(scratch) / "facts.json",
            Path(out_dir) / FONT_NAME,
            spec,
            Path(out_dir),
            conform.SETTLEMENT_CONFIGS,
            inputs,
            kern_classes,
        )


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
    """The request for one run over the facts file `facts` for `font_path`, its summary written at `summary`, as `parse_run_request` in `engine/sweep-blood/sweep_request.blood` reads it; the spec dump is `kernel_exec._spec_dump`'s and the settlement flags this process's."""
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
        "combined_max_length": conform.COMBINED_MAX_LENGTH,
        "texts": texts,
    }


def run(request: Mapping, *, say: Callable[[str], None] | None = console.say, plan: bool = False) -> dict:
    """Run the binary over `request` on its standard input, with a lifeline, as the module docstring says, and return its answer, the one JSON line it wrote, or with `plan` the plan it answers without running anything. Raises `sweep_binary.SweepRunError` for a binary that does not build or start, as for one that fails."""
    try:
        sweep_binary.ensure_built()
    except (sweep_binary.SweepBuildError, OSError) as error:
        raise sweep_binary.SweepRunError(str(error)) from None
    read_end, held = os.pipe()
    arguments = ["sweep-run", "-", f"--lifeline=/dev/fd/{read_end}", *(["--plan"] if plan else [])]
    try:
        process = sweep_binary.spawn(arguments, stdin=subprocess.PIPE, pass_fds=(read_end,))
    except OSError as error:
        os.close(held)
        raise sweep_binary.SweepRunError(f"the sweep binary did not start: {error}") from None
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
                _abandon(process.stdin)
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
        _abandon(process.stdin)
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


def _abandon(stdin: IO[bytes]) -> None:
    """Close the pipe to the binary's standard input without writing what is buffered for it, since a binary that has ended would make that write raise in place of the stop being forwarded; a pipe already closed stays closed."""
    cast(io.BufferedWriter, stdin).raw.close()


def _answer(stdout: bytes, format_: str, plan: bool) -> dict:
    """The one JSON line the binary answered, an object in `format_`: a plan with its fields in shape (`_misplanned`), or an answer, whose fields `Answer.of` reads. Raises `SweepRunError` for anything else."""
    if not stdout.endswith(b"\n") or b"\n" in stdout[:-1]:
        raise sweep_binary.SweepRunError("sweep-run answered other than one line")
    try:
        found = json.loads(stdout)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise sweep_binary.SweepRunError(f"sweep-run's answer is not JSON: {error}") from None
    if not isinstance(found, dict) or found.get("format") != format_:
        raise sweep_binary.SweepRunError(f"sweep-run answered {str(found)[:300]}")
    if plan:
        _refuse("planned", _misplanned(found))
    return found


# How many of an answer's faults a refusal names.
FAULTS_NAMED = 5


def _refuse(did: str, faults: Sequence[str]) -> None:
    """Raise `sweep_binary.SweepRunError` naming the first `FAULTS_NAMED` of `faults`, or return when there are none."""
    if faults:
        more = f"; and {len(faults) - FAULTS_NAMED} more" if len(faults) > FAULTS_NAMED else ""
        raise sweep_binary.SweepRunError(
            f"sweep-run {did} other than its specification says: {'; '.join(faults[:FAULTS_NAMED])}{more}"
        )


def _is_count(value: object) -> bool:
    return type(value) is int and value >= 0


def _are_counts(value: object, keys: frozenset[str] | None = None) -> bool:
    """Whether `value` is an object of counts, holding exactly `keys` when they are given."""
    return (
        isinstance(value, dict)
        and (keys is None or value.keys() == keys)
        and all(_is_count(count) for count in value.values())
    )


def _are_strings(value: object) -> bool:
    return isinstance(value, list) and all(isinstance(item, str) for item in value)


def _is_targeted(value: object) -> bool:
    """Whether `value` is the targeted mode's counts, each configuration's rules, guards and texts, or None, the exhaustive mode's."""
    return value is None or (
        isinstance(value, dict) and all(_are_counts(counts, TARGETED_KEYS) for counts in value.values())
    )


def _misplanned(document: Mapping) -> list[str]:
    """What is wrong with the shape of a plan: its fields, or the kind of value one holds."""
    if document.keys() != PLAN_KEYS:
        return [f"it holds the fields {sorted(document)}"]
    shaped = {
        "width": _is_count(document["width"]),
        "units": isinstance(document["units"], list),
        "config_texts": _are_counts(document["config_texts"]),
        "targeted": _is_targeted(document["targeted"]),
    }
    return [f"its {field} is out of shape" for field, right in shaped.items() if not right]


def _misshapen_result(result: object) -> list[str]:
    """What is wrong with one configuration's merged result on its own: its fields, the kind of value one holds, a kind counted with no first appearance or the reverse, fewer shaping runs than texts, since every text is shaped, or more exemplars than divergences or one of a kind not counted."""
    if not isinstance(result, dict) or result.keys() != RESULT_KEYS or not isinstance(result["config"], str):
        held = sorted(result) if isinstance(result, dict) else str(result)[:80]
        return [f"a result holds {held}"]
    whose = f"{result['config']}'s result"
    seen, exemplars = result["first_seen"], result["exemplars"]
    shaped = {
        "sequences": _is_count(result["sequences"]),
        "shaping_runs": _is_count(result["shaping_runs"]),
        "divergences_by_kind": _are_counts(result["divergences_by_kind"]),
        "first_seen": isinstance(seen, dict)
        and all(
            isinstance(at, list) and len(at) == 3 and all(_is_count(part) for part in at)
            for at in seen.values()
        ),
        "exemplars": isinstance(exemplars, list)
        and all(
            isinstance(exemplar, dict)
            and exemplar.keys() == EXEMPLAR_KEYS
            and all(isinstance(exemplar[field], str) for field in ("text", "expected", "got", "kind"))
            and type(exemplar["position"]) is int
            and _is_count(exemplar["length"])
            and _is_count(exemplar["rank"])
            for exemplar in exemplars
        ),
        "notes": _are_strings(result["notes"]),
        "modes": _are_strings(result["modes"]),
    }
    faults = [f"{whose}: its {field} is out of shape" for field, right in shaped.items() if not right]
    if faults:
        return faults
    kinds = result["divergences_by_kind"]
    if seen.keys() != kinds.keys():
        faults.append(f"{whose}: it counts the kinds {sorted(kinds)} and first saw {sorted(seen)}")
    if result["shaping_runs"] < result["sequences"]:
        faults.append(f"{whose}: {result['shaping_runs']} shaping runs over {result['sequences']} texts")
    if len(exemplars) > sum(kinds.values()):
        faults.append(f"{whose}: {len(exemplars)} exemplars of {sum(kinds.values())} divergences")
    if not {exemplar["kind"] for exemplar in exemplars} <= kinds.keys():
        faults.append(f"{whose}: an exemplar of a kind it does not count")
    return faults


def _misshapen(document: Mapping) -> list[str]:
    """What is wrong with the shape of an answer: its fields, and those of its summary and of each result, and the kind of value each holds."""
    if document.keys() != ANSWER_KEYS:
        return [f"it holds the fields {sorted(document)}"]
    summary, results = document["summary"], document["results"]
    if not isinstance(summary, dict) or summary.keys() - {EXEMPLARS_KEY} != SUMMARY_KEYS:
        held = sorted(summary) if isinstance(summary, dict) else str(summary)[:80]
        return [f"its summary holds {held}"]
    shaped = {
        "summary's sequences": _is_count(summary["sequences"]),
        "summary's shaping_runs": _is_count(summary["shaping_runs"]),
        "summary's divergences": _is_count(summary["divergences"]),
        "summary's pass": isinstance(summary["pass"], bool),
        "summary's notes": _are_strings(summary["notes"]),
        f"summary's {EXEMPLARS_KEY}": EXEMPLARS_KEY not in summary
        or (_are_strings(summary[EXEMPLARS_KEY]) and bool(summary[EXEMPLARS_KEY])),
        "sequences_by_config": _are_counts(document["sequences_by_config"]),
        "results": isinstance(results, list),
        "peaks": _are_counts(document["peaks"]),
        "driver_peak": _are_counts(document["driver_peak"], DRIVER_PEAK_KEYS),
        "units": _is_count(document["units"]),
        "width": _is_count(document["width"]),
        "targeted": _is_targeted(document["targeted"]),
    }
    faults = [f"its {field} is out of shape" for field, right in shaped.items() if not right]
    if isinstance(results, list):
        faults += [fault for result in results for fault in _misshapen_result(result)]
    return faults


def _exemplar_line(config: str, exemplar: Mapping) -> str:
    """An exemplar as the summary's `divergence_exemplars` spells it (`exemplar_line` in `engine/sweep-blood/sweep_merge.blood`)."""
    points = ":".join(f"{ord(symbol):04X}" for symbol in exemplar["text"])
    return f"{config} {points} position {exemplar['position']} [{exemplar['kind']}] expected {exemplar['expected']} got {exemplar['got']}"


def _contradictions(document: Mapping) -> list[str]:
    """Where an answer in shape disagrees with itself. Its results are what the units found, so its counts of texts and its summary must be what the driver's merge makes of them (`summarize_results` in `engine/sweep-blood/sweep_merge.blood`): the first configuration's texts, or the texts of every one in the targeted mode, the shaping runs and the divergences summed, `pass` exactly when no divergence is counted, the results' notes and then their modes, and the first exemplars, one at least when there is any. The units and the width must be able to have shaped those texts, and the targeted counts must give each configuration the texts it shaped."""
    summary, results, targeted = document["summary"], document["results"], document["targeted"]
    texts = [(result["config"], result["sequences"]) for result in results]
    configs = [config for config, _ in texts]
    shaped = [count for _, count in texts]
    divergences = sum(sum(result["divergences_by_kind"].values()) for result in results)
    notes = [note for result in results for note in result["notes"]]
    modes = sorted({mode for result in results for mode in result["modes"]})
    lines = [
        _exemplar_line(result["config"], exemplar) for result in results for exemplar in result["exemplars"]
    ]
    kept = summary.get(EXEMPLARS_KEY, [])
    against = [
        ("the texts by configuration", list(document["sequences_by_config"].items()), texts),
        ("the summary's sequences", summary["sequences"], sum(shaped[:1] if targeted is None else shaped)),
        (
            "the summary's shaping_runs",
            summary["shaping_runs"],
            sum(result["shaping_runs"] for result in results),
        ),
        ("the summary's divergences", summary["divergences"], divergences),
        ("the summary's pass", summary["pass"], divergences == 0),
        ("the summary's notes", summary["notes"], notes + modes),
        (f"the summary's {EXEMPLARS_KEY}", kept, lines[: max(len(kept), 1)]),
    ]
    if targeted is not None:
        counted = [(config, counts["texts"]) for config, counts in targeted.items()]
        against.append(("the targeted texts", counted, texts))
    faults = [
        f"{what} are {str(answered)[:200]} where its results give {str(given)[:200]}"
        for what, answered, given in against
        if answered != given
    ]
    if len(set(configs)) != len(configs):
        faults.append(f"it answers a configuration twice in {configs}")
    if document["units"] < sum(1 for count in shaped if count):
        faults.append(f"{document['units']} units shaped texts for {configs}")
    if not 1 <= document["width"] <= max(document["units"], 1):
        faults.append(f"it ran {document['units']} units at a width of {document['width']}")
    return faults


@dataclass(frozen=True)
class Answer:
    """What a run answers: the dict `run_font_conformance` returns (`summary`, whose `pass` alone says whether the font passed), the texts each configuration shaped, each configuration's merged result as the answer spells it, each configuration's highest unit peak, the driver's own peak footprint and resident peak, the unit count and width, and for the targeted mode each settlement configuration's rules, guard certificates and texts."""

    summary: dict
    sequences_by_config: dict[str, int]
    results: list[dict]
    peaks: dict[str, int]
    driver_peak: dict[str, int]
    units: int
    width: int
    targeted: dict[str, dict[str, int]] | None

    @classmethod
    def of(cls, document: Mapping) -> Answer:
        """The answer `document` holds. Raises `sweep_binary.SweepRunError` naming what is wrong with one that lacks a field the driver writes, holds another, gives one a value of another kind (`_misshapen`), or whose summary or counts are not what its own results add up to (`_contradictions`), so no answer passes with a result missing its counts or reporting a divergence."""
        _refuse("answered", _misshapen(document) or _contradictions(document))
        return cls(
            summary=dict(document["summary"]),
            sequences_by_config=dict(document["sequences_by_config"]),
            results=[dict(result) for result in document["results"]],
            peaks=dict(document["peaks"]),
            driver_peak=dict(document["driver_peak"]),
            units=document["units"],
            width=document["width"],
            targeted=document["targeted"],
        )

    @property
    def passed(self) -> bool:
        """Whether the font passed: the summary's `pass`, never the binary's exit, which is 0 for a run whose units diverged too."""
        return self.summary["pass"] is True

    def held_to(
        self,
        texts: Mapping[str, int],
        units: int,
        targeted: Mapping[str, Mapping[str, int]] | None = None,
    ) -> Answer:
        """Return the answer when it is the run that was asked for, or raise `sweep_binary.SweepRunError` naming each way it is not: results for configurations other than `texts`' in its order, other counts of the texts each shaped than `texts`, another count of units than `units`, a peak for a configuration not asked for, and in the targeted mode (`targeted`, each configuration's rules, guards and texts as planned) other counts, or targeted counts at all in the exhaustive mode."""
        configs = list(texts)
        wrong = [
            *_unplanned(
                "it answered results for", [result.get("config") for result in self.results], configs
            ),
            *_unplanned(
                "it counted the texts shaped as", list(self.sequences_by_config.items()), list(texts.items())
            ),
            *_unplanned("it counted the units as", self.units, units),
            *_unplanned("it answered peaks for", sorted(set(self.peaks) - set(configs)), []),
            *_unplanned(
                "it counted the targeted rules, guards and texts as",
                (
                    None
                    if self.targeted is None
                    else {config: dict(counts) for config, counts in self.targeted.items()}
                ),
                None if targeted is None else {config: dict(counts) for config, counts in targeted.items()},
            ),
        ]
        if wrong:
            raise sweep_binary.SweepRunError(
                f"sweep-run answered a run other than the one asked for: {'; '.join(wrong)}"
            )
        return self

    def deep_summary(self) -> dict:
        """The summary `make conform-deep` prints and records: `run_font_conformance`'s, with the texts each configuration shaped after its sequences."""
        summary = {
            "sequences": self.summary["sequences"],
            "sequences_by_config": dict(self.sequences_by_config),
        }
        summary.update((key, value) for key, value in self.summary.items() if key != "sequences")
        return summary


def conform_sweep(
    spec: ResolvedSpec,
    out_dir: Path,
    max_length: int,
    jobs: int,
    inputs: str,
    kern_classes: Path | None,
    summary_name: str = "conform_summary.json",
    *,
    say: Callable[[str], None] | None = console.say,
    unit_program: Path | None = None,
) -> Answer:
    """gate:conform's sweep: the facts for the font under `out_dir` (`facts_written`, over its tables stamped `inputs` and the kern assignment at `kern_classes`), then every unit at `max_length`, `jobs` at a time, the summary written at `out_dir / summary_name`, and the answer, held to every configuration the sweeps cover, every text it needs (`conform.combined_triggers` gives a combined configuration's trigger groups) and every unit (`expected_texts`, `expected_units`, `Answer.held_to`). Raises `sweep_facts_exec.SweepFactsRunError` when the facts are refused, `sweep_binary.SweepRunError` for an answer outside the specification or to another run, and what `run` raises."""
    font_path = Path(out_dir) / FONT_NAME
    triggers = conform.combined_triggers(spec)
    with facts_written(spec, out_dir, inputs, kern_classes, "ams-conform-") as facts:
        request = request_document(
            spec,
            facts,
            font_path,
            Path(out_dir) / summary_name,
            driver="conform",
            jobs=jobs,
            texts=exhaustive_texts(max_length, triggers),
            unit_program=unit_program,
        )
        return Answer.of(run(request, say=say)).held_to(
            expected_texts(spec, max_length, triggers), expected_units(spec)
        )


def plan(request: Mapping) -> dict:
    """The plan the binary would run `request` with (`--plan`): the width, and each unit's configuration, last symbol, text count, trigger groups, `sweep-font` arguments and, for a targeted unit, the SHA-256 of its standard input; each configuration's text count (`config_texts`, which `plan_texts` reads); and for the targeted mode each configuration's rules, guards and texts."""
    return run(request, say=None, plan=True)
