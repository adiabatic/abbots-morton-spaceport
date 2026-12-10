"""The Python side of the review corpus build the sweep binary runs (`ams-sweep review-corpus`, whose module docstring in `engine/sweep-rs/src/review_corpus.rs` specifies the build, its request and its answer), beside `build.build_table_diff`, which the live build calls. `build_corpus` takes `build_table_diff`'s arguments, checks the snapshot (`snapshot.load`), writes the request (`request_document`), runs the binary and reads its answer strictly (`read_answer`); when the answer says a configuration changed and the request named no spec, it writes the spec's dump (`_write_spec`) into a scratch directory it removes when it ends and asks again with it, as `table_diff.config_diffs` does. The corpus the binary writes is the one `build_table_diff` writes over the same inputs, byte for byte, which the parity harness (`engine/tools/review_corpus_parity.py`) checks; nothing in the live build calls this module.

A snapshot `snapshot.load` refuses, and an input the binary refuses (it exits 1 with one line naming what is wrong), raise `CorpusRefusal` with that line. An answer that is not the one the crate's docstring specifies, a usage error and any other failure of the binary raise `CorpusAnswerError`, a `sweep_binary.SweepRunError`.
"""

from __future__ import annotations

import json
import subprocess
import tempfile
import threading
import warnings
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from engine.pipeline import fingerprint, kernel_io, spec_load
from engine.pipeline.alphabet import ALPHABET
from engine.review import build, diff_units, review_scan, snapshot, sweep_record
from engine.review.audit import BATCH_SIZE
from engine.tools import sweep_binary
from engine.tools.peak_rss import ReapedPeaks, reap_peaks_bytes

# The request's and the answer's `format` values, `review_corpus.rs`'s `REQUEST_FORMAT` and `ANSWER_FORMAT`.
REQUEST_FORMAT = "ams-review-corpus-request/1"
ANSWER_FORMAT = "ams-review-corpus-answer/1"
UNSPELLED = "unspelled"
BUILT = "built"
_UNSPELLED_KEYS = frozenset({"format", "state"})
_BUILT_COUNTS = ("units", "rows", "batches", "texts", "scan_ms", "threads", "sweep_texts")
_BUILT_KEYS = frozenset({"format", "state", "snapshot", "pruned", *_BUILT_COUNTS})


class CorpusAnswerError(sweep_binary.SweepRunError):
    """`review-corpus` answered something other than what `review_corpus.rs` specifies, or failed other than by refusing its input."""


class CorpusRefusal(RuntimeError):
    """A snapshot `snapshot.load` refuses, or an input `review-corpus` refuses. The message is one line."""


@dataclass(frozen=True)
class CorpusAnswer:
    """What `build_corpus` read of the binary's answer: the corpus's totals, the snapshot's digest or None, the texts the candidate scan shaped and its milliseconds, the scan's width as the binary capped it and as it was asked, the accept's sweep's texts taken as candidates, the orphan shards it deleted, and the last process's peaks."""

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
    peaks: ReapedPeaks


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
) -> dict:
    """The request for a corpus build into `out_dir`, as `review_corpus.rs` lays it out: the paths as `str(Path)` writes them, and the four the manifest names (the snapshot, the build, the before font, the snapshot's or else the after font, and the after font) also as `Path.resolve()` resolves them, which the crate compares with `repo_root` as given and resolves no path itself, as `build._relative` reads them; the scan's context, the batch size, the build's alphabet (`alphabet.ALPHABET`), the checkout's short head (`build._repo_head`) and the three fingerprint components that hash Python sources and the rune store (`fingerprint.font_inputs_value`, `review_code_value` and the `static` component over `fingerprint.static_paths`)."""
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
        "repo_head": build._repo_head(root),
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
    new_dir: Path = build.BUILD_OUT,
    *,
    after_font: Path | None = None,
    spec=None,
    repo_root: Path = build.REPO_ROOT,
    batch_size: int = BATCH_SIZE,
    static_dir: Path = build.STATIC_DIR,
    sweep_path: Path | None = None,
    context: int = diff_units.SWEEP_CONTEXT,
    accept_method: str = sweep_record.METHOD,
    scan_threads: int | None = None,
) -> CorpusAnswer:
    """Build the corpus `build.build_table_diff` builds over the same arguments in the sweep binary, at a scan width of `scan_threads`, or `review_scan.scan_threads` when None, and return its answer. The spec's dump is written only when the binary asks for it: `spec`'s (`kernel_io.write_spec`), or with `spec` None, the dump `ams-spec` makes of the store under `repo_root` (`spec_load.default_dump` for this checkout's, and `build.load_quiet_spec` for another's). Raises `CorpusRefusal` for a snapshot `snapshot.load` refuses or an input the binary refuses, and `CorpusAnswerError` for an answer `read_answer` refuses or any other failure of the binary."""
    new_dir = Path(new_dir)
    if snapshot_dir is not None:
        try:
            snapshot.load(Path(snapshot_dir))
        except snapshot.SnapshotError as error:
            raise CorpusRefusal(str(error)) from None
    width = max(1, review_scan.scan_threads() if scan_threads is None else scan_threads)
    font = Path(after_font) if after_font is not None else new_dir / "Senior-Regular.otf"
    with tempfile.TemporaryDirectory(prefix="review-corpus-spec-") as scratch:
        spec_path: Path | None = None
        while True:
            document = request_document(
                out_dir,
                snapshot_dir,
                new_dir,
                font,
                spec_path,
                repo_root=Path(repo_root),
                static_dir=Path(static_dir),
                sweep_path=sweep_path,
                accept_method=accept_method,
                context=context,
                batch_size=batch_size,
            )
            answer = _ask(document, width)
            if isinstance(answer, CorpusAnswer):
                return answer
            if spec_path is not None:
                raise CorpusAnswerError("review-corpus asked for the spec with the spec in hand")
            spec_path = Path(scratch) / "spec.json"
            _write_spec(spec, Path(repo_root), spec_path)


def _write_spec(spec, repo_root: Path, path: Path) -> None:
    """Write the spec's dump at `path`: `spec`'s, or with `spec` None, the store's under `repo_root`, loaded with its warnings suppressed as `build.load_quiet_spec` loads it, and for this checkout's own store the loader's dump as it stands (`spec_load.default_dump`), with no spec rebuilt from it."""
    if spec is not None:
        kernel_io.write_spec(spec, path)
    elif repo_root.resolve() == build.REPO_ROOT.resolve():
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            path.write_bytes(spec_load.default_dump(switch=False))
    else:
        kernel_io.write_spec(build.load_quiet_spec(repo_root), path)


def _ask(document: dict, width: int) -> CorpusAnswer | None:
    """Run `review-corpus` over `document` at `width` threads and read its answer: a `CorpusAnswer`, or None when it asks for the spec."""
    sweep_binary.ensure_built()
    process = sweep_binary.spawn(["review-corpus", "-", f"--threads={width}"], stdin=subprocess.PIPE)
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
    if (
        not all(type(count) is int and count >= 0 for count in counts)
        or not (record["snapshot"] is None or isinstance(record["snapshot"], str))
        or not isinstance(pruned, list)
        or not all(isinstance(name, str) for name in pruned)
        or pruned != sorted(set(pruned))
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
        peaks,
    )


def summary_line(answer: CorpusAnswer, sweep_path: Path | None) -> str:
    """The corpus build's summary line, as `build.build_table_diff` prints it, from the binary's answer and the whole process's peak, which holds its table diff and its scan."""
    peak = answer.peaks.resident
    return (
        f"review-corpus: {answer.units} units against "
        + (f"the snapshot {answer.snapshot[:12]}" if answer.snapshot is not None else "no snapshot")
        + f"; {answer.texts} texts shaped in {answer.scan_ms / 1000:.1f}s"
        + (f", {answer.sweep_texts} of them the accept sweep's ({sweep_path})" if answer.sweep_texts else "")
        + f", by one review-corpus process asked for {answer.threads_asked} threads, peaking at "
        + ("an unread resident size" if peak is None else f"{peak / 1e9:.2f} GB resident")
    )


def main(argv: Sequence[str] | None = None) -> None:
    """Build a corpus in the binary from the command line, with `engine.review.build`'s arguments and its refusals: while the alphabet switch is set (`spec_load.small_alphabet_refusal`), and into the corpus a listening review server serves (`build.refuse_the_served_corpus`)."""
    import argparse
    import sys

    refusal = spec_load.small_alphabet_refusal("the review build")
    if refusal is not None:
        raise SystemExit(refusal)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=build.DEFAULT_OUT)
    parser.add_argument("--snapshot", type=Path)
    parser.add_argument("--new", dest="new_dir", type=Path, default=build.BUILD_OUT)
    parser.add_argument("--sweep", type=Path, default=build.REPO_ROOT / sweep_record.RECORD_RELATIVE)
    parser.add_argument("--batch-size", type=int, default=BATCH_SIZE)
    parser.add_argument("--scan-threads", type=int)
    args = parser.parse_args(argv)
    build.refuse_the_served_corpus(args.out)
    try:
        answer = build_corpus(
            args.out,
            args.snapshot if args.snapshot is not None else snapshot.current(),
            args.new_dir,
            batch_size=args.batch_size,
            sweep_path=args.sweep,
            scan_threads=args.scan_threads,
        )
    except CorpusRefusal as error:
        raise SystemExit(str(error)) from None
    print(summary_line(answer, args.sweep), file=sys.stderr)


if __name__ == "__main__":
    main()
