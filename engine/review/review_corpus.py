"""The Python side of the review corpus build, which the sweep binary runs (`ams-sweep review-corpus`, whose source, `engine/sweep-blood/review_corpus.blood`, specifies the build, its request and its answer at its head). `build_corpus` checks the snapshot (`snapshot.load`), writes the request (`request_document`), runs one process of the binary and reads its answer strictly (`read_answer`). `build.build_table_diff` calls it, and `build`'s command line is the corpus build the artifact cycle and `make review-build` run.

The request carries what the binary does not compute: the paths as Python resolves them, the alphabet, the checkout's short head (`git rev-parse`), the commit the snapshot stands for (`snapshot.pointer_commit`, which runs `git log` here, so the binary runs no git), and the fingerprint components that hash Python sources and the rune store. The spec's dump goes on the first request whenever the build has a snapshot and the dump is at hand: the caller's spec (`kernel_io.write_spec`), or this checkout's store as the loader dumps it (`spec_load.default_dump`), so the table diff runs once. For another checkout's store, which the loader must load and resolve first, the first request names none, and only when the binary answers that a configuration changed does `build_corpus` load the spec, write its dump into a scratch directory it removes when it ends, and ask again.

A snapshot `snapshot.load` refuses, and an input the binary refuses or a build it cannot finish (it exits 1 with a message naming what is wrong: a file that does not read or write, an input no writer makes, or a corpus that fails its contract check), raise `CorpusRefusal` with that message. An answer that is not the one specified there, a usage error and any other failure of the binary raise `CorpusAnswerError`, a `sweep_binary.SweepRunError`; a binary that does not build raises `sweep_binary.SweepBuildError`.
"""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import threading
import warnings
from dataclasses import dataclass
from pathlib import Path

from engine.pipeline import fingerprint, kernel_io, spec_exec, spec_load
from engine.pipeline.alphabet import ALPHABET
from engine.review import snapshot
from engine.review.enrich import load_spec
from engine.tools import memory_budget, sweep_binary
from engine.tools.peak_rss import ReapedPeaks, format_gb, reap_peaks_bytes

REPO_ROOT = Path(__file__).resolve().parent.parent.parent

# The request's and the answer's `format` values, `review_corpus.blood`'s `CORPUS_REQUEST_FORMAT` and `CORPUS_ANSWER_FORMAT`.
REQUEST_FORMAT = "ams-review-corpus-request/1"
ANSWER_FORMAT = "ams-review-corpus-answer/1"
UNSPELLED = "unspelled"
BUILT = "built"
_UNSPELLED_KEYS = frozenset({"format", "state"})
_BUILT_COUNTS = (
    "units",
    "rows",
    "batches",
    "texts",
    "scan_ms",
    "threads",
    "sweep_texts",
)
_BUILT_KEYS = frozenset({"format", "state", "snapshot", "pruned", "unshown", *_BUILT_COUNTS})
# What one worker of the candidate scan holds, the divisor of `scan_threads`. The scan runs in threads of one process of the sweep binary, the corpus build's `review-corpus` and the accept's sweep's `accept-sweep`. A worker holds a HarfBuzz shaper over each font, which maps the font file and loads its layout tables at the first text, its scratch runs, and the reductions of the item it is on. The process holds the rest until its scan ends, a share that grows with the diff, with its changed letters times its configurations and with its changed join rows: the request, every configuration's candidates and witnesses packed at once, every item's reductions and every join group's shaped texts, held until the threads finish, and the answer. The constant is an upper bound measured on another kernel, as every reading below is. The readings are the whole process's resident peak on the 18-core M5 Pro 48 GiB MacBook Pro in Low Power Mode, taken from a process that ran the scan alone. Over the table diff of the accepted snapshot 15cd082c53c0 against the build of commit 6d86f180, three runs at each width: 26.3 to 26.4 MB at one worker, 31.6 to 31.8 at two, 41.9 to 42.1 at four, 53.7 to 54.2 at six, 64.0 to 65.1 at eight, 84.9 to 85.3 at twelve and 115.8 at eighteen; each worker past the first adds about 5 MB, most of it the font files' mapped pages. Over a stress diff built by hand for the reading, the snapshot 5e50de8426b4's diff against the same build with three hundred random extra texts a configuration and the after font's GSUB table removed, so that nearly every candidate is a substitution, two runs at each width: 129.3 to 133.1 MB at one worker and 139.3 to 139.4 at eighteen, the process's share there outweighing the workers'. The highest share a worker has of the peak is the one-worker reading, which carries the process's share too, so every worker is booked at the stress diff's, 133.1 MB rounded up to 134 MB, which covers the process over those two diffs at every width measured and bounds no larger diff's. The accept's sweep, by hand or in `make review-accept`, scans at the width this constant derives in its one `accept-sweep` process (`accept_sweep.ensure`), after that process has diffed the tables and each changed configuration's windows rows one after another, and nothing a pool books runs beside it: the accept holds the pass lock while it sweeps. Its peak falls in the window diffs, before the scan starts, and its scan's threads add less than the process gave back once the diffs ended: over the accepted snapshot 15cd082c53c0 against the build whose tables' stamp begins 8ee448ab, 907,476 changed windows in 120 cell changes over six configurations, the process peaked at 0.364 to 0.389 GB resident at one thread (two runs, one at the corpus build's context and one at none) and at 0.392 to 0.422 GB at eighteen (four runs, three at the corpus build's context, one of them an accept's dry run, and one at none), each read as the children's `ru_maxrss` once the binary was reaped or as the highest of `ps` samples taken every 50 to 100 ms through the run, which agree where both were taken, and at 0.256 to 0.300 GB of footprint (the record's `cost.peak_diff_bytes`), none of them with the table for every combination of the stylistic sets, whose windows rows are diffed last where both sides hold it. That table adds its own diff's share: on the 12-core M4 Pro 48 GiB Mac mini, over an edit that no configuration's table shows, its diff and the scan of four combinations peaked at 0.426 GB resident and 0.281 GB of footprint, and over ·Tea's two stances put in the other order, which changes 58 million windows, the sweep peaked at 2.53 GB resident with the table and 2.05 GB without. It sits inside `memory_budget`'s reserve, which no width here books, as the corpus build's Python process does. The corpus build scans in threads of its own `review-corpus` process (`review_corpus.build_corpus`) at the width the cycle's plan gives it (`artifact_cycle.corpus_scan_threads`): one thread beside gate:conform's sweep or gate:engine-contracts' pool, where `CORPUS_BUILD_BYTES` books the whole process, and otherwise as many threads of this constant as fit beside gate:make-test's pool. There a thread past the first adds about 4 MB (the process's peak over the snapshot 15cd082c53c0 against the build whose tables' stamp begins d8047de1: 0.318 to 0.322 GB at one thread, 0.389 to 0.392 GB at eighteen), so the booking covers its threads, and from the third thread the process's table diff and corpus too; the build's Python process and what the first threads' booking leaves of the binary's sit inside `memory_budget`'s reserve. Each build's summary line prints its process's peak and the width it asked for, and each accept sweep's record its process's peaks; re-measure when the diffs the scan meets grow (more changed letters, configurations or join rows, the accept sweep's texts, or its witnesses), when the alphabet grows, since a changed letter's candidates grow with its square, when the accept's window diffs grow, or when an item or the process holds more.
REVIEW_SCAN_WORKER_BYTES = 134_000_000

_THREADS_ENV = "AMS_REVIEW_SCAN_THREADS"


class CorpusAnswerError(sweep_binary.SweepRunError):
    """`review-corpus` answered something other than what `review_corpus.blood` specifies, or failed other than by exiting 1."""


class CorpusRefusal(RuntimeError):
    """A snapshot `snapshot.load` refuses, or an input `review-corpus` refuses or a build it cannot finish, with the message that says which."""


@dataclass(frozen=True)
class CorpusAnswer:
    """What `build_corpus` read of the binary's answer: the corpus's totals, the snapshot's digest or None, the texts the candidate scan shaped and its milliseconds, the scan's width as the binary capped it and as it was asked, the accept's sweep's texts taken as candidates, the orphan shards it deleted, a line for each difference between the fonts that no unit shows, and the process's peaks."""

    units: int
    rows: int
    batches: int
    snapshot: str | None
    texts: int
    scan_ms: int
    threads: int
    threads_asked: int
    sweep_texts: int
    pruned: tuple[str, ...]
    unshown: tuple[str, ...]
    peaks: ReapedPeaks


def scan_threads(*, total_bytes: int | None = None) -> int:
    """How many threads the candidate scan runs when its caller states no width, in the corpus build's `review-corpus` process (`build_corpus`) or the accept sweep's `accept-sweep` process (`accept_sweep.ensure`): `AMS_REVIEW_SCAN_THREADS` whenever it is set, and otherwise as many workers of `REVIEW_SCAN_WORKER_BYTES` as `memory_budget.how_many_fit` finds room for, capped at the cores this process may run on (`memory_budget.usable_cores`), and at least one. A stated width is floored at one and not capped here, since the binary caps it at the cores and its items, and a value that is not a bare count raises. `total_bytes` is a keyword so a test can compute the width for an invented machine."""
    stated = os.environ.get(_THREADS_ENV)
    if stated is not None:
        try:
            return max(1, int(stated))
        except ValueError:
            raise RuntimeError(
                f"{_THREADS_ENV}={stated!r} is not a width: it takes a bare decimal count of threads, and leaving it unset is what asks for the width this machine derives."
            ) from None
    return memory_budget.how_many_fit(
        REVIEW_SCAN_WORKER_BYTES, cap=memory_budget.usable_cores(), total_bytes=total_bytes
    )


def repo_head(repo_root: Path) -> str:
    """The checkout's short head, the manifest's `repo_head`, or `unknown` where git cannot say."""
    try:
        return subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
    except OSError, subprocess.CalledProcessError:
        return "unknown"


def quiet_spec(repo_root: Path):
    """The spec of the store under `repo_root`, loaded with its warnings suppressed."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return load_spec(repo_root)


def request_document(
    out_dir: Path,
    snapshot_dir: Path | None,
    new_dir: Path,
    after_font: Path,
    spec_path: Path | None,
    *,
    repo_root: Path,
    static_dir: Path,
    sweep_path: Path | None,
    accept_method: str,
    context: int,
    batch_size: int,
    commit: str | None,
) -> dict:
    """The request for a corpus build into `out_dir`, as `review_corpus.blood` lays it out: the paths as `str(Path)` writes them, and the four the manifest names (the snapshot, the build, the before font, the snapshot's or else the after font, and the after font) also as `Path.resolve()` resolves them, which the binary compares with `repo_root` as given and resolves no path itself; the scan's context, the batch size, the build's alphabet (`alphabet.ALPHABET`), the checkout's short head (`repo_head`), the snapshot's commit (`commit`, from `snapshot.pointer_commit`, None with no snapshot) and the three fingerprint components that hash Python sources and the rune store (`fingerprint.font_inputs_value`, `review_code_value` and the `static` component over `fingerprint.static_paths`)."""
    root = Path(repo_root)
    before_font = Path(after_font) if snapshot_dir is None else Path(snapshot_dir) / snapshot.FONT_NAME
    return {
        "format": REQUEST_FORMAT,
        "out": str(Path(out_dir)),
        "snapshot": None if snapshot_dir is None else str(Path(snapshot_dir)),
        "new": str(Path(new_dir)),
        "after_font": str(Path(after_font)),
        "spec": None if spec_path is None else str(spec_path),
        "repo_root": str(root),
        "static_dir": str(Path(static_dir)),
        "sweep_record": None if sweep_path is None else str(Path(sweep_path)),
        "accept_method": accept_method,
        "context": context,
        "batch_size": batch_size,
        "alphabet": sorted(ALPHABET),
        "repo_head": repo_head(root),
        "commit": commit,
        "inputs_fingerprint": {
            "font_inputs": fingerprint.font_inputs_value(root),
            "review_code": fingerprint.review_code_value(root),
            "static": fingerprint.hash_paths(root, fingerprint.static_paths(root)),
        },
        "resolved": {
            "snapshot": None if snapshot_dir is None else str(Path(snapshot_dir).resolve()),
            "new": str(Path(new_dir).resolve()),
            "before_font": str(before_font.resolve()),
            "after_font": str(Path(after_font).resolve()),
        },
    }


def build_corpus(
    out_dir: Path,
    snapshot_dir: Path | None,
    new_dir: Path,
    *,
    after_font: Path | None,
    spec,
    repo_root: Path,
    batch_size: int,
    static_dir: Path,
    sweep_path: Path | None,
    context: int,
    accept_method: str,
    threads: int | None,
) -> CorpusAnswer:
    """Build the corpus of `snapshot_dir` against `new_dir` into `out_dir` in the sweep binary, its candidate scan `threads` wide, or as wide as `scan_threads` derives when None, and return its answer. The spec's dump goes on the first request when there is a snapshot and the dump is at hand (`spec`'s, or this checkout's store's); for another checkout's store it is loaded only when the binary asks for it (the module docstring says why). Raises `CorpusRefusal` for a snapshot `snapshot.load` refuses or a build the binary refuses or cannot finish, and `CorpusAnswerError` for an answer `read_answer` refuses or any other failure of the binary."""
    new_dir = Path(new_dir)
    root = Path(repo_root)
    commit: str | None = None
    if snapshot_dir is not None:
        try:
            accepted = snapshot.load(Path(snapshot_dir))
        except snapshot.SnapshotError as error:
            raise CorpusRefusal(str(error)) from None
        commit = snapshot.pointer_commit(accepted.digest, root)
    width = max(1, scan_threads() if threads is None else threads)
    font = Path(after_font) if after_font is not None else new_dir / snapshot.FONT_NAME
    at_hand = spec is not None or root.resolve() == REPO_ROOT.resolve()
    with tempfile.TemporaryDirectory(prefix="review-corpus-spec-") as scratch:
        spec_path: Path | None = None
        if snapshot_dir is not None and at_hand:
            spec_path = _write_spec(spec, root, Path(scratch) / "spec.json")
        while True:
            document = request_document(
                out_dir,
                snapshot_dir,
                new_dir,
                font,
                spec_path,
                repo_root=root,
                static_dir=Path(static_dir),
                sweep_path=sweep_path,
                accept_method=accept_method,
                context=context,
                batch_size=batch_size,
                commit=commit,
            )
            answer = _ask(document, width)
            if isinstance(answer, CorpusAnswer):
                return answer
            if spec_path is not None:
                raise CorpusAnswerError("review-corpus asked for the spec with the spec in hand")
            spec_path = _write_spec(spec, root, Path(scratch) / "spec.json")


def _write_spec(spec, repo_root: Path, path: Path) -> Path:
    """Write the spec's dump at `path` (`_dump_spec`) and return `path`. A store that does not load, whatever the loader raises for it, ends the build with `CorpusRefusal` and the loader's message on one line, prefixed `review.build:`, rather than a traceback."""
    try:
        return _dump_spec(spec, repo_root, path)
    except (
        spec_load.SpecError,
        spec_exec.SpecBuildError,
        spec_exec.SpecRunError,
        OSError,
        ValueError,
    ) as error:
        message = "; ".join(line.strip() for line in str(error).splitlines() if line.strip())
        raise CorpusRefusal(f"review.build: the spec does not load: {message}") from None


def _dump_spec(spec, repo_root: Path, path: Path) -> Path:
    """Write the spec's dump at `path` and return `path`: `spec`'s, or with `spec` None, the store's under `repo_root`, loaded with its warnings suppressed, and for this checkout's own store the loader's dump as it stands (`spec_load.default_dump`), with no spec rebuilt from it."""
    if spec is not None:
        kernel_io.write_spec(spec, path)
    elif repo_root.resolve() == REPO_ROOT.resolve():
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            path.write_bytes(spec_load.default_dump(switch=False))
    else:
        kernel_io.write_spec(quiet_spec(repo_root), path)
    return path


def _ask(document: dict, width: int) -> CorpusAnswer | None:
    """Run `review-corpus` over `document` at `width` threads and read its answer: a `CorpusAnswer`, or None when it asks for the spec. The binary gets the read end of a pipe as its lifeline (`--lifeline`), whose write end this process holds until the binary is reaped and never passes to another child, so however this process ends, by any signal, SIGKILL among them, the kernel closes it and the binary stops at once, before it writes the manifest, rather than finish a corpus for a pass that is gone."""
    sweep_binary.ensure_built()
    lifeline, held = os.pipe()
    try:
        process = sweep_binary.spawn(
            ["review-corpus", "-", f"--threads={width}", f"--lifeline=/dev/fd/{lifeline}"],
            stdin=subprocess.PIPE,
            pass_fds=(lifeline,),
        )
    except BaseException:
        os.close(held)
        raise
    finally:
        os.close(lifeline)
    try:
        return _answered(process, document, width)
    finally:
        os.close(held)


def _answered(process: subprocess.Popen, document: dict, width: int) -> CorpusAnswer | None:
    """Write `document` to the binary's standard input, read its answer and reap it (`_ask`)."""
    assert process.stdin is not None and process.stdout is not None and process.stderr is not None
    stdout, stderr = process.stdout, process.stderr
    taken: list[bytes] = []
    reader = threading.Thread(target=lambda: taken.append(stderr.read()), daemon=True)
    reader.start()
    with stdout, stderr:
        try:
            try:
                process.stdin.write((json.dumps(document, separators=(",", ":")) + "\n").encode())
                process.stdin.close()
            except BrokenPipeError:
                pass
            answer = stdout.read()
            peaks = reap_peaks_bytes(process)
            returncode = process.wait()
        except BaseException:
            process.kill()
            process.wait()
            raise
        reader.join()
    errors = (taken[0] if taken else b"").decode(errors="replace").strip()
    if returncode == 1:
        raise CorpusRefusal(errors.removeprefix("ams-sweep: "))
    if returncode != 0:
        raise CorpusAnswerError(f"the sweep binary exited {returncode} on review-corpus: {errors}")
    if errors:
        raise CorpusAnswerError(f"the sweep binary wrote to stderr on a clean review-corpus exit: {errors}")
    return read_answer(answer, peaks, width)


def read_answer(stdout: bytes, peaks: ReapedPeaks, width: int) -> CorpusAnswer | None:
    """Read the binary's answer, refusing with `CorpusAnswerError` anything but one JSON line in `ANSWER_FORMAT`: `{"format", "state": "unspelled"}`, read as None, or a built corpus's record with exactly its fields, each count a non-negative integer, the snapshot a string or null, and the pruned shards a sorted list of distinct names."""
    if not stdout.endswith(b"\n") or b"\n" in stdout[:-1]:
        raise CorpusAnswerError("review-corpus answered other than one line")
    try:
        record = json.loads(stdout)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise CorpusAnswerError(f"review-corpus's answer is not JSON: {error}") from None
    if not isinstance(record, dict) or record.get("format") != ANSWER_FORMAT:
        raise CorpusAnswerError(f"review-corpus's answer is not an {ANSWER_FORMAT} document")
    state = record.get("state")
    if state == UNSPELLED and record.keys() == _UNSPELLED_KEYS:
        return None
    if state != BUILT or record.keys() != _BUILT_KEYS:
        raise CorpusAnswerError(f"review-corpus answered the state {state!r} with the keys {sorted(record)}")
    counts = [record[key] for key in _BUILT_COUNTS]
    pruned = record["pruned"]
    unshown = record["unshown"]
    if (
        not all(type(count) is int and count >= 0 for count in counts)
        or not (record["snapshot"] is None or isinstance(record["snapshot"], str))
        or not isinstance(pruned, list)
        or not all(isinstance(name, str) for name in pruned)
        or pruned != sorted(set(pruned))
        or not isinstance(unshown, list)
        or not all(isinstance(line, str) and line for line in unshown)
    ):
        raise CorpusAnswerError(f"review-corpus answered a malformed record: {str(record)[:300]}")
    units, rows, batches, texts, scan_ms, threads, sweep_texts = counts
    return CorpusAnswer(
        units,
        rows,
        batches,
        record["snapshot"],
        texts,
        scan_ms,
        threads,
        width,
        sweep_texts,
        tuple(pruned),
        tuple(unshown),
        peaks,
    )


def unshown_lines(answer: CorpusAnswer) -> list[str]:
    """The lines the corpus build prints for what differs between the two fonts that no unit shows, the manifest's `font_changes.unshown` (the head of `engine/sweep-blood/review_rest.blood` says what gets one), after one that counts them; none where there is none. An accept takes these differences with the units."""
    if not answer.unshown:
        return []
    count = len(answer.unshown)
    return [
        f"review.build: {count} difference{'' if count == 1 else 's'} between the fonts that no unit shows, which an accept takes with the units:",
        *(f"  {line}" for line in answer.unshown),
    ]


def summary_line(answer: CorpusAnswer, sweep_path: Path | None) -> str:
    """The corpus build's summary line: its units, the snapshot, the texts its candidate scan shaped and how long that took, those of them the accept's sweep found (`sweep_path`'s record), and the width the binary was asked for with the process's peak, which holds its table diff, its scan and the corpus until it is written."""
    peak = answer.peaks.resident
    return (
        f"review.build table-diff: {answer.units} units against "
        + (f"the snapshot {answer.snapshot[:12]}" if answer.snapshot is not None else "no snapshot")
        + f"; {answer.texts} texts shaped in {answer.scan_ms / 1000:.1f}s"
        + (f", {answer.sweep_texts} of them the accept sweep's ({sweep_path})" if answer.sweep_texts else "")
        + f", by one review-corpus process asked for {answer.threads_asked} threads, peaking at "
        + ("an unread resident size" if peak is None else f"{format_gb(peak)} GB resident")
    )
