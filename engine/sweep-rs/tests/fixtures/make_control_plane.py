"""Write into `control-plane/` beside this file the land cases the control plane's command-line tests read (`engine/sweep-rs/tests/control_plane.rs`), each from what `engine/review/landing.py` does with it.

Each case is a directory: `before/`, the checkout's files the land reads (the store, the served corpus and the one beside it, the orphan documents); `after/`, the files the Python's land leaves there over the same tree, with the clock fixed at `NOW` (`verdict_store.now_stamp`), and the land's report with its `locked_s` written 0; `args.json`, the land's arguments, each path relative to the tree; `stdout.txt`, what it printed, the `[t] land-locked` line left out; and `exit.txt`, its exit status. In every file the tree's own path is written `<root>`. The cases are those of `engine/test_landing.py` and the store's shapes the review server writes: a carry that keeps, drops and orphans, onto an orphan document that holds some of what it sends; notes holding quotes, line ends and letters outside ASCII; a store already on the new stamp; no store; a store `well_formed` refuses; a land with no swap; a carry that orphans nothing beside an orphan document no writer wrote, which the land leaves as it is; a discard kept for the caller with an older discard left beside the corpus.

It also writes `control-plane/py-float-repr.txt`, one float a line as its IEEE 754 bits in hexadecimal and CPython's `repr` of it, which `src/pyform.rs`'s `py_float` is held to: floats of random bits, floats exactly halfway between the two shortest candidates of their length, where CPython takes the even one, and the edges of the switch to exponent form.

Run it from the repository root, after a change to the land, the store's form or these cases, with `uv run python engine/sweep-rs/tests/fixtures/make_control_plane.py`; it rewrites `control-plane/land/` and `control-plane/py-float-repr.txt`.
"""

from __future__ import annotations

import contextlib
import io
import json
import math
import random
import shutil
import struct
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.review import landing, verdict_store  # noqa: E402

OUT = HERE / "control-plane" / "land"
NOW = "2026-12-17T12:00:00Z"
STORE = "verdicts-autosave.json"
LIVE = "engine/out/review"
NEXT = "engine/out/review.next"


def record(
    unit: str, verdict: str | None = "approve", note: str = "", at: str = "2026-09-01T00:00:00Z"
) -> dict:
    return {"unit": unit, "verdict": verdict, "note": note, "at": at}


def store(stamp, records, cleared=None) -> bytes:
    """A store as the review server writes it (`verdict_store.store_bytes`), its records as given."""
    document = {"format": verdict_store.EXPORT_FORMAT, "manifest_generated_at": stamp, "exported_at": stamp}
    head = json.dumps(document, ensure_ascii=False)[:-1]
    lines = [json.dumps(entry, ensure_ascii=False) for entry in records]
    text = head + ', "verdicts": [\n' + ",\n".join(lines) + "\n]"
    if cleared:
        text += ', "cleared": ' + json.dumps(
            [{"unit": unit, "at": at} for unit, at in sorted(cleared.items())], ensure_ascii=False
        )
    return (text + "}\n").encode()


def corpus(stamp, ids, marker) -> dict[str, bytes]:
    return {
        "manifest.json": json.dumps({"generated_at": stamp, "human_unit_ids": sorted(ids)}).encode(),
        "units-000.json": marker.encode(),
    }


def tree(
    store_bytes: bytes | None, live: dict, staged: dict | None, extra: dict | None = None
) -> dict[str, bytes]:
    files: dict[str, bytes] = {}
    if store_bytes is not None:
        files[STORE] = store_bytes
    for name, data in live.items():
        files[f"{LIVE}/{name}"] = data
    for name, data in (staged or {}).items():
        files[f"{NEXT}/{name}"] = data
    files.update(extra or {})
    return files


def orphans(stamp, records) -> bytes:
    document = {
        "format": verdict_store.EXPORT_FORMAT,
        "manifest_generated_at": stamp,
        "exported_at": "2026-11-26T12:25:16Z",
        "verdicts": records,
    }
    return (json.dumps(document, ensure_ascii=False, indent=1) + "\n").encode()


SWAP = {"corpus": NEXT, "staged": NEXT, "live": LIVE}
CASES: dict[str, tuple[dict[str, bytes], dict]] = {
    "carry": (
        tree(
            store(
                "A",
                [
                    record("u-1", "reject", 'too "close"\nby a pixel · ·Tea'),
                    record("u-2", note="naïve café 🙂"),
                    record("u-3", "skip", at="2026-09-03T00:00:00Z"),
                    record("u-6", "skip", at=""),
                    record("u-7", "neither", "back\\slash\ttab"),
                    record("u-9", "skip"),
                ],
                {"u-4": "2026-09-02T00:00:00Z", "u-5": "2026-09-02T00:00:00Z"},
            ),
            corpus("A", ["u-1", "u-2", "u-3"], "old"),
            corpus("B", ["u-1", "u-3", "u-4", "u-6"], "new"),
            {
                "var/verdict-orphans/A.json": orphans(
                    "A",
                    [
                        {
                            **record("u-2", note="naïve café 🙂"),
                            "reason": "orphan",
                            "recorded_at": "2026-11-26T12:25:16Z",
                        },
                        {
                            **record("u-8", verdict=None),
                            "reason": "conflict",
                            "recorded_at": "2026-11-26T12:25:16Z",
                        },
                    ],
                )
            },
        ),
        SWAP,
    ),
    "same-stamp": (
        tree(
            store("A", [record("u-1"), record("u-2")]),
            corpus("A", ["u-1"], "old"),
            corpus("A", ["u-1"], "promoted"),
        ),
        SWAP,
    ),
    "no-store": (tree(None, corpus("A", ["u-1"], "old"), corpus("B", ["u-1"], "new")), SWAP),
    "malformed": (
        tree(
            store("A", [record("u-1"), {"unit": "u-2", "verdict": "approve", "note": True, "at": "x"}]),
            corpus("A", ["u-1"], "old"),
            corpus("B", ["u-1"], "new"),
        ),
        SWAP,
    ),
    "no-swap": (
        tree(store("A", [record("u-1"), record("u-2", "skip", at="")]), corpus("B", ["u-2"], "served"), None),
        {"corpus": LIVE},
    ),
    "orphan-doc-untouched": (
        tree(
            store("A", [record("u-1"), record("u-2", "reject")]),
            corpus("A", ["u-1", "u-2"], "old"),
            corpus("B", ["u-1", "u-2"], "new"),
            {"var/verdict-orphans/A.json": b"{hand-edited"},
        ),
        SWAP,
    ),
    "keep-discard": (
        tree(
            store("A", [record("u-1"), record("u-2")]),
            corpus("A", ["u-1", "u-2"], "old"),
            corpus("B", ["u-2"], "new"),
            {"engine/out/review.discard/units-000.json": b"left by a land whose delete was cut short"},
        ),
        {**SWAP, "keep_discard": True},
    ),
}


def arguments(root: Path, args: dict) -> list[str]:
    argv = [
        "--autosave",
        str(root / STORE),
        "--run-dir",
        str(root / "run"),
        "--corpus",
        str(root / args["corpus"]),
    ]
    if "staged" in args:
        argv += ["--staged", str(root / args["staged"]), "--live", str(root / args["live"])]
        if args.get("keep_discard"):
            argv.append("--keep-discard")
    return argv


def written(root: Path) -> dict[str, bytes]:
    found = {}
    marker = str(root).encode()
    for path in sorted(root.rglob("*")):
        if path.is_file():
            data = path.read_bytes().replace(marker, b"<root>")
            if path.name == landing.REPORT_NAME:
                report = json.loads(data)
                report["locked_s"] = 0.0
                data = (json.dumps(report, indent=1) + "\n").encode()
            found[path.relative_to(root).as_posix()] = data
    return found


def floats() -> list[float]:
    """The floats `py-float-repr.txt` holds, as the module docstring says, from a fixed seed."""
    rng = random.Random(20261217)
    found: list[float] = []
    while len(found) < 2000:
        value = struct.unpack("<d", rng.getrandbits(64).to_bytes(8, "little"))[0]
        if math.isfinite(value):
            found.append(value)
    for low, fractions in (
        (2**50, (0.25, 0.75)),
        (2**47, (0.125, 0.375, 0.625, 0.875)),
        (2**44, (0.0625, 0.1875, 0.8125)),
    ):
        for _ in range(300):
            found.append(rng.randrange(low, 2 * low) + rng.choice(fractions))
    found += [
        1216170762708389.25,
        0.0001,
        9.999999999999999e-05,
        1e-05,
        1e16,
        9999999999999998.0,
        123456789012345680.0,
    ]
    found += [5e-324, 1.7976931348623157e308, 0.1, 0.5, 2.5, 1.0, 1234.5, 0.012]
    found += [-value for value in found[:50]]
    return found


def main() -> None:
    lines = [f"{struct.unpack('<Q', struct.pack('<d', value))[0]:016x} {value!r}\n" for value in floats()]
    (OUT.parent / "py-float-repr.txt").write_text("".join(lines), encoding="utf-8")
    shutil.rmtree(OUT, ignore_errors=True)
    for name, (files, args) in CASES.items():
        case = OUT / name
        for relative, data in files.items():
            target = case / "before" / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        with tempfile.TemporaryDirectory() as scratch:
            root = Path(scratch).resolve() / "tree"
            shutil.copytree(case / "before", root)
            printed = io.StringIO()
            stamp = verdict_store.now_stamp
            verdict_store.now_stamp = lambda: NOW
            try:
                with contextlib.redirect_stdout(printed):
                    code = landing.main(arguments(root, args))
            finally:
                verdict_store.now_stamp = stamp
            for relative, data in written(root).items():
                target = case / "after" / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
            lines = [
                line
                for line in printed.getvalue().replace(str(root), "<root>").splitlines()
                if not line.startswith("[t] ")
            ]
        (case / "args.json").write_text(json.dumps(args, indent=1) + "\n", encoding="utf-8")
        (case / "stdout.txt").write_text("".join(line + "\n" for line in lines), encoding="utf-8")
        (case / "exit.txt").write_text(f"{code}\n", encoding="utf-8")


if __name__ == "__main__":
    main()
