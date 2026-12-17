"""Parity of the readiness check the sweep binary runs (`engine/tools/control_plane_exec.py`, `ams-sweep review-status`) with `engine/review/status.py`'s `compute_status`, which the review server and `make verdict-ready` run, through the harness `engine/tools/control_plane_parity.py`. The readiness scenarios run over a scratch checkout made from the review fixtures' manifest and the sweep crate's fixture snapshot (`_checkout`)."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from engine.review import verdict_store
from engine.tools import control_plane_parity, sweep_binary

REPO_ROOT = Path(__file__).resolve().parent.parent
SNAPSHOT = (
    REPO_ROOT / "engine" / "sweep-rs" / "tests" / "fixtures" / "snapshot" / "golden" / "python-snapshot"
)


@pytest.fixture(scope="module", autouse=True)
def binary():
    sweep_binary.ensure_built()


def record(unit, verdict="approve", note="", at="2026-09-01T00:00:00Z"):
    return {"unit": unit, "verdict": verdict, "note": note, "at": at}


def document(stamp, records) -> bytes:
    return json.dumps(
        {
            "format": "ams-review-verdicts/1",
            "manifest_generated_at": stamp,
            "exported_at": stamp,
            "verdicts": records,
        }
    ).encode()


def _checkout(root: Path) -> Path:
    """A scratch checkout for the readiness scenarios: the review fixtures' manifest, a cycle summary for it, a store and an orphan document, and a snapshot home whose current snapshot is the sweep crate's fixture snapshot, which the pointer names."""
    manifest = json.loads(
        (REPO_ROOT / "engine" / "review" / "fixtures" / "manifest.json").read_text(encoding="utf-8")
    )
    review = root / "engine" / "out" / "review"
    review.mkdir(parents=True)
    (review / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    summary = {
        "format": "ams-cycle-summary/1",
        "finished_at": "2026-11-26T00:10:00Z",
        "exit": "ok",
        "gates": {
            "js": {"status": "green", "green": True, "skip": None},
            "conform": {"status": "skipped (proved)", "green": False, "skip": "proved"},
        },
        "corpus": {
            "generated_at": manifest["generated_at"],
            "inputs_fingerprint": manifest["inputs_fingerprint"],
        },
    }
    (root / "engine" / "out" / "cycle_summary.json").write_text(json.dumps(summary), encoding="utf-8")
    (root / verdict_store.AUTOSAVE_NAME).write_bytes(document(manifest["generated_at"], [record("u-1")]))
    orphans = root / "var" / "verdict-orphans"
    orphans.mkdir(parents=True)
    (orphans / "A.json").write_text(
        json.dumps(
            {
                "format": "ams-review-verdicts/1",
                "manifest_generated_at": "A",
                "verdicts": [{**record("u-2"), "reason": "conflict", "recorded_at": "2026-11-26T12:25:16Z"}],
            }
        ),
        encoding="utf-8",
    )
    record_text = json.loads((SNAPSHOT / "snapshot.json").read_text(encoding="utf-8"))
    home = root / "var" / "keep" / "review-snapshot"
    home.mkdir(parents=True)
    (home / record_text["digest"][:12]).symlink_to(SNAPSHOT, target_is_directory=True)
    (home / "current").write_text(record_text["digest"][:12] + "\n", encoding="utf-8")
    pointer = {
        "format": "ams-review-snapshot-pointer/1",
        "snapshot_format": record_text["format"],
        "digest": record_text["digest"],
        "taken_at": record_text["taken_at"],
        "python": record_text["python"],
    }
    (root / "engine" / "review-snapshot.json").write_text(
        json.dumps(pointer, indent=2) + "\n", encoding="utf-8"
    )
    build = root / "engine" / "out" / "build"
    build.mkdir(parents=True)
    shutil.copyfile(SNAPSHOT / "Senior-Regular.otf", build / "Senior-Regular.otf")
    return root


def test_the_readiness_rows_agree(tmp_path):
    """Every readiness scenario gives the same `/status` dict and checklist, but for the rows a scenario names as the crate's own."""
    checkout = _checkout(tmp_path / "checkout")
    failures = []
    for found in control_plane_parity.status_scenarios(checkout, tmp_path / "work"):
        python, crate = control_plane_parity.status_both(found)
        differences = control_plane_parity.status_differences(found, python, crate)
        if differences:
            failures.append((found.label, differences[:2]))
    assert failures == []
