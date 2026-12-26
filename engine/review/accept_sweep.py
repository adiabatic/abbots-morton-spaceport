"""The accept's sweep, which `make review-accept` runs before it takes the snapshot, so no settlement change enters the accepted snapshot unless a text in the Queue shows it.

The corpus build (`engine.review.build`, which the sweep binary runs, `engine/sweep-blood/review_scan.blood`) finds a letter's changes by shaping the certificates of its rules and every text that holds it with at most `sweep_record.SWEEP_CONTEXT` letters of context around it, so a change that only a longer context shows can be missed. The sweep closes that gap in two steps, both in one process of the sweep binary (`ams-sweep accept-sweep`, whose source, `engine/sweep-blood/accept_sweep.blood`, describes the sweep, its record and its answer at its head, run through `engine/review/snapshot_exec.py`). The window diff (`engine/sweep-blood/window_diff.blood`) compares the accepted snapshot's windows rows of the one table, `every-set`, with the new build's, once, where its rules changed, the letters the corpus build finds units for; it finds every window whose outcome changed, whatever the length of the text that reaches it, and makes witness texts for each cell change. Then the candidate scan shapes, under each combination of the stylistic sets the diff has a witness for, the six named configurations and the ten others, the corpus build's candidates for its changed letters and, beside them, each letter's witnesses that the corpus build's input sweep does not make, and the merge keeps only what no candidate shows. A combination outside the six keeps only the changes that are its own, which no configuration beneath it shows at the same place of the same text. A cell change the diff found that neither a candidate nor a witness shows is unwitnessed: the record lists it and the accept prints it with the window that makes it.

`ensure` finds or makes what the sweep found, its record (`engine/review/sweep_record.py`), keyed by the inputs it swept; a record whose key is the current inputs' answers for them, so no sweep runs again until an input moves. `refusal` is the accept's refusal while the record holds finds that the served corpus was not built with; the next corpus build reads the record, and the units its texts show are ordinary units of the corpus.
"""

from __future__ import annotations

import json
import tempfile
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from engine.review import review_corpus, snapshot_exec, sweep_record
from engine.tools import sweep_binary

REPO_ROOT = Path(__file__).resolve().parent.parent.parent


class SweepError(RuntimeError):
    """A sweep that cannot run: the snapshot it compares with does not read, the table diff refuses an input, a windows output the diff streams does not read, the scan has no width or fails, or the sweep binary does not build or fails."""


@dataclass(frozen=True)
class Outcome:
    """What `ensure` found: the record's path, the record for the current inputs (None when there is none and no sweep ran, or nothing can be swept), and whether this call ran the sweep and wrote it."""

    path: Path
    record: dict | None
    swept: bool = False


def summary(record: Mapping | None) -> str:
    """What a record found, in a clause: the changes the corpus build's candidates do not show, and the cell changes no text shows."""
    found = sweep_record.changes(record)
    missing = sweep_record.unwitnessed(record)
    if not found:
        clause = "nothing the corpus build's candidates do not show"
    else:
        configs = sorted({entry["config"] for entry in (record or {}).get("changes") or ()})
        clause = (
            f"{len(found)} change{'' if len(found) == 1 else 's'} the corpus build's candidates do not show, "
            f"under {', '.join(configs)}"
        )
    if missing:
        clause += f", and {len(missing)} cell change{'' if len(missing) == 1 else 's'} no witness shows"
    return clause


def ensure(
    *,
    store: Path,
    tables: Path,
    home: Path,
    record_path: Path | None = None,
    run: bool = True,
    spec=None,
    repo_root: Path = REPO_ROOT,
    ordinary_context: int = sweep_record.SWEEP_CONTEXT,
    threads: int | None = None,
    say: Callable[[str], None] = print,
) -> Outcome:
    """Find the sweep's record for the current inputs: the current snapshot under `home`, the build in `tables`, the corpus build's context and the sweep's method (`sweep_record.METHOD`), at `record_path`, by default `var/review/accept-sweep.json` beside the store (`sweep_record.RECORD_RELATIVE`). When none is there and `run` is set, run the sweep in one process of the sweep binary, its scan `threads` wide (`review_corpus.scan_threads` when None), and write the record; with no letter whose rules changed it writes a record that found nothing and diffs and shapes nothing. The binary says what each step runs, at the end what it found and what it cost, and a line for each cell change no text shows, and each line goes to `say` as it comes. The spec's dump goes on the first request of a sweep when `spec` is given or the store is this checkout's; for another checkout's store it is loaded only when the binary answers that a rule changed (`snapshot_exec.write_spec`). The binary runs with a lifeline, so a caller that dies leaves no sweep running and no record half written. Raises `SweepError` when the snapshot or a windows output does not read, when the table diff refuses an input, when the scan has no width or cannot run, when the spec does not load, and when the binary does not build or fails."""
    path = Path(record_path) if record_path is not None else Path(store).parent / sweep_record.RECORD_RELATIVE
    width = 1
    if run:
        try:
            width = max(1, review_corpus.scan_threads() if threads is None else threads)
        except RuntimeError as error:
            raise SweepError(f"the accept sweep's scan has no width: {error}") from None
    at_hand = spec is not None or Path(repo_root).resolve() == REPO_ROOT.resolve()
    try:
        with tempfile.TemporaryDirectory(prefix="accept-sweep-spec-") as scratch:
            spec_path = (
                snapshot_exec.write_spec(spec, repo_root, Path(scratch) / "spec.json")
                if run and at_hand
                else None
            )
            while True:
                request = {
                    "format": snapshot_exec.SWEEP_REQUEST_FORMAT,
                    "home": str(Path(home)),
                    "tables": str(Path(tables)),
                    "record": str(path),
                    "run": run,
                    "context": ordinary_context,
                    "spec": None if spec_path is None else str(spec_path),
                }
                ran = snapshot_exec.run(
                    ["accept-sweep", "-", f"--threads={width}"],
                    json.dumps(request).encode(),
                    lifeline=True,
                    say=say,
                )
                if snapshot_exec.line(ran.stdout, "accept-sweep") != {
                    "format": snapshot_exec.SWEEP_ANSWER_FORMAT,
                    "state": "unspelled",
                }:
                    break
                if spec_path is not None:
                    raise snapshot_exec.SnapshotAnswerError(
                        "accept-sweep asked for the spec with the spec in hand"
                    )
                spec_path = snapshot_exec.write_spec(spec, repo_root, Path(scratch) / "spec.json")
        answer = snapshot_exec.answer(
            ran.stdout,
            "accept-sweep",
            frozenset({"format", "state", "swept", "record"}),
            snapshot_exec.SWEEP_ANSWER_FORMAT,
        )
    except snapshot_exec.Refused as refusal:
        raise SweepError(str(refusal)) from None
    except (sweep_binary.SweepBuildError, sweep_binary.SweepRunError) as error:
        raise SweepError(f"the accept sweep cannot run: {error}") from None
    record = answer["record"]
    if (
        answer["state"] != "answered"
        or not isinstance(answer["swept"], bool)
        or (
            record is not None
            and (not isinstance(record, dict) or record.get("format") != sweep_record.RECORD_FORMAT)
        )
    ):
        raise SweepError(f"the accept sweep cannot run: accept-sweep answered {str(answer)[:300]}")
    return Outcome(path, record, swept=answer["swept"])


def refusal(manifest: Mapping, outcome: Outcome | None) -> str | None:
    """The accept's refusal while the record for the current inputs holds finds that the corpus was not built with (its `accept_sweep` component is not the record's, `sweep_record.component`), or None."""
    record = outcome.record if outcome is not None else None
    if outcome is None or not sweep_record.has_finds(record):
        return None
    recorded = manifest.get("inputs_fingerprint")
    if isinstance(recorded, dict) and recorded.get("accept_sweep") == sweep_record.component(record):
        return None
    count = len(sweep_record.changes(record))
    return (
        f"the accept's sweep found {count} change{'' if count == 1 else 's'} that the Queue does not show "
        f"({outcome.path}); `make artifact-cycle` adds {'it' if count == 1 else 'them'} to the corpus for verdicts"
    )
