"""Run the readiness check in the sweep binary (`ams-sweep review-status`, `engine/sweep-rs/src/review_status.rs`) beside `engine/review/status.py`'s `compute_status`, which the review server's `/status` and `make verdict-ready` run. No live path calls this module; the parity harness (`engine/tools/control_plane_parity.py`) runs it beside the Python.

`compute_status` takes `status.compute_status`'s arguments and returns the same dict. It computes here what the crate takes from its caller (`status_request`): the table-diff components the sources give now, through the same `recompute_table_diff` (`status.table_diff_inputs` by default), only when the manifest records a fingerprint to compare them with, as `compute_status` calls it, and `None` when it raises; and what git says of the tracked pointer (`accept.git_facts`), only when the manifest's baseline names a digest. It takes no `autosave`: the crate reads the store from its file, which the review server writes before every reply, and a server whose file it refuses reads it as no store. With `build` unset it builds nothing and the binary must be current (`snapshot_exec.run`), as the server's `/status` must.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from pathlib import Path

from engine.review import snapshot_exec, status
from engine.review.accept import git_facts

STATUS_REQUEST_FORMAT = "ams-review-status-request/1"
STATUS_ANSWER_FORMAT = "ams-review-status/1"


def status_request(
    repo_root: Path,
    review_dir: Path,
    build_out: Path,
    autosave_path: Path,
    cycle_summary_path: Path,
    *,
    human_ids: Sequence[str] | None = None,
    recompute_table_diff: Callable | None = None,
    pointer_path: Path | None = None,
    snapshot_home: Path | None = None,
) -> dict:
    """The `ams-review-status-request/1` request for `status.compute_status`'s arguments, as the module docstring says."""
    repo_root, review_dir = Path(repo_root), Path(review_dir)
    home = Path(snapshot_home) if snapshot_home is not None else repo_root / status.SNAPSHOT_HOME
    manifest = status._load_json_dict(review_dir / "manifest.json")
    components = None
    if manifest is not None and isinstance(manifest.get("inputs_fingerprint"), dict):
        recompute = recompute_table_diff or (lambda root: status.table_diff_inputs(root, home))
        try:
            components = recompute(repo_root)
        except (
            Exception
        ):  # noqa: BLE001 - as `status._freshness_check` takes any raise as a recompute that failed
            components = None
    baseline = manifest.get("baseline") if manifest is not None else None
    git = {"commit": None, "digest": None}
    if isinstance(baseline, dict) and baseline.get("present") and isinstance(baseline.get("digest"), str):
        git = git_facts(repo_root)
    return {
        "format": STATUS_REQUEST_FORMAT,
        "repo_root": str(repo_root),
        "review_dir": str(review_dir),
        "build_out": str(build_out),
        "autosave": str(autosave_path),
        "cycle_summary": str(cycle_summary_path),
        "pointer": str(pointer_path if pointer_path is not None else repo_root / status.POINTER),
        "snapshot_home": str(home),
        "human_ids": sorted(human_ids) if human_ids is not None else None,
        "components": components,
        "git": git,
    }


def compute_status(
    repo_root: Path,
    review_dir: Path,
    build_out: Path,
    autosave_path: Path,
    cycle_summary_path: Path,
    *,
    human_ids: Sequence[str] | None = None,
    recompute_table_diff: Callable | None = None,
    pointer_path: Path | None = None,
    snapshot_home: Path | None = None,
    build: bool = True,
) -> dict:
    """`status.compute_status` in the binary (`ams-sweep review-status`), as the module docstring says. Raises `snapshot_exec.SnapshotAnswerError` for an answer that is not the one the crate specifies, and `sweep_binary.SweepBuildError` or `SweepRunError` for a binary that does not build or fails."""
    request = status_request(
        repo_root,
        review_dir,
        build_out,
        autosave_path,
        cycle_summary_path,
        human_ids=human_ids,
        recompute_table_diff=recompute_table_diff,
        pointer_path=pointer_path,
        snapshot_home=snapshot_home,
    )
    try:
        ran = snapshot_exec.run(
            ["review-status", "-"], json.dumps(request).encode(), lifeline=False, build=build
        )
    except snapshot_exec.Refused as refusal:
        raise snapshot_exec.SnapshotAnswerError(f"review-status refused its request: {refusal}") from None
    found = snapshot_exec.answer(
        ran.stdout, "review-status", frozenset({"format", "status"}), STATUS_ANSWER_FORMAT
    )
    if not isinstance(found["status"], dict):
        raise snapshot_exec.SnapshotAnswerError(f"review-status answered {str(found)[:300]}")
    return found["status"]
