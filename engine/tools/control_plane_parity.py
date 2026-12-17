"""Hold the sweep crate's readiness check (`ams-sweep review-status`, `engine/sweep-rs/src/review_status.rs`) to `engine/review/status.py`'s `compute_status`, which the review server's `/status` and `make verdict-ready` run: over scenarios on scratch checkouts, it compares the two dicts as `/status` writes them (`json.dumps`) and the checklist and exit status `make verdict-ready` gives (`verdict_ready.checklist`). Nothing live runs this module; `engine/test_control_plane_exec.py` runs it over the engine suite's shapes, and its command line runs the scenarios over a copy of a checkout's real corpus, store and snapshot (`status-real`).

`status_scenarios` makes a scratch checkout from a real one's corpus manifest, store, orphan documents and cycle summary, and varies each input a row reads: the manifest, the store, the summary's gates, the pointer, `current`, the pass lock and the recomputed components. Both sides get the same components (`recompute_table_diff`), so the comparison holds the crate's rows, not the fingerprint. The crate fails the store row for a store it does not read where Python warns, and words a pointer that is not JSON in `serde_json`'s terms (the module doc of `review_status.rs`); those scenarios name the rows that may differ (`StatusScenario.differs`).

Usage:
    uv run python -m engine.tools.control_plane_parity status-real --checkout DIR [--work DIR] [--log FILE]
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import shutil
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from engine.review import status, verdict_store
from engine.review.store_lock import hold_flock
from engine.tools import control_plane_exec, verdict_ready

ROOT = Path(__file__).resolve().parents[2]


# --- readiness --------------------------------------------------------------------------


@dataclass
class StatusScenario:
    """One readiness check's inputs under a scratch checkout `root`: `compute_status`'s arguments, the components both sides are given, whether a pass holds the pass lock, and the rows the crate may answer otherwise (the module docstring)."""

    label: str
    root: Path
    review_dir: Path
    build_out: Path
    pointer: Path
    home: Path
    components: dict | None
    pass_held: bool = False
    human_ids: frozenset[str] | None = None
    differs: tuple[str, ...] = ()


def status_both(scenario: StatusScenario) -> tuple[dict | None, dict]:
    """`status.compute_status` and the crate's over one scenario, the pass lock held around both when it says so; the first is None when Python raises."""

    def recompute(_root):
        if scenario.components is None:
            raise RuntimeError("the recompute failed")
        return dict(scenario.components)

    arguments: dict[str, Any] = dict(
        repo_root=scenario.root,
        review_dir=scenario.review_dir,
        build_out=scenario.build_out,
        autosave_path=scenario.root / verdict_store.AUTOSAVE_NAME,
        cycle_summary_path=scenario.root / "engine" / "out" / "cycle_summary.json",
        human_ids=scenario.human_ids,
        recompute_table_diff=recompute,
        pointer_path=scenario.pointer,
        snapshot_home=scenario.home,
    )
    held = (
        hold_flock(scenario.root / "var" / "cycle" / "pass.lock", blocking=False)
        if scenario.pass_held
        else contextlib.nullcontext()
    )
    with held as fd:
        if fd is not None:
            os.ftruncate(fd, 0)
            os.pwrite(fd, b"4242\n", 0)
        try:
            python: dict | None = status.compute_status(**arguments)
        except (
            Exception
        ):  # noqa: BLE001 - Python raises on some summaries no writer writes, where the crate fails the row
            python = None
        crate = control_plane_exec.compute_status(**arguments)
    return python, crate


def status_differences(scenario: StatusScenario, python: dict | None, crate: dict) -> list[str]:
    """Where the two dicts part, as `/status` writes them and as `make verdict-ready` prints them, leaving out the rows the scenario names. Where Python raised, the crate must fail each row the scenario names and so read as not ready."""
    if python is None:
        failed = all(crate["checks"].get(name, {}).get("level") == "fail" for name in scenario.differs)
        return (
            []
            if scenario.differs and failed and not crate["ready"]
            else ["Python raised where the crate does not fail the named rows"]
        )
    differences = []
    python_checks = {name: row for name, row in python["checks"].items() if name not in scenario.differs}
    crate_checks = {name: row for name, row in crate["checks"].items() if name not in scenario.differs}
    if list(python["checks"]) != list(crate["checks"]):
        differences.append(f"rows {list(python['checks'])} against {list(crate['checks'])}")
    for name in python_checks.keys() | crate_checks.keys():
        if json.dumps(python_checks.get(name)) != json.dumps(crate_checks.get(name)):
            differences.append(
                f"{name}: {json.dumps(python_checks.get(name))} against {json.dumps(crate_checks.get(name))}"
            )
    if not scenario.differs:
        if json.dumps(python) != json.dumps(crate):
            differences.append("the /status JSON differs")
        if json.dumps(python, indent=2) != json.dumps(crate, indent=2):
            differences.append("the --json dump differs")
        if verdict_ready.checklist(python, python["ready"]) != verdict_ready.checklist(crate, crate["ready"]):
            differences.append("the checklist differs")
    for key in ("corpus", "orphans", "conflicts"):
        if json.dumps(python[key]) != json.dumps(crate[key]):
            differences.append(f"{key}: {json.dumps(python[key])} against {json.dumps(crate[key])}")
    if not scenario.differs and python["ready"] != crate["ready"]:
        differences.append("ready differs")
    return differences


def _write(path: Path, data: bytes | str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data.encode() if isinstance(data, str) else data)


def _store(stamp: str, records: list[dict], cleared: dict | None = None) -> bytes:
    return verdict_store.store_bytes(
        {
            "format": verdict_store.EXPORT_FORMAT,
            "manifest_generated_at": stamp,
            "exported_at": stamp,
            "verdicts": records,
            **(
                {"cleared": [{"unit": unit, "at": at} for unit, at in sorted(cleared.items())]}
                if cleared
                else {}
            ),
        }
    )


def status_scenarios(checkout: Path, work: Path) -> list[StatusScenario]:
    """The readiness scenarios over `checkout`'s corpus manifest, store, archived store, orphan documents, cycle summary, build, pointer and snapshot home, which are only read: each scenario's checkout is a scratch directory under `work`, written afresh, as the module docstring says."""
    import gzip

    checkout = Path(checkout)
    manifest = json.loads(
        (checkout / "engine" / "out" / "review" / "manifest.json").read_text(encoding="utf-8")
    )
    summary = json.loads((checkout / "engine" / "out" / "cycle_summary.json").read_text(encoding="utf-8"))
    archived = checkout / "var" / "keep" / "review-accept" / "store.json.gz"
    old_records = json.loads(gzip.decompress(archived.read_bytes()))["verdicts"] if archived.is_file() else []
    home = checkout / "var" / "keep" / "review-snapshot"
    pointer = checkout / "engine" / "review-snapshot.json"
    build_out = checkout / "engine" / "out" / "build"
    stamp = manifest["generated_at"]
    fingerprint = dict(manifest["inputs_fingerprint"])
    units = [record["unit"] for record in old_records] or [f"u-{index:011d}" for index in range(300)]
    human = sorted(units[: len(units) * 2 // 3]) + [f"u-new{index:08d}" for index in range(40)]
    verdicts = ["approve", "approve", "approve", "reject", "neither", "skip", "identical"]
    records = [
        {
            "unit": unit,
            "verdict": verdicts[index % len(verdicts)],
            "note": ["", "too close", 'naïve · "q"\n'][index % 3],
            "at": f"2026-12-1{index % 10}T00:00:{index % 60:02d}Z",
        }
        for index, unit in enumerate(units)
    ]
    rich = {
        **manifest,
        "human_unit_ids": human,
        "totals": {**manifest.get("totals", {}), "units": len(human) + 1234},
        "classes": [
            {"id": "settlement", "unit_count": 900, "shards": ["units/settlement.json"]},
            {"id": "provenance", "unit_count": 334, "no_verdict": True, "shards": ["units/provenance.json"]},
        ],
    }
    summary_for = lambda found: {
        **summary,
        "corpus": {
            **summary.get("corpus", {}),
            "generated_at": found["generated_at"],
            "inputs_fingerprint": found["inputs_fingerprint"],
        },
    }  # noqa: E731
    scenarios: list[StatusScenario] = []

    def scenario(
        label: str,
        *,
        manifest_doc=None,
        store_bytes=None,
        summary_doc=None,
        components: dict | str | None = "same",
        pointer_bytes=None,
        current=None,
        orphans=True,
        shards=True,
        **options,
    ) -> None:
        root = work / label
        shutil.rmtree(root, ignore_errors=True)
        review_dir = root / "engine" / "out" / "review"
        found = rich if manifest_doc is None else manifest_doc
        if found is not False:
            _write(
                review_dir / "manifest.json",
                json.dumps(found, indent=1) if isinstance(found, dict) else found,
            )
            if shards and isinstance(found, dict):
                for meta in found.get("classes") or ():
                    for part in (meta.get("shards") or ()) if isinstance(meta, dict) else ():
                        _write(review_dir / part, b"[]")
        else:
            review_dir.mkdir(parents=True)
        aligned = _store(stamp, records, {"u-cleared000": "2026-12-01T00:00:00Z"})
        if store_bytes is not False:
            _write(root / verdict_store.AUTOSAVE_NAME, aligned if store_bytes is None else store_bytes)
        found_summary = summary_for(rich) if summary_doc is None else summary_doc
        if found_summary is not False:
            _write(
                root / "engine" / "out" / "cycle_summary.json",
                json.dumps(found_summary, indent=2) if isinstance(found_summary, dict) else found_summary,
            )
        if orphans and (checkout / "var" / "verdict-orphans").is_dir():
            shutil.copytree(checkout / "var" / "verdict-orphans", root / "var" / "verdict-orphans")
        scenario_pointer = pointer
        if pointer_bytes is not None:
            scenario_pointer = root / "engine" / "review-snapshot.json"
            if pointer_bytes is not False:
                _write(scenario_pointer, pointer_bytes)
        scenario_home = home
        if current is not None:
            scenario_home = root / "home"
            scenario_home.mkdir(parents=True)
            if current is not False:
                name = current.strip()
                if (home / name).is_dir():
                    (scenario_home / name).symlink_to(home / name, target_is_directory=True)
                _write(scenario_home / "current", current)
        values = fingerprint if isinstance(components, str) else components
        scenarios.append(
            StatusScenario(
                label, root, review_dir, build_out, scenario_pointer, scenario_home, values, **options
            )
        )

    snapshot_names = sorted(path.name for path in home.iterdir() if path.is_dir()) if home.is_dir() else []
    accepted = (
        json.loads(pointer.read_text(encoding="utf-8"))["digest"][:12]
        if pointer.is_file()
        else "000000000000"
    )
    other = next((name for name in snapshot_names if name != accepted), accepted)
    scenario(
        "live-manifest",
        manifest_doc=manifest,
        summary_doc=summary_for(manifest),
        store_bytes=(checkout / verdict_store.AUTOSAVE_NAME).read_bytes(),
    )
    scenario("rich")
    scenario("rich-pass-held", pass_held=True)
    scenario("rich-human-ids-given", human_ids=frozenset(human[:50]))
    scenario("no-store", store_bytes=False)
    scenario("store-other-stamp", store_bytes=_store("2026-01-01T00:00:00Z", records))
    scenario("store-empty", store_bytes=_store(stamp, []))
    scenario(
        "store-all-approved",
        store_bytes=_store(
            stamp, [{"unit": unit, "verdict": "approve", "note": "", "at": "t"} for unit in human]
        ),
    )
    scenario(
        "store-malformed",
        store_bytes=_store(
            stamp, [*records[:3], {"unit": "u-x", "verdict": "approve", "note": True, "at": "t"}]
        ),
    )
    scenario("store-unread", store_bytes=b"{not json", differs=("verdict_store",))
    scenario("no-manifest", manifest_doc=False)
    scenario("manifest-not-json", manifest_doc="{not json")
    scenario(
        "manifest-no-fingerprint",
        manifest_doc={key: value for key, value in rich.items() if key != "inputs_fingerprint"},
    )
    scenario(
        "manifest-bad-human-ids", manifest_doc={**rich, "human_unit_ids": ["x-1", "u-2"]}, differs=("corpus",)
    )
    scenario(
        "manifest-duplicate-human-ids",
        manifest_doc={**rich, "human_unit_ids": ["u-1", "u-1"]},
        differs=("corpus",),
    )
    scenario("manifest-no-totals", manifest_doc={**rich, "totals": {}}, differs=("corpus",))
    scenario("missing-shards", shards=False)
    scenario("classes-wrong-shape", manifest_doc={**rich, "classes": [5]})
    scenario(
        "other-after-font",
        manifest_doc={**rich, "fonts": {**rich.get("fonts", {}), "after": {"sha256": "0" * 64}}},
    )
    scenario("no-baseline", manifest_doc={**rich, "baseline": {"present": False}})
    scenario(
        "baseline-other-digest",
        manifest_doc={
            **rich,
            "baseline": {
                **rich.get("baseline", {}),
                "digest": "f" * 64,
                "commit": None,
                "taken_at": "2026-11-25T00:00:00Z",
            },
        },
    )
    scenario("recompute-failed", components=None)
    scenario("tables-stale", components={**fingerprint, "tables": "other"})
    scenario("static-stale", components={**fingerprint, "static": "other"})
    scenario(
        "snapshot-unknown",
        components={**fingerprint, "snapshot": None},
        manifest_doc={**rich, "inputs_fingerprint": {**fingerprint, "snapshot": None}},
    )
    scenario(
        "font-inputs-unknown",
        manifest_doc={**rich, "inputs_fingerprint": {**fingerprint, "font_inputs": None}},
    )
    from engine.review import sweep_record

    scenario(
        "accept-sweep-stale-no-finds",
        components={**fingerprint, "accept_sweep": sweep_record.NO_FINDS},
        manifest_doc={**rich, "inputs_fingerprint": {**fingerprint, "accept_sweep": "f" * 64}},
    )
    scenario("accept-sweep-stale-finds", components={**fingerprint, "accept_sweep": "e" * 64})
    scenario("no-summary", summary_doc=False)
    scenario(
        "summary-other-corpus",
        summary_doc={**summary, "corpus": {"generated_at": "x", "inputs_fingerprint": {}}},
    )

    def gate(status: str, green: bool, skip: str | None = None) -> dict:
        return {"status": status, "green": green, "skip": skip}

    scenario(
        "summary-failed",
        summary_doc={
            **summary_for(rich),
            "exit": "failed",
            "gates": {"js": gate("FAILED", False), "conform": gate("skipped (forced)", False, "forced")},
        },
    )
    scenario(
        "summary-interrupted",
        summary_doc={
            **summary_for(rich),
            "exit": "interrupted",
            "gates": {"conform": gate("skipped (forced)", False, "forced")},
        },
    )
    scenario(
        "summary-unverified",
        summary_doc={
            **summary_for(rich),
            "gates": {"conform": gate("skipped (forced)", False, "forced"), "js": gate("not run", False)},
        },
    )
    scenario(
        "summary-failing",
        summary_doc={
            **summary_for(rich),
            "gates": {"conform": gate("FAILED", False), "js": gate("green", True)},
        },
    )
    scenario(
        "summary-gates-not-a-mapping", summary_doc={**summary_for(rich), "gates": ["js"]}, differs=("gates",)
    )
    scenario(
        "summary-gate-entry-short",
        summary_doc={**summary_for(rich), "gates": {"js": {"green": True}}},
        differs=("gates",),
    )
    scenario("pointer-missing", pointer_bytes=False)
    scenario("pointer-not-json", pointer_bytes=b"<<<<<<< HEAD\n", differs=("snapshot",))
    scenario(
        "pointer-other-format", pointer_bytes=b'{"format": "ams-review-snapshot-pointer/0", "digest": "x"}'
    )
    scenario(
        "pointer-no-digest", pointer_bytes=b'{"format": "ams-review-snapshot-pointer/1", "digest": "ABC"}'
    )
    scenario(
        "pointer-other-snapshot-format",
        pointer_bytes=json.dumps(
            {
                "format": "ams-review-snapshot-pointer/1",
                "snapshot_format": "ams-review-snapshot/5",
                "digest": "a" * 64,
            }
        ).encode(),
    )
    scenario("current-missing", current=False)
    scenario("current-dangling", current="fedcba987654\n")
    scenario("current-garbage", current="not a name\n")
    scenario("current-other-snapshot", current=f"{other}\n")
    scenario("current-accepted", current=f"{accepted}\n")
    scenario("no-orphans", orphans=False)
    return scenarios


def status_real(checkout: Path, work: Path, log: Callable[[str], None]) -> dict:
    """Run every readiness scenario over `checkout` (`status_scenarios`) and log each difference; returns the tally."""
    tally = {"scenarios": 0, "same": 0, "different": 0}
    for scenario in status_scenarios(checkout, work):
        python, crate = status_both(scenario)
        differences = status_differences(scenario, python, crate)
        tally["scenarios"] += 1
        if differences:
            tally["different"] += 1
            log(f"DIFFERENT {scenario.label}: {differences[:3]}")
        else:
            tally["same"] += 1
            shown = crate if python is None else python
            log(
                f"same {scenario.label}: ready={shown['ready']} "
                + ", ".join(f"{name}={row['level']}" for name, row in shown["checks"].items())
                + (" (Python raised)" if python is None else "")
            )
    return tally


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Hold the crate's readiness check to the Python.")
    commands = parser.add_subparsers(dest="command", required=True)
    reals = commands.add_parser("status-real", help="compare the readiness check over a checkout's real data")
    reals.add_argument("--checkout", type=Path, required=True)
    reals.add_argument("--work", type=Path, default=ROOT / "tmp" / "control-plane-status")
    reals.add_argument("--log", type=Path)
    args = parser.parse_args(argv)
    log_file = args.log.open("a", encoding="utf-8") if args.log else None

    def log(line: str) -> None:
        print(line, flush=True)
        if log_file is not None:
            log_file.write(line + "\n")
            log_file.flush()

    tally = status_real(args.checkout, args.work, log)
    log(json.dumps(tally))
    return 0 if tally["different"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
