"""Build the review app's output directory, engine/out/review/: the table-diff corpus (`build_table_diff`), the accepted build as a snapshot holds it (`engine/review/snapshot.py`) against a build, which the program builds (`ams sweep review-corpus`, through `engine/review/review_corpus.py`; the head of `engine/sweep-blood/review_corpus.blood` describes the build), written as one unit shard per class, copies of both fonts, the static app files and, last, manifest.json, once the corpus passes its contract check (`engine/sweep-blood/review_check.blood`). `refresh-assets` copies the static app files over an existing corpus and restamps only that fingerprint component, without rebuilding any unit. A build into engine/out/review/ refuses while a review server that may serve this checkout listens (`refuse_the_served_corpus`); the artifact cycle builds beside it, at engine/out/review.next. Every form of the command refuses while the alphabet switch (`spec_load.RUNES_ENV`) is set outside the fault kit (`spec_load.small_alphabet_refusal`).

Usage:
    uv run python -m engine.review.build [--snapshot <dir>] [--new engine/out/build] [--out <dir>] [--scan-threads N]
    uv run python -m engine.review.build refresh-assets
"""

from __future__ import annotations

import argparse
import http.client
import json
import socket
import sys
import urllib.request
from pathlib import Path

from engine.pipeline import fingerprint, output_sink, spec_load
from engine.review import review_corpus, shards, snapshot, sweep_record
from engine.tools import ams_program, console

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
DEFAULT_OUT = REPO_ROOT / "engine" / "out" / "review"
STATIC_DIR = Path(__file__).resolve().parent / "static"

BUILD_COMMAND = "uv run python -m engine.review.build"
SERVE_COMMAND = "uv run python -m engine.review.serve"
REVIEW_SERVER_PORT = 7294

BUILD_OUT = REPO_ROOT / "engine" / "out" / "build"
# How many human units a batch of the review app's Queue holds.
BATCH_SIZE = 300

_FALLBACK_INDEX = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>AMS review corpus (placeholder)</title>
</head>
<body>
<main>
<h1>AMS review corpus</h1>
<p>This is the generator's placeholder page: the static app sources were not present under <code>engine/review/static/</code> when this directory was built. The data payload is complete — <a href="manifest.json">manifest.json</a> plus the unit shards under <code>units/</code>, and both fonts under <code>fonts/</code>.</p>
<p>Rebuild with <code>{build}</code>; serve with <code>{serve}</code>.</p>
</main>
</body>
</html>
"""


def _sha256(path: Path) -> str:
    return fingerprint.file_sha256(Path(path))


def copy_static(out_dir: Path, static_dir: Path = STATIC_DIR) -> list[str]:
    """Copy the static app files (`fingerprint.static_files`) into `out_dir`, and a fallback `index.html` naming the build and serve commands when the listing holds no `index.html`, and return their paths relative to it. Each file is renamed into place (`output_sink.replace_output`), so a tab that fetches it mid-copy gets the old bytes or the new ones, and one that already holds the bytes it would get is left in place. `ams sweep review-corpus` copies the same files the same way."""
    copied: list[str] = []
    if static_dir.is_dir():
        for source in fingerprint.static_files(static_dir):
            rel = source.relative_to(static_dir)
            output_sink.replace_output(out_dir / rel, source=source, keep_if_equal=True)
            copied.append(str(rel))
    if "index.html" not in copied:
        fallback = _FALLBACK_INDEX.format(build=BUILD_COMMAND, serve=SERVE_COMMAND)
        output_sink.replace_output(out_dir / "index.html", fallback, keep_if_equal=True)
        copied.append("index.html")
    return copied


def refresh_assets(out_dir: Path, repo_root: Path = REPO_ROOT) -> list[str]:
    """Copy `engine/review/static/` over an already-built corpus (`copy_static`, which leaves a file whose bytes come out the same in place) and restamp only the manifest's `static` fingerprint component. An app JS, CSS or HTML edit changes only that component, and no unit depends on it. Everything else stays as the build left it: `generated_at` and `repo_head`, every shard and both fonts. The autosave is keyed on `generated_at`, so a verdict session in progress is unaffected. `_check_output_files` runs afterwards over the files beside the manifest. If it finds errors, the original manifest is restored, because a restamped manifest over a broken corpus would look fresh to the next cycle, which would then skip the build that could repair it."""
    out_dir = Path(out_dir)
    repo_root = Path(repo_root)
    manifest_path = out_dir / "manifest.json"
    if not manifest_path.is_file():
        raise SystemExit(f"no corpus to refresh: {manifest_path} is missing")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    recorded = manifest.get("inputs_fingerprint") if isinstance(manifest, dict) else None
    if not isinstance(recorded, dict):
        raise SystemExit(
            f"{manifest_path} records no inputs_fingerprint, so there is no component to restamp; "
            f"rebuild the corpus with `{BUILD_COMMAND}`"
        )
    original = manifest_path.read_bytes()
    copied = copy_static(out_dir, repo_root / "engine" / "review" / "static")
    recorded["static"] = fingerprint.hash_paths(repo_root, fingerprint.static_paths(repo_root))
    _write_json(manifest_path, manifest)
    errors = _check_output_files(out_dir, manifest, repo_root)
    if errors:
        manifest_path.write_bytes(original)
        raise SystemExit(
            "contract check failed after the refresh, and the manifest is put back so the corpus still "
            "reads as stale:\n" + "\n".join(f"  - {line}" for line in errors)
        )
    return copied


def _write_json(path: Path, payload) -> None:
    """Write `payload` to `path` as indented ASCII JSON through a staging file that is renamed into place, streaming a non-empty list one element at a time, as the corpus build writes its shards and manifest.

    `refresh_assets` writes manifest.json, a dict that goes through `json.dumps` whole. A list's elements are each serialized inside a one-element list and the list's framing is stripped, so the C encoder writes the depth-1 indent (it handles `indent` for a one-shot dump on Python 3.14) and the bytes equal `json.dumps(payload, indent=1, ensure_ascii=True) + "\\n"`. Serializing a large list whole that way holds two full-size copies of the string at once, because the concatenation cannot resize the serialized string in place. `JSONEncoder.iterencode` would be simpler, but it uses the pure-Python encoder when it is not one-shot, which makes the write several times slower; stripping the framing adds under a third.

    The staging file is needed because nothing downstream detects a half-written corpus file: a failed encode or a killed write must leave the previous file intact, not a truncated shard or an empty manifest.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    staging = path.with_name(path.name + ".partial")
    try:
        with staging.open("w", encoding="utf-8", newline="\n") as handle:
            if isinstance(payload, list) and payload:
                handle.write("[")
                for index, fragment in enumerate(payload):
                    if index:
                        handle.write(",")
                    handle.write(json.dumps([fragment], indent=1, ensure_ascii=True)[1:-2])
                handle.write("\n]")
            else:
                handle.write(json.dumps(payload, indent=1, ensure_ascii=True))
            handle.write("\n")
        staging.replace(path)
    finally:
        staging.unlink(missing_ok=True)


def build_table_diff(
    out_dir: Path,
    snapshot_dir: Path | None,
    new_dir: Path = BUILD_OUT,
    *,
    after_font: Path | None = None,
    checkout: Path | None = None,
    repo_root: Path = REPO_ROOT,
    batch_size: int = BATCH_SIZE,
    static_dir: Path = STATIC_DIR,
    sweep_path: Path | None = None,
    context: int = sweep_record.SWEEP_CONTEXT,
    accept_method: str = sweep_record.METHOD,
    scan_threads: int | None = None,
) -> dict:
    """Build the table-diff corpus into `out_dir` with `ams sweep review-corpus` (`review_corpus.build_corpus`) and return its manifest: the accepted build in `snapshot_dir` (a snapshot, `engine/review/snapshot.py`) against the build in `new_dir`, its tables, windows heads, `Senior-Regular.otf` (or `after_font`), `kern.tsv` and kerning inventory, each unit one visible change, found with `context` letters of context around each changed letter by a candidate scan `scan_threads` threads wide (None derives the width, `review_corpus.scan_threads`), the rune files under `checkout`, or else under `repo_root`, spelling the changed letters. `sweep_path` is where the accept's sweep writes its record (`engine/review/sweep_record.py`; the command passes the checkout's, and None reads none): when the record there is the one for these inputs, swept by `accept_method` beside this `context`, each configuration's texts it found are candidates beside the certificates. An empty diff gives a corpus with no units, and so does a `snapshot_dir` of None, the build of a machine with no snapshot, whose manifest's `baseline` says no snapshot is present and whose before font is the after font. `out_dir` is made first, so a build refused before the binary runs leaves it as a refused build in the binary does. A snapshot or an input the build refuses, and a build the binary cannot finish, end it with `SystemExit` and the message that says why (`review_corpus.CorpusRefusal`). It prints the orphan shards the build deleted, if any, its summary line (`review_corpus.summary_line`) and what differs between the fonts that no unit shows (`review_corpus.unshown_lines`)."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    try:
        answer = review_corpus.build_corpus(
            out_dir,
            snapshot_dir,
            new_dir,
            after_font=after_font,
            checkout=repo_root if checkout is None else checkout,
            repo_root=repo_root,
            batch_size=batch_size,
            static_dir=static_dir,
            sweep_path=sweep_path,
            context=context,
            accept_method=accept_method,
            threads=scan_threads,
        )
    except review_corpus.CorpusRefusal as error:
        raise SystemExit(str(error)) from None
    if answer.pruned:
        print(f"Pruned {len(answer.pruned)} orphan shard(s): {', '.join(answer.pruned)}", file=sys.stderr)
    console.say(review_corpus.summary_line(answer, sweep_path), file=sys.stderr)
    for line in review_corpus.unshown_lines(answer):
        console.say(line, file=sys.stderr)
    return json.loads((out_dir / "manifest.json").read_text(encoding="utf-8"))


def _check_output_files(out_dir: Path, manifest: dict, repo_root: Path) -> list[str]:
    """Check the files beside the manifest: every shard the manifest lists is present and non-empty (a check that opens none), index.html exists, and each copied font matches the sha256 the manifest records and, when its `source`, read from `repo_root`, is there, the font it was copied from, byte for byte, since the kern units show the `kern` lookup. A build already guarantees the source comparison (the binary checks each copy against the digest it took when it loaded the font, `copy_font` in `engine/sweep-blood/corpus_files.blood`), and the cycle's corpus skip and `make verdict-ready` compare the manifest's after-font sha256 with `engine/out/build/Senior-Regular.otf`; the comparison here is for `refresh_assets`."""
    errors: list[str] = []
    for meta in manifest.get("classes", ()):
        for part in shards.class_shards(meta):
            shard_path = Path(out_dir) / part
            if not shard_path.is_file():
                errors.append(f"shard {part} is missing")
            elif shard_path.stat().st_size == 0:
                errors.append(f"shard {part} is empty")
    for side, record in (manifest.get("fonts") or {}).items():
        font_path = Path(out_dir) / record.get("file", "")
        if not font_path.exists():
            errors.append(f"fonts.{side}: {record.get('file')} is missing")
            continue
        digest = _sha256(font_path)
        if digest != record.get("sha256"):
            errors.append(f"fonts.{side}: sha256 mismatch")
        if isinstance(record.get("source"), str):
            source = Path(record["source"])
            if not source.is_absolute():
                source = Path(repo_root) / source
            if source.is_file() and _sha256(source) != digest:
                errors.append(f"fonts.{side}: the copy is not {record['source']} as it stands on disk")
    if not (Path(out_dir) / "index.html").exists():
        errors.append("index.html is missing")
    return errors


# --- CLI ------------------------------------------------------------------------


def review_server_listening(port: int = REVIEW_SERVER_PORT) -> bool:
    """Return whether something accepts connections on the review server's port (`engine.review.serve.PORT`). It is a bare socket check, not `engine.tools.review_server`, so the build's import closure stays inside the modules `engine/test_review_code_closure.py` allows."""
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.5):
            return True
    except OSError:
        return False


def review_server_root(port: int = REVIEW_SERVER_PORT) -> str | None:
    """Return the repo root the review server on `port` names in its /capabilities answer (`engine.review.serve.capabilities_payload`), or None when it names none: nothing answers, the server predates /capabilities, or the answer carries no root. A bare urllib call, for the same reason as `review_server_listening`."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/capabilities", timeout=2.0) as response:
            answer = json.loads(response.read())
    except OSError, ValueError, http.client.HTTPException:
        return None
    root = answer.get("root") if isinstance(answer, dict) else None
    return root if isinstance(root, str) else None


def refuse_the_served_corpus(out: Path) -> None:
    """Refuse a build into the corpus the review server serves while the server listens. A build rewrites the files the open tabs load and restamps the manifest their saves are keyed on; the artifact cycle builds beside the served corpus and lands the result with the verdict store (`landing.land_argv`, `ams sweep land`), which keeps the tabs working. A build into any other directory, a build while the listening server names another checkout as its root (`review_server_root`), such as a worktree's first pass beside the main checkout's server, and `refresh-assets`, which renames each file into place, are allowed; a server that names no root may serve this checkout, so it blocks the build. So is a build into a served corpus with no manifest (a first run, after engine/out/review was deleted under a running server), which no tab can have loaded, and which the artifact cycle builds in place because it has nothing to land beside."""
    if Path(out).resolve() != DEFAULT_OUT.resolve() or not (DEFAULT_OUT / "manifest.json").exists():
        return
    if not review_server_listening():
        return
    root = review_server_root()
    if root is not None and Path(root).resolve() != REPO_ROOT.resolve():
        return
    raise SystemExit(
        f"REFUSING TO BUILD: the review server is listening on port {REVIEW_SERVER_PORT} and serves {DEFAULT_OUT}, so a build "
        "there would rewrite the files under its open tabs. Run `make artifact-cycle`, which builds beside the served corpus "
        "and lands it with the verdict store while the server keeps running, or pass --out <dir> for a build elsewhere."
    )


def main(argv: list[str] | None = None) -> None:
    refusal = spec_load.small_alphabet_refusal("the review build")
    if refusal is not None:
        raise SystemExit(refusal)
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == "refresh-assets":
        parser = argparse.ArgumentParser(
            prog="engine.review.build refresh-assets", description=refresh_assets.__doc__
        )
        parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
        args = parser.parse_args(argv[1:])
        copied = refresh_assets(args.out)
        print(
            f"Refreshed {len(copied)} review asset(s) under {args.out}; the manifest's static component is "
            "restamped and nothing else moved",
            file=sys.stderr,
        )
        return

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--batch-size", type=int, default=BATCH_SIZE)
    parser.add_argument(
        "--snapshot",
        type=Path,
        help="the snapshot of the accepted build to compare against (`engine/review/snapshot.py`); the default is the current one under var/keep/review-snapshot/, and with none there the corpus has no units",
    )
    parser.add_argument(
        "--new",
        dest="new_dir",
        type=Path,
        default=BUILD_OUT,
        help="the build to compare, whose table, windows head and Senior-Regular.otf it reads",
    )
    parser.add_argument(
        "--scan-threads",
        type=int,
        help="the candidate scan's width, the threads of the program's process that scan at once, which the artifact cycle's plan states (`artifact_cycle.corpus_scan_threads`); unstated, AMS_REVIEW_SCAN_THREADS or the machine's cores (`review_corpus.scan_threads`)",
    )
    args = parser.parse_args(argv)
    refuse_the_served_corpus(args.out)
    try:
        accepted = args.snapshot
        if accepted is None:
            named = snapshot.read_current()
            if named.dangling:
                print(
                    f"review.build: the current snapshot, {named.name}, is gone, so this corpus compares with none; `make review-snapshot-remake` remakes the accepted one",
                    file=sys.stderr,
                )
            accepted = named.directory
        with snapshot.reading(args.new_dir):
            manifest = build_table_diff(
                args.out,
                accepted,
                args.new_dir,
                batch_size=args.batch_size,
                sweep_path=REPO_ROOT / sweep_record.RECORD_RELATIVE,
                scan_threads=args.scan_threads,
            )
    except snapshot.SnapshotError as error:
        raise SystemExit(f"review.build: {error}") from None
    except (ams_program.BuildError, ams_program.RunError) as error:
        raise SystemExit(f"review.build: the program failed: {error}") from None
    totals = manifest["totals"]
    print(
        f"Wrote {args.out} ({totals['units']} units, {totals['rows']} rows, {totals['batches']} batches)",
        file=sys.stderr,
    )


if __name__ == "__main__":
    main()
