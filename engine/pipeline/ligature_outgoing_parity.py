"""The parity harness of the ligature outgoing check's port to the crate: it runs the check in Python (`ligature_outgoing_check.validate_ligature_outgoing`) and in the crate (`ligature_outgoing_check.validate_by_crate`) over the same spec and rune files and holds the two equal. It lives only while both checks do; when the build runs the crate's check, this module and the fixtures and tests that use it go with the Python check.

`compare` is the comparison. It runs the Python check, then the crate's, and then asks the crate for its windows and projections without settling (`kernel_exec.ligature_projections`). The two agree when:

- both return a summary and the summaries are equal: the mappings and windows counts, the configurations checked and the ones under the isolated overlay;
- both raise an exception of one type with the same message, and for `settle.SettleError` the same bucket, a `LigatureOutgoingError` among them, or an error the two share before either settles, such as the `KeyError` of a rune file that lacks a stance (`ligature_outgoing_check.outgoing_mappings`);
- or the Python check raises something other than `LigatureOutgoingError` or `settle.SettleError` and the crate fails its run (`KernelRunError`), which is how both treat a declaration spec loading refuses;

and, wherever Python builds them, the crate's windows are `_right_windows`' in its order, and each mapping's two projections are byte for byte the dumps of `_projection_pair`'s (`kernel_io.spec_json`).

The crate settles through its own engine, so the comparison covers settlement too, except where a test has put a stand-in for the kernel process in place of `kernel_exec._run_kernel`: there the crate reads each window's case result from canned answers (`kernel_io.outgoing_answers_json`) that this module asks the stand-in for, every window of every mapping and configuration under each projection, as `settle-cases --settled-only` would be asked. The crate's process runs through the kernel runner as the module first found it (`_REAPED`), so a test that counts the kernel's spawns counts only its own.

`compare` returns what `validate_ligature_outgoing` returned or raises what it raised, so a test that calls it reads exactly what the Python check gives it, and when the two disagree it raises `OutgoingParityError` instead, naming what differs. `agree` runs the same comparison and returns nothing, for a caller that wants parity over a spec whatever the check says of it. `checking` puts `compare` in place of `validate_ligature_outgoing` for as long as it is entered, in `ligature_outgoing_check` and in each module it is handed.

The Python check settles a configuration's windows in batches of `kernel_exec.SETTLE_WINDOW_BATCH` and checks each batch's refusals before comparing it, where the crate checks a whole configuration's refusals first (`engine/kernel-rs/src/ligature_outgoing.rs`'s **Verdict.**), so where a configuration has more windows than that and both a refusal and a mismatch, the two can name different failures; a disagreement there says so.

`main` runs both over the real alphabet (`spec_load.load_default_spec`, which a build loads, and the rune files under `spec_load.DEFAULT_RUNES_DIR`), settling through the kernel, and prints each check's wall time and the crate process's resident peak: `uv run python -m engine.pipeline.ligature_outgoing_parity [--threads N]`.
"""

from __future__ import annotations

import argparse
import contextlib
import sys
import time
from collections.abc import Iterator, Mapping, Sequence
from types import ModuleType
from unittest import mock

import yaml

from engine.pipeline import kernel_exec, kernel_io, ligature_outgoing_check, spec_load
from engine.pipeline.ligature_outgoing_check import (
    _BOUNDARIES,
    LigatureOutgoingError,
    _projection_pair,
    _right_windows,
)
from engine.pipeline.model import ResolvedSpec
from engine.pipeline.settle import LeftContext, RightToken, SettleError
from engine.tools.peak_rss import format_gb

_REAPED = kernel_exec._run_kernel_reaped
_RUN_KERNEL = kernel_exec._run_kernel
_VALIDATE = ligature_outgoing_check.validate_ligature_outgoing


class OutgoingParityError(AssertionError):
    """The Python check and the crate's disagree."""


def _outcome(run) -> dict | BaseException:
    """What `run()` returned, or the exception it raised."""
    try:
        return run()
    except Exception as error:
        return error


def _python(spec: ResolvedSpec, rune_raws: Mapping[str, dict]) -> dict | BaseException:
    return _outcome(lambda: _VALIDATE(spec, rune_raws))


def _crate(
    spec: ResolvedSpec,
    rune_raws: Mapping[str, dict],
    *,
    threads: int | None = None,
    answers: kernel_io.OutgoingAnswers | None = None,
) -> dict | BaseException:
    with mock.patch.object(kernel_exec, "_run_kernel_reaped", _REAPED):
        return _outcome(
            lambda: ligature_outgoing_check.validate_by_crate(
                spec, rune_raws, threads=threads, answers=answers
            )
        )


def _declarations(spec: ResolvedSpec, rune_raws: Mapping[str, dict]) -> list[tuple[str, str, dict]]:
    """Each mapped stance as `validate_ligature_outgoing` declares it: the ligature, the stance and the declaration with its source stance filled in."""
    found = []
    for mapping in ligature_outgoing_check.outgoing_mappings(spec, rune_raws):
        declaration = dict(rune_raws[mapping.ligature]["stances"][mapping.stance].get("outgoing", {}))
        sequence = spec.runes[mapping.ligature].sequence
        assert sequence
        if "stance" not in declaration:
            declaration["stance"] = next(iter(spec.runes[sequence[-1]].stances))
        found.append((mapping.ligature, mapping.stance, declaration))
    return found


def _stand_in_answers(spec: ResolvedSpec, rune_raws: Mapping[str, dict]) -> kernel_io.OutgoingAnswers:
    """What the stand-in at `kernel_exec._run_kernel` answers for every window the check settles, as `settle-cases --settled-only` case results, by mapping, configuration and projection."""
    configs, _overlays = ligature_outgoing_check.checked_configurations(spec)
    windows = [(left, right) for right in _right_windows(spec) for left in _BOUNDARIES]
    answers = []
    for name, stance_name, declaration in _declarations(spec, rune_raws):
        rune = spec.runes[name]
        projections = _projection_pair(spec, rune, rune.stances[stance_name], declaration)
        cases = [
            kernel_exec.case_line(LeftContext(left.kind), RightToken("letter", rune.name), right)
            for left, right in windows
        ]
        by_config = []
        for config in configs:
            features = frozenset() if config == "default" else frozenset(config.split("+"))
            by_config.append(
                tuple(
                    kernel_exec._settle_cases(
                        kernel_exec._spec_dump(projected), cases, features, decode=str, settled_only=True
                    )
                    for projected in projections
                )
            )
        answers.append(by_config)
    return answers


def _differs(python: dict | BaseException, crate: dict | BaseException) -> str | None:
    """Why the two outcomes disagree, or None when they agree."""
    if isinstance(python, dict) or isinstance(crate, dict):
        if python == crate:
            return None
        return f"Python's check gives {python!r} where the crate's gives {crate!r}"
    if (
        type(python) is type(crate)
        and str(python) == str(crate)
        and getattr(python, "bucket", None) == getattr(crate, "bucket", None)
    ):
        return None
    if not isinstance(python, LigatureOutgoingError | SettleError) and isinstance(
        crate, kernel_exec.KernelRunError
    ):
        return None
    return f"Python's check raises {python!r} where the crate's raises {crate!r}"


def _projections_differ(spec: ResolvedSpec, rune_raws: Mapping[str, dict]) -> str | None:
    """Where the crate's windows or projections differ from Python's, or None when they agree or Python builds none: a declaration Python cannot project is one the comparison of the checks covers."""
    try:
        windows = [tuple(token.rune or token.kind for token in window) for window in _right_windows(spec)]
        declared = _declarations(spec, rune_raws)
        dumps = [
            tuple(
                kernel_io.spec_json(projected)
                for projected in _projection_pair(
                    spec, spec.runes[name], spec.runes[name].stances[stance_name], declaration
                )
            )
            for name, stance_name, declaration in declared
        ]
    except Exception:
        return None
    configs, _overlays = ligature_outgoing_check.checked_configurations(spec)
    with mock.patch.object(kernel_exec, "_run_kernel_reaped", _REAPED):
        crate_windows, crate_dumps = kernel_exec.ligature_projections(
            spec, ligature_outgoing_check.outgoing_mappings(spec, rune_raws), configs
        )
    if crate_windows != windows:
        for position, (wanted, got) in enumerate(zip(windows, crate_windows)):
            if wanted != got:
                return f"window {position} is {list(wanted)} in Python and {list(got)} in the crate"
        return f"Python has {len(windows)} windows where the crate has {len(crate_windows)}"
    for (name, stance_name, _declaration), wanted, got in zip(declared, dumps, crate_dumps):
        for label, python_dump, crate_dump in zip(("actual", "expected"), wanted, got):
            if python_dump != crate_dump:
                offset = next(
                    (at for at, (left, right) in enumerate(zip(python_dump, crate_dump)) if left != right),
                    min(len(python_dump), len(crate_dump)),
                )
                start = max(0, offset - 160)
                return (
                    f"the {label} projection of {name}.{stance_name} differs at byte {offset}: Python has "
                    f"{python_dump[start : offset + 160]!r} where the crate has {crate_dump[start : offset + 160]!r}"
                )
    return None


def _check(
    spec: ResolvedSpec, rune_raws: Mapping[str, dict], widths: Sequence[int | None]
) -> dict | BaseException:
    """Run the Python check once and the crate's at each of `widths`, then the projection comparison, and return the Python check's outcome, raising `OutgoingParityError` when anything differs."""
    python = _python(spec, rune_raws)
    stand_in = kernel_exec._run_kernel is not _RUN_KERNEL
    answers = _stand_in_answers(spec, rune_raws) if stand_in else None
    for threads in widths:
        crate = _crate(spec, rune_raws, threads=threads, answers=answers)
        difference = _differs(python, crate)
        if difference is None:
            continue
        if threads is not None:
            difference += f" (the crate at {threads} threads)"
        configs, _overlays = ligature_outgoing_check.checked_configurations(spec)
        per_config = 4 * sum(1 for _ in _right_windows(spec)) if configs else 0
        if per_config > kernel_exec.SETTLE_WINDOW_BATCH:
            difference += f"; a configuration here has {per_config} windows, more than a batch of {kernel_exec.SETTLE_WINDOW_BATCH}, so Python may check a later batch's refusal after an earlier batch's mismatch"
        raise OutgoingParityError(difference)
    projected = _projections_differ(spec, rune_raws)
    if projected is not None:
        raise OutgoingParityError(projected)
    return python


def compare(
    spec: ResolvedSpec, rune_raws: Mapping[str, dict], *, widths: Sequence[int | None] = (None,)
) -> dict:
    """Run the Python check and the crate's over `spec` and `rune_raws` and return or raise what the Python check does, as the module docstring says, or raise `OutgoingParityError` when the two disagree. The crate's check runs once at each of `widths`, its thread count, `ligature_outgoing_check.outgoing_threads` for None, and each run must agree with the Python check's one."""
    outcome = _check(spec, rune_raws, widths)
    if isinstance(outcome, BaseException):
        raise outcome
    return outcome


def agree(
    spec: ResolvedSpec, rune_raws: Mapping[str, dict], *, widths: Sequence[int | None] = (None,)
) -> None:
    """`compare`, returning nothing whatever the check says of the spec: it raises `OutgoingParityError` when the two checks disagree and nothing else."""
    _check(spec, rune_raws, widths)


@contextlib.contextmanager
def checking(*modules: ModuleType) -> Iterator[None]:
    """Put `compare` in place of `validate_ligature_outgoing` in `ligature_outgoing_check` and in each of `modules` that imported it by name, for as long as the block runs."""
    with contextlib.ExitStack() as patches:
        for module in (ligature_outgoing_check, *modules):
            if getattr(module, "validate_ligature_outgoing", None) is _VALIDATE:
                patches.enter_context(mock.patch.object(module, "validate_ligature_outgoing", compare))
        yield


def main(argv: list[str] | None = None) -> int:
    """Run both checks over the real alphabet, settling through the kernel, and print each one's wall time, the crate process's resident peak, and the summary they agree on."""
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    parser.add_argument(
        "--threads",
        type=int,
        default=None,
        help="the crate's width (default: one a core, capped at the units)",
    )
    arguments = parser.parse_args(argv)
    spec = spec_load.load_default_spec()
    rune_raws = {
        path.stem: yaml.safe_load(path.read_text())
        for path in sorted(spec_load.DEFAULT_RUNES_DIR.glob("*.yaml"))
    }
    kernel_exec.ensure_built()
    start = time.perf_counter()
    python = _python(spec, rune_raws)
    python_seconds = time.perf_counter() - start
    mappings = ligature_outgoing_check.outgoing_mappings(spec, rune_raws)
    configs, overlays = ligature_outgoing_check.checked_configurations(spec)
    threads = (
        ligature_outgoing_check.outgoing_threads(len(mappings) * len(configs))
        if arguments.threads is None
        else arguments.threads
    )
    start = time.perf_counter()
    answer = kernel_exec.ligature_outgoing(spec, mappings, configs, threads=threads, timings=True)
    crate_seconds = time.perf_counter() - start
    crate = _crate(spec, rune_raws, threads=threads)
    difference = _differs(python, crate) or _projections_differ(spec, rune_raws)
    print(f"python: {python_seconds:.1f}s  {python!r}")
    resident = "unread" if answer.resident is None else f"{format_gb(answer.resident)} GB"
    print(f"crate:  {crate_seconds:.1f}s at {threads} threads, peak {resident} resident  {crate!r}")
    print(f"configurations {configs}, under the isolated overlay {overlays}")
    if difference is not None:
        print(f"DISAGREE: {difference}")
        return 1
    print("agree: the summaries, the windows and every projection are equal")
    return 0


if __name__ == "__main__":
    sys.exit(main())
