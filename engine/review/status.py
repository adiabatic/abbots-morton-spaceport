"""The review corpus's readiness: whether the table-diff corpus may be adjudicated and accepted. `make verdict-ready` prints it with the review server's row added (`engine/tools/verdict_ready.py`), the review server's /status answers it, the accept refuses while its blocking rows fail, and a green artifact-cycle pass ends with its checklist. The sweep binary computes every row (`ams-sweep review-status`, whose module doc in `engine/sweep-rs/src/review_status.rs` specifies each row, the request and the answer); `compute_status` writes the request (`status_request`), runs the binary and returns the status dict it answers, whose shape the server's /status, the checklist and the accept's refusals read.

The request carries the two inputs that are Python's or git's: the table-diff components the sources and the current snapshot give now (`table_diff_inputs`, which hashes the pipeline's Python through `engine/pipeline/fingerprint.py`), computed only when the manifest records a fingerprint to compare them with and null when the recompute raises, and what git says of the tracked pointer (`snapshot.git_facts`), asked only when the manifest's baseline names a digest.

`compute_status` builds nothing and waits on no build, since the review server answers /status with it: the binary must be the one its sources build (`sweep_binary.require_current`, read holding the relink lock shared), and a build that holds the lock is waited for only `sweep_binary.BUSY_WAIT_SECONDS`. When the binary cannot answer, because it is missing or stale (its stamp absent, not text or another sources' digest), busy being rebuilt, refuses the request, or answers something this module does not read (`_read_answer`), the status is not ready and every row the binary computes (`ROWS`) fails as not checked, with one reason and one remedy (`not_checked`): `make sweep-build` for a missing or stale binary, waiting for the build for a busy one, and for a request the binary refuses or an answer this module does not read, starting the asking process again when the Python that writes the request and reads the answer has changed on disk since this process loaded it (`snapshot_exec.code_moved`): a restart of the review server, or running the command again (`_code_moved_remedy`), and `make sweep-build` otherwise. The rows Python adds, the server's own, are computed as usual by their callers. A corpus that a pass lands while the check runs is handled in `compute_status`: the rows that rest on Python's read of the manifest fail as not checked when the binary read another corpus.

`load_human_unit_ids` reads the served corpus's human unit ids, which the review server gives its store as the served corpus (`served_corpus` in `serve.main`).
"""

from __future__ import annotations

import json
import sys
from collections.abc import Callable, Collection
from pathlib import Path

from engine.pipeline import fingerprint
from engine.review import snapshot_exec
from engine.review.verdict_store import file_signature
from engine.tools import sweep_binary

# Where the snapshots and the tracked pointer are under the repo root (`engine.review.snapshot.DEFAULT_HOME`, `POINTER_PATH`), named here so this module imports the snapshot only at a call.
SNAPSHOT_HOME = Path("var") / "keep" / "review-snapshot"
POINTER = Path("engine") / "review-snapshot.json"

# The `format` values of `review_status.rs`'s request and answer.
STATUS_REQUEST_FORMAT = "ams-review-status-request/1"
STATUS_ANSWER_FORMAT = "ams-review-status/1"

# The rows the binary computes, in the order it answers them, and those of them that block readiness.
ROWS = ("corpus", "freshness", "gates", "snapshot", "verdict_store", "blanks", "diff")
BLOCKING = ("corpus", "freshness", "gates", "snapshot", "verdict_store")
LEVELS = frozenset({"ok", "warn", "fail"})
STATUS_KEYS = frozenset({"ready", "corpus", "checks", "orphans", "conflicts"})
CORPUS_KEYS = frozenset({"dir", "generated_at", "repo_head", "mode"})

BUILD_REMEDY = "make sweep-build"
BUSY_REMEDY = "wait for the sweep binary's build to end"
RESTART_REMEDY = "restart the review server"
RERUN_REMEDY = "run the command again"
# The rows that rest on what Python read of the manifest before the binary read it (`compute_status`).
MOVED_ROWS = frozenset({"freshness", "blanks", "diff"})


def load_human_unit_ids(review_dir) -> frozenset[str]:
    """Return the human unit ids the manifest under `review_dir` lists. Raises `TypeError` unless they are a list of `u-` strings, `ValueError` when one is listed twice, and what reading the manifest raises."""
    manifest = json.loads((Path(review_dir) / "manifest.json").read_text())
    persisted = manifest["human_unit_ids"]
    if not isinstance(persisted, list) or not all(
        isinstance(unit, str) and unit.startswith("u-") for unit in persisted
    ):
        raise TypeError("manifest human_unit_ids must be a list of u- ids")
    if len(persisted) != len(set(persisted)):
        raise ValueError("manifest human_unit_ids must be unique")
    return frozenset(persisted)


def _load_json_dict(path) -> dict | None:
    try:
        data = json.loads(Path(path).read_text())
    except OSError, ValueError:
        return None
    return data if isinstance(data, dict) else None


def table_diff_inputs(repo_root, snapshot_home=None, build_out=None) -> dict:
    """Return the table-diff components the sources and the current snapshot give now (`fingerprint.table_diff_values`): the record of the snapshot `current` names under `snapshot_home`, by default `var/keep/review-snapshot` under `repo_root`, the tables' stamp the sources give (`run_build.tables_inputs`), or with `build_out` the stamp the windows heads of the build there carry (`snapshot.tables_stamp`), which is what a build over it would copy, the artifact cycle's question when it decides whether to skip the corpus build, and the accept sweep's record under `repo_root` that applies to the snapshot, that stamp and the Senior-Regular.otf in `build_out`, by default engine/out/build (`sweep_record.component_for`). A dangling `current` counts as no snapshot, and one that names nothing raises `snapshot.SnapshotError` (`snapshot.read_current`). The modules are imported here, at the call, so the server loads them only when it first answers /status."""
    from engine.review import snapshot, sweep_record

    root = Path(repo_root)
    home = Path(snapshot_home) if snapshot_home is not None else root / SNAPSHOT_HOME
    directory = snapshot.current(home)
    if build_out is not None:
        tables = snapshot.tables_stamp(Path(build_out))
    else:
        from engine.pipeline import run_build

        tables = run_build.tables_inputs()
    record = directory / snapshot.RECORD_NAME if directory is not None else None
    built = Path(build_out) if build_out is not None else root / "engine" / "out" / "build"
    return fingerprint.table_diff_values(
        root,
        record,
        tables,
        accept_sweep=sweep_record.component_for(
            root / sweep_record.RECORD_RELATIVE,
            record,
            tables,
            built / snapshot.FONT_NAME,
            sweep_record.SWEEP_CONTEXT,
        ),
    )


def status_request(
    repo_root,
    review_dir,
    build_out,
    autosave_path,
    cycle_summary_path,
    *,
    human_ids: Collection[str] | None = None,
    recompute_table_diff: Callable | None = None,
    pointer_path=None,
    snapshot_home=None,
    manifest: dict | None = None,
) -> dict:
    """The `STATUS_REQUEST_FORMAT` request for `compute_status`'s arguments, as the module docstring says. `manifest` is the corpus's manifest when the caller has read it already (`_load_json_dict`), read here otherwise; `recompute_table_diff` stands in for `table_diff_inputs` over the snapshot home."""
    repo_root, review_dir = Path(repo_root), Path(review_dir)
    home = Path(snapshot_home) if snapshot_home is not None else repo_root / SNAPSHOT_HOME
    if manifest is None:
        manifest = _load_json_dict(review_dir / "manifest.json")
    components = None
    if manifest is not None and isinstance(manifest.get("inputs_fingerprint"), dict):
        recompute = recompute_table_diff or (lambda root: table_diff_inputs(root, home))
        try:
            components = recompute(repo_root)
        # Any raise is a recompute that failed, which the freshness row reports.
        except Exception:  # noqa: BLE001
            components = None
    baseline = manifest.get("baseline") if manifest is not None else None
    git = {"commit": None, "digest": None}
    if isinstance(baseline, dict) and baseline.get("present") and isinstance(baseline.get("digest"), str):
        from engine.review import snapshot

        git = snapshot.git_facts(repo_root)
    return {
        "format": STATUS_REQUEST_FORMAT,
        "repo_root": str(repo_root),
        "review_dir": str(review_dir),
        "build_out": str(build_out),
        "autosave": str(autosave_path),
        "cycle_summary": str(cycle_summary_path),
        "pointer": str(pointer_path if pointer_path is not None else repo_root / POINTER),
        "snapshot_home": str(home),
        "human_ids": sorted(human_ids) if human_ids is not None else None,
        "components": components,
        "git": git,
    }


def not_checked(review_dir, manifest: dict | None, reason: str, remedy: str) -> dict:
    """The status when the binary cannot answer: not ready, every row of `ROWS` failing as not checked for `reason`, with `remedy`, the blank count unknown, and the saves kept aside not counted. The corpus is named as the manifest Python read gives it, so an open review tab still moves onto a corpus that is not the one it loaded."""
    detail = f"Not checked: {reason}."
    checks: dict[str, dict] = {name: {"level": "fail", "detail": detail, "remedy": remedy} for name in ROWS}
    checks["blanks"]["count"] = None
    found = manifest or {}
    return {
        "ready": False,
        "corpus": {
            "dir": str(review_dir),
            "generated_at": found.get("generated_at"),
            "repo_head": found.get("repo_head"),
            "mode": found.get("mode"),
        },
        "checks": checks,
        "orphans": {"count": None, "newest_at": None, "file": None, "recent": []},
        "conflicts": {"count": None, "newest_at": None, "file": None, "recent": []},
    }


def _readable(status: object) -> bool:
    """Whether `status` is the dict this module and its callers read: exactly `STATUS_KEYS`; a `corpus` of exactly `CORPUS_KEYS`; `checks` among `ROWS`, each a mapping with a level of `LEVELS`, a string detail and a string or null remedy when it has one; `orphans` and `conflicts` mappings; and `ready` the boolean that every row of `BLOCKING` is there and does not fail, so an answer that calls a corpus ready while a blocking row fails or is missing does not read."""
    if not isinstance(status, dict) or status.keys() != STATUS_KEYS:
        return False
    corpus, checks = status["corpus"], status["checks"]
    if not isinstance(corpus, dict) or corpus.keys() != CORPUS_KEYS or not isinstance(checks, dict):
        return False
    for name, row in checks.items():
        if (
            name not in ROWS
            or not isinstance(row, dict)
            or row.get("level") not in LEVELS
            or not isinstance(row.get("detail"), str)
            or not isinstance(row.get("remedy"), str | None)
        ):
            return False
    if not isinstance(status["orphans"], dict) or not isinstance(status["conflicts"], dict):
        return False
    ready = all(name in checks and checks[name]["level"] != "fail" for name in BLOCKING)
    return status["ready"] is ready


def _read_answer(stdout: bytes) -> dict:
    """The status the binary answered. Raises `snapshot_exec.SnapshotAnswerError` for any answer `_readable` refuses."""
    found = snapshot_exec.answer(
        stdout, "review-status", frozenset({"format", "status"}), STATUS_ANSWER_FORMAT
    )
    if not _readable(found["status"]):
        raise snapshot_exec.SnapshotAnswerError(f"review-status answered {str(found['status'])[:300]}")
    return found["status"]


def _in_review_server() -> bool:
    """Whether this process is the review server: `serve.main` imports livereload when the server starts, and no command that asks readiness imports it."""
    return "livereload" in sys.modules


def _code_moved_remedy() -> str:
    """What mends a process whose Python that writes the request and reads the answer has changed on disk since it loaded it (`snapshot_exec.code_moved`): restarting the review server when it is the one asking, and running the command again otherwise."""
    return RESTART_REMEDY if _in_review_server() else RERUN_REMEDY


def _ids_of(manifest: dict | None, human_ids: Collection[str]) -> bool:
    """Whether `human_ids` are the human unit ids `manifest` lists, so the caller read them from the corpus this check reads."""
    listed = manifest.get("human_unit_ids") if manifest is not None else None
    return (
        isinstance(listed, list)
        and all(isinstance(unit, str) for unit in listed)
        and set(listed) == set(human_ids)
    )


def _moved_during_the_check(status: dict) -> dict:
    """`status` with the rows that rest on what Python read of the manifest before the binary read it (the components it computed or left out, the human unit ids it sent and what git says of the baseline it read: `freshness`, `blanks` and `diff`) failing as not checked, for an answer whose corpus may not be the one Python read, as when a pass lands a corpus between the two reads or refreshes the app's files in place; `ready` is read again from the rows."""
    detail = "Not checked: the corpus changed while this check read it; the next check reads the new one."
    remedy = None if _in_review_server() else RERUN_REMEDY
    checks = {
        name: ({"level": "fail", "detail": detail, "remedy": remedy} if name in MOVED_ROWS else row)
        for name, row in status["checks"].items()
    }
    if "blanks" in checks:
        checks["blanks"]["count"] = None
    ready = all(name in checks and checks[name]["level"] != "fail" for name in BLOCKING)
    return {**status, "ready": ready, "checks": checks}


def compute_status(
    repo_root,
    review_dir,
    build_out,
    autosave_path,
    cycle_summary_path,
    *,
    human_ids=None,
    autosave=None,
    recompute_table_diff=None,
    pointer_path=None,
    snapshot_home=None,
) -> dict:
    """Return the readiness dict the binary computes over the corpus under `review_dir`, the build under `build_out`, the verdict store at `autosave_path` and the cycle summary at `cycle_summary_path`, or the status `not_checked` gives when the binary cannot answer (the module docstring); it never raises for a binary that cannot answer. `human_ids` are the served corpus's human unit ids when the caller holds them, as the review server does, read from the manifest otherwise; `recompute_table_diff` gives the corpus's components now, `table_diff_inputs` by default; `pointer_path` is the tracked pointer, by default `engine/review-snapshot.json` under `repo_root`; and `snapshot_home` holds the snapshots, by default `var/keep/review-snapshot` under it.

    The manifest is read twice, here, to decide what the request carries, and by the binary, and a pass can land a corpus between the reads, or between the caller's read of its human unit ids and this one. So caller's ids that are not the ones the manifest read here lists are not sent, and the binary reads the ids of the manifest it reads; and when the corpus the binary read may not be the one read here (their `generated_at` differs, or the manifest's file has been replaced or rewritten since this read, `verdict_store.file_signature`), the rows that rest on this read fail as not checked, saying the corpus changed during the check (`_moved_during_the_check`), and the status is not ready until the next check.

    `autosave` is the store the review server holds in memory, which it passes; the binary reads the store from `autosave_path` instead, and the two hold the same store whenever the server takes its /status inputs: the server takes them on its event-loop thread, the one that applies every save, right after it reloads a file that moved (`VerdictStore.refresh_if_changed`), and a save writes the file before it replies, or on a failed write reloads the file (`VerdictStore._write_or_put_back`). A save or a land that lands between those inputs and the binary's read replaces the file whole by a rename, so the binary reads the old store or the new one, as /status asked a moment later would, and a store the server refuses or takes for none is read from the file in either case.
    """
    review_dir = Path(review_dir)
    read_as = file_signature(review_dir / "manifest.json")
    manifest = _load_json_dict(review_dir / "manifest.json")
    if human_ids is not None and not _ids_of(manifest, human_ids):
        human_ids = None
    try:
        # Asked first, so a binary that cannot answer costs no recompute of the components.
        with sweep_binary.spawn_held(sweep_binary.BUSY_WAIT_SECONDS):
            sweep_binary.require_current()
        request = json.dumps(
            status_request(
                repo_root,
                review_dir,
                build_out,
                autosave_path,
                cycle_summary_path,
                human_ids=human_ids,
                recompute_table_diff=recompute_table_diff,
                pointer_path=pointer_path,
                snapshot_home=snapshot_home,
                manifest=manifest,
            )
        ).encode()
        ran = snapshot_exec.run(["review-status", "-"], request, lifeline=False, build=False)
        status = _read_answer(ran.stdout)
    except sweep_binary.SweepStaleError:
        binary = sweep_binary.BINARY
        reason = (
            f"the sweep binary at {binary} is not the one its sources build"
            if binary.is_file()
            else f"there is no sweep binary at {binary}"
        )
        return not_checked(review_dir, manifest, reason, BUILD_REMEDY)
    except sweep_binary.SweepBusyError:
        return not_checked(
            review_dir, manifest, f"a build of the sweep binary holds {sweep_binary.LOCK_PATH}", BUSY_REMEDY
        )
    except snapshot_exec.Refused as refusal:
        # The binary is current, so it and this process's Python disagree on the request: a process that loaded older Python is mended by starting it again, and a binary its stamp calls current only by a rebuild.
        moved = snapshot_exec.code_moved()
        reason = f"the sweep binary refused the readiness request: {refusal}" + (
            "; the Python that writes it has changed since this process loaded it" if moved else ""
        )
        return not_checked(review_dir, manifest, reason, _code_moved_remedy() if moved else BUILD_REMEDY)
    except snapshot_exec.SnapshotAnswerError as error:
        moved = snapshot_exec.code_moved()
        reason = f"the sweep binary's readiness answer does not read: {error}" + (
            "; the Python that reads it has changed since this process loaded it" if moved else ""
        )
        return not_checked(review_dir, manifest, reason, _code_moved_remedy() if moved else BUILD_REMEDY)
    except (sweep_binary.SweepRunError, OSError) as error:
        return not_checked(review_dir, manifest, f"the sweep binary did not run: {error}", BUILD_REMEDY)
    if status["corpus"]["generated_at"] != (manifest or {}).get("generated_at") or read_as != file_signature(
        review_dir / "manifest.json"
    ):
        return _moved_during_the_check(status)
    return status
