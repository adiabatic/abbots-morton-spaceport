"""Hold the sweep crate's review control plane to the Python it stands beside, over scenarios on scratch directories: the land (`ams-sweep land`, `engine/sweep-rs/src/land.rs`) to `engine/review/landing.py`, running both over two copies of one tree and comparing every file the two leave, byte for byte, with what each printed and its exit status; and the readiness check (`ams-sweep review-status`, `engine/sweep-rs/src/review_status.rs`) to `engine/review/status.py`'s `compute_status`, comparing the two dicts as `/status` writes them (`json.dumps`) and the checklist and exit status `make verdict-ready` gives (`verdict_ready.checklist`); and the accept (`ams-sweep accept-apply`, `engine/sweep-rs/src/accept_apply.rs`) to `engine/review/accept.py`'s `run`, running `accept.run` and its form with the section in the binary (`control_plane_exec.accept_run`) over two copies of one checkout and comparing what each printed, its exit status and every file it left. Nothing live runs this module; `engine/test_control_plane_exec.py` runs it over the engine suite's shapes, and its command line runs a randomized land campaign and the readiness scenarios over a copy of a checkout's real corpus, store and snapshot (`status-real`).

**What is compared.** A scenario's tree is a checkout's files the land reads and writes: the store, the served corpus and the one a pass built beside it, the orphan documents and the run directory. The Python runs in this process (`landing.main`, with `verdict_store.now_stamp` fixed to `NOW`), the binary in a child of its own with `--now` at the same time, under a watchdog that kills it at `WATCH_RSS_LIMIT` resident or `WATCH_SECONDS` and records the kill. Each copy's root is written `<root>` in every file and line before they are compared, and the report's `locked_s` and the `[t] land-locked` line, which time the lock, are left out.

**What may differ.** The crate refuses some stores, orphan documents and manifests Python lands over (the module doc of `land.rs` lists them). A scenario built from such input (`Scenario.foreign`) passes when the two agree, or when the binary aborted with one of the crate's own reasons (`CRATE_REASONS`) and left every file as it was but its report.

**Readiness.** `status_scenarios` makes a scratch checkout from a real one's corpus manifest, store, orphan documents and cycle summary, and varies each input a row reads: the manifest, the store, the summary's gates, the pointer, `current`, the pass lock and the recomputed components. Both sides get the same components (`recompute_table_diff`), so the comparison holds the crate's rows, not the fingerprint. The crate fails the store row for a store it does not read where Python warns, and words a pointer that is not JSON in `serde_json`'s terms (the module doc of `review_status.rs`); those scenarios name the rows that may differ (`StatusScenario.differs`).

**The accept.** `accept_scenarios` runs the dry run, `--apply` and `--retake` over a scratch checkout holding a copy of the sweep crate's fixture build (`engine/sweep-rs/tests/fixtures/snapshot/after/`), a hand-written corpus manifest that shows it, and stores of each kind, with the readiness check, the sweep and the reload stubbed alike on both sides. The snapshot's `taken_at`, which is the clock's, is left out; the store the accept keeps is compared by its gzip header and its unpacked bytes, since the crate's deflate stream is not zlib's. The crate refuses a store it does not read, which a Python retake keeps and empties (`AcceptScenario.differs`).

Usage:
    uv run python -m engine.tools.control_plane_parity land-campaign --trials N [--seed S] [--work DIR] [--log FILE]
    uv run python -m engine.tools.control_plane_parity status-real --checkout DIR [--work DIR] [--log FILE]
"""

from __future__ import annotations

import argparse
import contextlib
import gzip
import io
import json
import os
import random
import re
import shutil
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from typing import Any
from dataclasses import dataclass, field
from pathlib import Path

from engine.pipeline import fingerprint
from engine.review import landing, status, verdict_store
from engine.tools import control_plane_exec, peak_rss, verdict_ready
from engine.review.store_lock import hold_flock

ROOT = Path(__file__).resolve().parents[2]
NOW = "2026-12-17T12:00:00Z"
WATCH_RSS_LIMIT = 1 << 30
WATCH_SECONDS = 60.0
WATCH_POLL_SECONDS = 0.02
# The beginnings of the reasons the crate's land aborts with where Python lands (`land.rs`'s module doc).
CRATE_REASONS = (
    "the store {autosave} does not read as an ams-review-verdicts/1 store",
    "the orphan document ",
    "the corpus stamp ",
    "{corpus}/manifest.json",
)


@dataclass
class Watched:
    """What one child of the binary did under the watchdog: its exit status, stdout and stderr, the most resident memory the watchdog saw, how long it ran, and why the watchdog killed it, None when it did not."""

    returncode: int
    stdout: bytes
    stderr: bytes
    peak_bytes: int
    seconds: float
    killed: str | None


def run_watched(argv: list[str], *, stdin: bytes | None = None, env: dict | None = None) -> Watched:
    """Run `argv`, the binary itself and no wrapper, polling its resident size every `WATCH_POLL_SECONDS` and killing it at `WATCH_RSS_LIMIT` or `WATCH_SECONDS`; its pipes are read on threads of their own, and it is reaped once, by `peak_rss.reap_peaks_bytes`, for its resident peak."""
    started = time.monotonic()
    process = subprocess.Popen(
        argv,
        stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
    )
    taken: dict[str, bytes] = {}
    readers = [
        threading.Thread(
            target=lambda name=name, pipe=pipe: taken.__setitem__(
                name, pipe.read() if pipe is not None else b""
            ),
            daemon=True,
        )
        for name, pipe in (("stdout", process.stdout), ("stderr", process.stderr))
    ]
    for reader in readers:
        reader.start()
    if stdin is not None:
        assert process.stdin is not None
        with contextlib.suppress(BrokenPipeError):
            process.stdin.write(stdin)
        process.stdin.close()
    peak = 0
    killed: str | None = None
    while os.waitid(os.P_PID, process.pid, os.WEXITED | os.WNOWAIT | os.WNOHANG) is None:
        resident = peak_rss.resident_bytes(process.pid) or 0
        peak = max(peak, resident)
        elapsed = time.monotonic() - started
        if killed is None and (resident > WATCH_RSS_LIMIT or elapsed > WATCH_SECONDS):
            killed = f"resident {resident} bytes" if resident > WATCH_RSS_LIMIT else f"{elapsed:.0f} s"
            process.kill()
        time.sleep(WATCH_POLL_SECONDS)
    peaks = peak_rss.reap_peaks_bytes(process)
    for reader in readers:
        reader.join()
    return Watched(
        process.returncode if process.returncode is not None else -1,
        taken.get("stdout", b""),
        taken.get("stderr", b""),
        max(peak, peaks.resident or 0),
        time.monotonic() - started,
        killed,
    )


# --- the land ---------------------------------------------------------------------------


@dataclass
class Scenario:
    """One land's inputs: the files of a tree, by path under its root, each its bytes; the land's arguments as paths under the root; and whether any input is one no writer writes."""

    files: dict[str, bytes]
    corpus: str
    swap: bool
    keep_discard: bool
    foreign: bool = False
    dirs: list[str] = field(default_factory=list)
    label: str = ""


def build(scenario: Scenario, root: Path) -> None:
    """Write the scenario's tree under `root`, which must not exist."""
    root.mkdir(parents=True)
    for name in scenario.dirs:
        (root / name).mkdir(parents=True, exist_ok=True)
    for name, data in scenario.files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)


def land_arguments(scenario: Scenario, root: Path) -> dict:
    live = root / "engine" / "out" / "review"
    return dict(
        autosave=root / "verdicts-autosave.json",
        run_dir=root / "run",
        corpus=root / scenario.corpus,
        staged=root / "engine" / "out" / "review.next" if scenario.swap else None,
        live=live if scenario.swap else None,
        keep_discard=scenario.keep_discard,
    )


def python_argv(arguments: dict) -> list[str]:
    argv = [
        "--autosave",
        str(arguments["autosave"]),
        "--run-dir",
        str(arguments["run_dir"]),
        "--corpus",
        str(arguments["corpus"]),
    ]
    if arguments["staged"] is not None:
        argv += ["--staged", str(arguments["staged"]), "--live", str(arguments["live"])]
        if arguments["keep_discard"]:
            argv.append("--keep-discard")
    return argv


def land_python(arguments: dict, now: str = NOW) -> tuple[int, str]:
    """Run `landing.main` in this process over `arguments` with the clock fixed at `now`, and return its exit status and what it printed; a raise is exit 1 and its message."""
    stamp = verdict_store.now_stamp
    verdict_store.now_stamp = lambda: now
    printed = io.StringIO()
    try:
        with contextlib.redirect_stdout(printed):
            code = landing.main(python_argv(arguments))
    except Exception as error:  # noqa: BLE001 - the harness records any raise as the land's failure
        return 1, printed.getvalue() + f"raised: {type(error).__name__}: {error}\n"
    finally:
        verdict_store.now_stamp = stamp
    return code, printed.getvalue()


def land_crate(arguments: dict, now: str = NOW) -> Watched:
    argv = control_plane_exec.land_argv(
        arguments["autosave"],
        arguments["run_dir"],
        arguments["corpus"],
        staged=arguments["staged"],
        live=arguments["live"],
        keep_discard=arguments["keep_discard"],
        now=now,
    )
    env = {key: value for key, value in os.environ.items() if key not in ("AMS_RUNES",)}
    return run_watched(argv, env=env)


def tree(root: Path) -> dict[str, bytes | None]:
    """Every file under `root` by its path relative to it, with its bytes, and every directory with None."""
    found: dict[str, bytes | None] = {}
    for path in sorted(root.rglob("*")):
        name = path.relative_to(root).as_posix()
        if path.is_symlink():
            found[name] = b"-> " + os.fsencode(os.readlink(path))
        elif path.is_dir():
            found[name] = None
        else:
            found[name] = path.read_bytes()
    return found


def normalized(found: dict[str, bytes | None], root: Path) -> dict[str, bytes | None]:
    """`found` with `root` written `<root>` and the report's lock time left out."""
    marker = os.fsencode(str(root))
    out: dict[str, bytes | None] = {}
    for name, data in found.items():
        if data is not None:
            data = data.replace(marker, b"<root>")
            if name.endswith(landing.REPORT_NAME):
                report = json.loads(data)
                report["locked_s"] = 0
                data = json.dumps(report, indent=1).encode()
        out[name] = data
    return out


def printed_lines(text: str, root: Path) -> list[str]:
    return [
        line.replace(str(root), "<root>")
        for line in text.splitlines()
        if not line.startswith("[t] land-locked ")
    ]


@dataclass
class Compared:
    """What a land scenario's comparison found: `same` when the two agree in everything compared, `strict` when the binary refused input Python lands over and left the tree as it was, and the differences otherwise."""

    same: bool
    strict: bool = False
    differences: list[str] = field(default_factory=list)
    crate: Watched | None = None


def _unmoved(found: dict[str, bytes | None]) -> dict[str, bytes | None]:
    """`found` without the run directory and the store's lock file, which a land writes or makes whether it lands or aborts."""
    return {
        name: data
        for name, data in found.items()
        if not name.startswith("run") and name != "verdicts-autosave.json.lock"
    }


def compare_land(scenario: Scenario, work: Path) -> Compared:
    """Build the scenario twice under `work`, land each, the Python and the binary, and compare them."""
    python_root, crate_root = work / "python", work / "crate"
    for root in (python_root, crate_root):
        shutil.rmtree(root, ignore_errors=True)
        build(scenario, root)
    before = normalized(tree(crate_root), crate_root)
    python_code, python_out = land_python(land_arguments(scenario, python_root))
    crate = land_crate(land_arguments(scenario, crate_root))
    if crate.killed is not None:
        return Compared(False, differences=[f"the watchdog killed the binary: {crate.killed}"], crate=crate)
    python_tree = normalized(tree(python_root), python_root)
    crate_tree = normalized(tree(crate_root), crate_root)
    crate_out = crate.stdout.decode()
    differences: list[str] = []
    if python_code != crate.returncode:
        differences.append(f"exit {python_code} against {crate.returncode}")
    if printed_lines(python_out, python_root) != printed_lines(crate_out, crate_root):
        differences.append(f"printed {python_out!r} against {crate_out!r} {crate.stderr!r}")
    for name in sorted(python_tree.keys() | crate_tree.keys()):
        if python_tree.get(name, b"<missing>") != crate_tree.get(name, b"<missing>"):
            differences.append(
                f"{name}: {python_tree.get(name, b'<missing>')!r} against {crate_tree.get(name, b'<missing>')!r}"
            )
    if not differences:
        return Compared(True, crate=crate)
    report = crate_tree.get(f"run/{landing.REPORT_NAME}")
    reason = json.loads(report).get("reason", "") if report else ""
    prefixes = [
        prefix.format(autosave="<root>/verdicts-autosave.json", corpus=f"<root>/{scenario.corpus}")
        for prefix in CRATE_REASONS
    ]
    unmoved = _unmoved(before) == _unmoved(crate_tree)
    if scenario.foreign and crate.returncode == 1 and reason.startswith(tuple(prefixes)) and unmoved:
        return Compared(False, strict=True, differences=differences, crate=crate)
    return Compared(False, differences=differences, crate=crate)


# --- generated scenarios ----------------------------------------------------------------

BASE58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
VERDICTS = ("approve", "approve", "approve", "reject", "neither", "skip", "identical")
NOTES = (
    "",
    "",
    "",
    "too close",
    'the "join" is off',
    "line one\nline two",
    "back\\slash and tab\t",
    "·Tea·Utter at the x-height",
    "naïve café — ok",
    "emoji 🙂 and \u2028 separator",
    "control \x01 char",
)


def unit_id(rng: random.Random) -> str:
    return "u-" + "".join(rng.choice(BASE58) for _ in range(11))


def stamp(rng: random.Random) -> str:
    return f"2026-12-{rng.randint(1, 28):02d}T{rng.randint(0, 23):02d}:{rng.randint(0, 59):02d}:{rng.randint(0, 59):02d}Z"


def at(rng: random.Random) -> str:
    roll = rng.random()
    if roll < 0.03:
        return ""
    base = stamp(rng)
    return base[:-1] + f".{rng.randint(0, 999):03d}Z" if roll < 0.7 else base


def store_document(rng: random.Random, old: str, pool: list[str]) -> tuple[dict, bool]:
    """A store the server or a land could have written, with records on units of `pool`, and now and then a duplicate unit, an extra key or a false-valued note, which `well_formed` takes; returns it and whether it holds anything a writer does not write."""
    records = []
    foreign = False
    for unit in rng.sample(pool, rng.randint(0, len(pool))):
        record: dict = {
            "unit": unit,
            "verdict": rng.choice(VERDICTS),
            "note": rng.choice(NOTES),
            "at": at(rng),
        }
        roll = rng.random()
        if roll < 0.03:
            record["configs"] = ["ss03"]
            foreign = True
        elif roll < 0.06:
            record["note"] = rng.choice([None, False, 0, [], {}])
            foreign = True
        elif roll < 0.08:
            del record["note"]
            foreign = True
        records.append(record)
        if rng.random() < 0.05:
            records.append({**record, "verdict": rng.choice(VERDICTS), "at": at(rng)})
            foreign = True
    cleared = {unit: at(rng) for unit in rng.sample(pool, rng.randint(0, min(4, len(pool))))}
    document = {
        "format": "ams-review-verdicts/1",
        "manifest_generated_at": old,
        "exported_at": stamp(rng),
        "verdicts": records,
    }
    if cleared:
        document["cleared"] = [{"unit": unit, "at": when} for unit, when in sorted(cleared.items())]
    return document, foreign


def store_text(rng: random.Random, document: dict) -> bytes:
    """The document in a writer's form, `verdict_store.store_bytes` over its records as they stand, or in another layout `json.dumps` writes."""
    roll = rng.random()
    if roll < 0.6:
        head = {key: document[key] for key in ("format", "manifest_generated_at", "exported_at")}
        lines = [json.dumps(record, ensure_ascii=False) for record in document["verdicts"]]
        text = json.dumps(head, ensure_ascii=False)[:-1] + ', "verdicts": [\n' + ",\n".join(lines) + "\n]"
        if document.get("cleared"):
            text += f', "cleared": {json.dumps(document["cleared"], ensure_ascii=False)}'
        return (text + "}\n").encode()
    if roll < 0.8:
        return json.dumps(document, indent=rng.choice([None, 1, 2])).encode()
    return json.dumps(document, ensure_ascii=False, separators=(",", ":")).encode()


def orphan_document(rng: random.Random, old: str, pool: list[str], store: dict) -> dict:
    """An orphan document for `old` as the land and the server write one, holding now and then a record the next carry sends there again."""
    records = []
    for unit in rng.sample(pool, rng.randint(1, min(5, len(pool)))):
        verdict = rng.choice([*VERDICTS[:-1], None])
        records.append(
            {
                "unit": unit,
                "verdict": verdict,
                "note": rng.choice(NOTES),
                "at": at(rng),
                "reason": rng.choice(verdict_store.ORPHAN_REASONS),
                "recorded_at": stamp(rng),
            }
        )
    for record in store["verdicts"]:
        if (
            rng.random() < 0.3
            and isinstance(record.get("note"), str)
            and record["verdict"] != "skip"
            and "configs" not in record
        ):
            records.append({**record, "reason": "orphan", "recorded_at": stamp(rng)})
    return {
        "format": "ams-review-verdicts/1",
        "manifest_generated_at": old,
        "exported_at": stamp(rng),
        "verdicts": records,
    }


FOREIGN_STORES = (
    b"",
    b"not json",
    b"[]",
    b'{"format": "ams-review-verdicts/2", "manifest_generated_at": "A", "verdicts": []}',
    b'{"format": "ams-review-verdicts/1", "manifest_generated_at": null, "verdicts": []}',
    b'{"format": "ams-review-verdicts/1", "manifest_generated_at": "A", "verdicts": {}}',
    b'{"format": "ams-review-verdicts/1", "manifest_generated_at": "A", "verdicts": [], "cleared": "x"}',
    b'{"format": "ams-review-verdicts/1", "manifest_generated_at": "A", "verdicts": [], "cleared": [{"unit": "u-1"}]}',
    b'{"format": "ams-review-verdicts/1", "manifest_generated_at": "A", "verdicts": [{"unit": "u-1", "verdict": "approve", "note": true, "at": "1"}]}',
    b'{"format": "ams-review-verdicts/1", "manifest_generated_at": "A", "verdicts": [{"verdict": "approve", "at": "1"}]}',
    b'{"format": "ams-review-verdicts/1", "manifest_generated_at": "A", "manifest_generated_at": "B", "verdicts": []}',
    b'\xef\xbb\xbf{"format": "ams-review-verdicts/1", "manifest_generated_at": "A", "verdicts": []}',
)


def generated(rng: random.Random) -> Scenario:
    """One random land scenario, as the module docstring says."""
    pool = [unit_id(rng) for _ in range(rng.randint(0, 12))]
    old = stamp(rng)
    new = old if rng.random() < 0.1 else stamp(rng)
    files: dict[str, bytes] = {}
    foreign = False
    label = "writer"
    document, odd = store_document(rng, old, pool)
    foreign |= odd
    roll = rng.random()
    if roll < 0.08:
        files["verdicts-autosave.json"] = rng.choice(FOREIGN_STORES)
        foreign, label = True, "foreign store"
    elif roll < 0.95:
        files["verdicts-autosave.json"] = store_text(rng, document)
    else:
        label = "no store"
    kept = rng.sample(pool, rng.randint(0, len(pool))) + [unit_id(rng) for _ in range(rng.randint(0, 3))]
    swap = rng.random() < 0.8
    manifest = {"format": "ams-review-manifest/2", "generated_at": new, "human_unit_ids": sorted(kept)}
    if rng.random() < 0.03:
        manifest = rng.choice(
            [
                {"generated_at": new},
                {"generated_at": None, "human_unit_ids": []},
                {"generated_at": new, "human_unit_ids": [1, "u-x"]},
            ]
        )
        foreign, label = True, "foreign manifest"
    corpus = "engine/out/review.next" if swap else "engine/out/review"
    files[f"{corpus}/manifest.json"] = json.dumps(manifest).encode()
    files[f"{corpus}/units-000.json"] = b"new"
    if swap:
        files["engine/out/review/manifest.json"] = json.dumps(
            {"generated_at": old, "human_unit_ids": pool}
        ).encode()
        files["engine/out/review/units-000.json"] = b"old"
        if rng.random() < 0.15:
            files["engine/out/review.discard/units-000.json"] = b"left"
        if rng.random() < 0.1:
            files["engine/out/review.superseded/units-000.json"] = b"half"
    if pool and rng.random() < 0.4:
        orphans = orphan_document(rng, old, pool, document)
        text = (json.dumps(orphans, ensure_ascii=False, indent=1) + "\n").encode()
        if rng.random() < 0.05:
            text = json.dumps(orphans).encode()
            foreign, label = True, "foreign orphans"
        files[f"var/verdict-orphans/{verdict_store._safe_stamp(old)}.json"] = text
    return Scenario(files, corpus, swap, swap and rng.random() < 0.7, foreign, label=label)


def campaign(trials: int, seed: int, work: Path, log: Callable[[str], None], *, clean: bool = True) -> dict:
    """Run `trials` generated scenarios one at a time, each under a directory of its own under `work`, deleted after it unless `clean` is unset, and return the tally; each disagreement is logged with its seed."""
    tally = {
        "trials": 0,
        "same": 0,
        "strict": 0,
        "different": 0,
        "killed": 0,
        "peak_bytes": 0,
        "seconds": 0.0,
    }
    for trial in range(trials):
        rng = random.Random(f"{seed}:{trial}")
        scenario = generated(rng)
        compared = compare_land(scenario, work / f"trial-{trial}")
        if clean:
            shutil.rmtree(work / f"trial-{trial}", ignore_errors=True)
        tally["trials"] += 1
        if compared.crate is not None:
            tally["peak_bytes"] = max(tally["peak_bytes"], compared.crate.peak_bytes)
            tally["seconds"] = max(tally["seconds"], compared.crate.seconds)
            if compared.crate.killed:
                tally["killed"] += 1
        if compared.same:
            tally["same"] += 1
        elif compared.strict:
            tally["strict"] += 1
            log(f"strict {seed}:{trial} {scenario.label}")
        else:
            tally["different"] += 1
            log(
                f"DIFFERENT {seed}:{trial} {scenario.label} foreign={scenario.foreign}: {compared.differences[:4]}"
            )
    return tally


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


# --- the accept ---------------------------------------------------------------------------

ACCEPT_BUILD = ROOT / "engine" / "sweep-rs" / "tests" / "fixtures" / "snapshot" / "after"
ACCEPT_STAMP = "2026-11-26T09:00:00Z"
ACCEPT_HUMAN = ["u-1AAAAAAAAAA", "u-1BBBBBBBBBB", "u-1CCCCCCCCCC"]
_TAKEN_AT = re.compile(rb'"taken_at": "[^"]*"')


@dataclass
class AcceptScenario:
    """One accept's inputs: its flags, the store's bytes (None for no file), the manifest's changes, the accept sweep's record, `current` under the home before it, whether another writer holds the store's lock for its first second, and whether the crate may part from Python here (the module docstring)."""

    label: str
    apply: bool = False
    retake: bool = False
    store: bytes | None = None
    manifest: dict = field(default_factory=dict)
    record: dict | None = None
    current: str | None = None
    lock_held: bool = False
    drop_kern: bool = False
    differs: bool = False


def _accept_tree(scenario: AcceptScenario, root: Path) -> dict:
    from engine.review import accept_sweep, snapshot as snapshot_module

    shutil.rmtree(root, ignore_errors=True)
    tables = root / "build"
    shutil.copytree(ACCEPT_BUILD, tables)
    if scenario.drop_kern:
        (tables / "kern.tsv").unlink()
    stamp = snapshot_module.tables_stamp(tables)
    manifest = {
        "mode": "table-diff",
        "generated_at": ACCEPT_STAMP,
        "human_unit_ids": ACCEPT_HUMAN,
        "totals": {"units": 7},
        "baseline": {
            "commit": "f8168ad1d2e48388cc2a658b6d937f550faef454",
            "taken_at": "2026-11-25T00:00:00Z",
            "digest": "0" * 64,
            "present": True,
        },
        "fonts": {"after": {"sha256": fingerprint.file_sha256(tables / "Senior-Regular.otf")}},
        "inputs_fingerprint": {"tables": stamp},
        **scenario.manifest,
    }
    _write(root / "engine" / "out" / "review" / "manifest.json", json.dumps(manifest))
    if scenario.store is not None:
        _write(root / verdict_store.AUTOSAVE_NAME, scenario.store)
    home = root / "home"
    if scenario.current is not None:
        _write(home / "current", scenario.current)
    record_path = root / "var" / "review" / "accept-sweep.json"
    outcome = accept_sweep.Outcome(record_path, scenario.record, swept=False)
    return dict(
        store=root / verdict_store.AUTOSAVE_NAME,
        corpus=root / "engine" / "out" / "review",
        tables=tables,
        home=home,
        pointer=root / "engine" / "review-snapshot.json",
        apply=scenario.apply,
        retake=scenario.retake,
        readiness=lambda: ({"checks": {"corpus": {"level": "ok", "detail": "present"}}}, True),
        stamped=lambda _tables: True,
        tell=lambda _store, _digest: False,
        sweep=lambda run=True: outcome,
    )


def _accept_files(root: Path) -> dict[str, bytes | None]:
    found = normalized(tree(root), root)
    out: dict[str, bytes | None] = {}
    for name, data in found.items():
        if name.endswith(".lock") or "/.taking-" in name:
            continue
        if data is not None and name.endswith("store.json.gz"):
            data = data[:10] + b"|" + gzip.decompress(data)
        elif data is not None:
            data = _TAKEN_AT.sub(b'"taken_at": "<taken_at>"', data)
        out[name] = data
    return out


def _run_accept(runner: Callable[..., int], arguments: dict, lock_held: bool) -> tuple[int, str]:
    printed = io.StringIO()
    stamp = verdict_store.now_stamp
    verdict_store.now_stamp = lambda: NOW
    releaser = None
    try:
        if lock_held:
            held = hold_flock(verdict_store_lock_path(arguments["store"]))
            held.__enter__()
            releaser = threading.Timer(1.0, lambda: held.__exit__(None, None, None))
            releaser.start()
        with contextlib.redirect_stdout(printed):
            code = runner(**arguments)
    finally:
        verdict_store.now_stamp = stamp
        if releaser is not None:
            releaser.join()
    return code, printed.getvalue()


def verdict_store_lock_path(store: Path) -> Path:
    from engine.review.store_lock import lock_path_for

    return lock_path_for(store)


def compare_accept(scenario: AcceptScenario, work: Path) -> list[str]:
    """Run `accept.run` and `control_plane_exec.accept_run` over two copies of the scenario's checkout and return where they part."""
    import functools

    from engine.pipeline import fixtures
    from engine.review import accept, snapshot as snapshot_module

    spec = fixtures.mini_spec()
    python_root, crate_root = work / "python", work / "crate"
    python_arguments = _accept_tree(scenario, python_root)
    crate_arguments = _accept_tree(scenario, crate_root)
    python_code, python_out = _run_accept(
        accept.run,
        {**python_arguments, "take": functools.partial(snapshot_module.take, spec=spec)},
        scenario.lock_held,
    )
    crate_code, crate_out = _run_accept(
        control_plane_exec.accept_run, {**crate_arguments, "spec": spec, "now": NOW}, scenario.lock_held
    )
    differences = []
    if python_code != crate_code:
        differences.append(f"exit {python_code} against {crate_code}")
    python_lines = python_out.replace(str(python_root), "<root>")
    crate_lines = crate_out.replace(str(crate_root), "<root>")
    if python_lines != crate_lines:
        differences.append(f"printed {python_lines!r} against {crate_lines!r}")
    python_files, crate_files = _accept_files(python_root), _accept_files(crate_root)
    for name in sorted(python_files.keys() | crate_files.keys()):
        if python_files.get(name, b"<missing>") != crate_files.get(name, b"<missing>"):
            differences.append(
                f"{name}: {python_files.get(name, b'<missing>')!r:.300} against {crate_files.get(name, b'<missing>')!r:.300}"
            )
    return differences


def accept_scenarios() -> list[AcceptScenario]:
    """The accept's scenarios, as the module docstring says."""

    def store(verdicts, stamp=ACCEPT_STAMP, notes="") -> bytes:
        return _store(
            stamp,
            [
                {"unit": unit, "verdict": verdict, "note": notes, "at": f"2026-11-26T09:0{index}:00.5Z"}
                for index, (unit, verdict) in enumerate(verdicts)
            ],
        )

    approved = store(
        [(unit, "approve") for unit in ACCEPT_HUMAN] + [("u-off", "reject")], notes='naïve "q"\n'
    )
    mixed = store([(ACCEPT_HUMAN[0], "approve"), (ACCEPT_HUMAN[1], "reject"), (ACCEPT_HUMAN[1], "skip")])
    record = {
        "format": "ams-review-accept-sweep/2",
        "key": {},
        "configs": {},
        "changes": [],
        "unwitnessed": [{"config": "ss03", "change": "x", "window": "y"}],
    }
    malformed = _store(
        ACCEPT_STAMP, [{"unit": ACCEPT_HUMAN[0], "verdict": "approve", "note": True, "at": "t"}]
    )
    scenarios = []
    for apply in (False, True):
        mode = "apply" if apply else "dry"
        scenarios += [
            AcceptScenario(f"{mode}-approved", apply=apply, store=approved),
            AcceptScenario(f"{mode}-approved-record", apply=apply, store=approved, record=record),
            AcceptScenario(f"{mode}-mixed", apply=apply, store=mixed),
            AcceptScenario(f"{mode}-blank", apply=apply, store=store([(ACCEPT_HUMAN[0], "neither")])),
            AcceptScenario(f"{mode}-no-store", apply=apply),
            AcceptScenario(f"{mode}-malformed", apply=apply, store=malformed),
            AcceptScenario(f"{mode}-unread", apply=apply, store=b"{not json", differs=True),
            AcceptScenario(f"{mode}-retake", apply=apply, retake=True, store=mixed),
            AcceptScenario(f"{mode}-retake-no-store", apply=apply, retake=True),
            AcceptScenario(
                f"{mode}-retake-no-totals",
                apply=apply,
                retake=True,
                store=mixed,
                manifest={"totals": None, "baseline": {"present": False}},
            ),
            AcceptScenario(f"{mode}-retake-unread", apply=apply, retake=True, store=b"[]", differs=True),
            AcceptScenario(f"{mode}-dangling", apply=apply, store=approved, current="fedcba987654\n"),
            AcceptScenario(f"{mode}-garbage-current", apply=apply, store=approved, current="not a name\n"),
            AcceptScenario(f"{mode}-no-kern", apply=apply, store=approved, drop_kern=True),
            AcceptScenario(
                f"{mode}-no-generated-at", apply=apply, store=approved, manifest={"generated_at": None}
            ),
        ]
    scenarios.append(AcceptScenario("apply-lock-held", apply=True, store=approved, lock_held=True))
    return scenarios


def accept_all(work: Path, log: Callable[[str], None]) -> dict:
    """Run every accept scenario (`accept_scenarios`) and log each difference; returns the tally."""
    tally = {"scenarios": 0, "same": 0, "strict": 0, "different": 0}
    for scenario in accept_scenarios():
        differences = compare_accept(scenario, work / scenario.label)
        tally["scenarios"] += 1
        if not differences:
            tally["same"] += 1
            log(f"same {scenario.label}")
        elif scenario.differs:
            tally["strict"] += 1
            log(f"strict {scenario.label}: {differences[:2]}")
        else:
            tally["different"] += 1
            log(f"DIFFERENT {scenario.label}: {differences[:4]}")
    return tally


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Hold the crate's review control plane to the Python.")
    commands = parser.add_subparsers(dest="command", required=True)
    lands = commands.add_parser("land-campaign", help="land generated scenarios in both and compare them")
    lands.add_argument("--trials", type=int, required=True)
    lands.add_argument("--seed", type=int, default=1)
    lands.add_argument("--work", type=Path, default=ROOT / "tmp" / "control-plane-campaign")
    lands.add_argument("--log", type=Path)
    reals = commands.add_parser("status-real", help="compare the readiness check over a checkout's real data")
    reals.add_argument("--checkout", type=Path, required=True)
    reals.add_argument("--work", type=Path, default=ROOT / "tmp" / "control-plane-status")
    reals.add_argument("--log", type=Path)
    accepts = commands.add_parser("accept", help="compare the accept over its scenarios")
    accepts.add_argument("--work", type=Path, default=ROOT / "tmp" / "control-plane-accept")
    accepts.add_argument("--log", type=Path)
    args = parser.parse_args(argv)
    log_file = args.log.open("a", encoding="utf-8") if args.log else None

    def log(line: str) -> None:
        print(line, flush=True)
        if log_file is not None:
            log_file.write(line + "\n")
            log_file.flush()

    if args.command == "accept":
        tally = accept_all(args.work, log)
        log(json.dumps(tally))
        return 0 if tally["different"] == 0 else 1
    if args.command == "status-real":
        tally = status_real(args.checkout, args.work, log)
        log(json.dumps(tally))
        return 0 if tally["different"] == 0 else 1
    tally = campaign(args.trials, args.seed, args.work, log)
    log(json.dumps(tally))
    return 0 if tally["different"] == 0 and tally["killed"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
