"""Print whether the review corpus is ready to adjudicate now.

It runs `engine.review.status.compute_status` over the production paths, which computes every row but the server's in the sweep binary and builds nothing, so while the binary is missing, stale, being rebuilt or answering what the Python does not read, each of those rows fails as not checked and names the remedy (`status.not_checked`), adds a row that says how many kerning changes are not approved in the kerning view, which only ever warns (`kerning_check`), and a check that a review server for this checkout is listening on port 7294 (one that names another checkout as its root fails it), and prints a checklist in `CHECK_ORDER`, or the status dict as JSON under `--json`. It exits 0 only when every blocking check passes and this checkout's server is up, so it can serve as a Makefile guard. With no unaccepted change its ready line says so. The artifact cycle calls `readiness` and `checklist` to print the same checklist at the end of every green pass that is not a staging pass, where a server that is not listening is a warning that keeps its remedy and leaves the ready line alone, so this CLI is for asking the question between passes, and `diff_summary_line` is the one-line count of the unaccepted changes for the cycle's summary.
"""

import argparse
import json
import sys
from collections.abc import Callable
from pathlib import Path

from engine.review import kern_changes, status
from engine.tools.review_server import other_checkout_root, server_listening

ROOT = Path(__file__).resolve().parents[2]
REVIEW_DIR = ROOT / "engine" / "out" / "review"
BUILD_OUT = ROOT / "engine" / "out" / "build"
CYCLE_SUMMARY_PATH = ROOT / "engine" / "out" / "cycle_summary.json"
AUTOSAVE_PATH = ROOT / "verdicts-autosave.json"
QUEUE_URL = "http://localhost:7294/#view=queue"

CHECK_ORDER = (
    "corpus",
    "freshness",
    "gates",
    "snapshot",
    "verdict_store",
    "blanks",
    "diff",
    "kerning",
    "server",
)


def readiness(
    *,
    with_server: bool = True,
    absent_server_blocks: bool = True,
    repo_root: Path = ROOT,
    review_dir: Path = REVIEW_DIR,
    build_out: Path = BUILD_OUT,
    autosave_path: Path = AUTOSAVE_PATH,
    cycle_summary_path: Path = CYCLE_SUMMARY_PATH,
    listening: Callable[[], bool] = server_listening,
    other_root: Callable[[Path], str | None] = other_checkout_root,
    recompute_table_diff: Callable | None = None,
) -> tuple[dict, bool]:
    """Return the status dict and whether the whole checklist passes. `with_server=False` leaves out the server row. The artifact cycle passes it at the end of a `make review-cycle` pass, because the recipe starts the server afterwards when none is up, or reports that it left none running, and a row read earlier would report as absent a server that is about to start. `absent_server_blocks=False` makes a server row that finds nothing listening a `warn` that keeps its `make review-serve` remedy and leaves the whole checklist's answer to the other rows; the artifact cycle passes it at the end of every other green pass, which needs no server to finish. A server for another checkout fails the row and the checklist either way. `recompute_table_diff` stands in for `status.table_diff_inputs`."""
    result = status.compute_status(
        repo_root,
        review_dir,
        build_out,
        autosave_path,
        cycle_summary_path,
        recompute_table_diff=recompute_table_diff,
    )
    result["checks"]["kerning"] = kerning_check(kern_changes.standing(repo_root, build_out))
    if not with_server:
        return result, bool(result["ready"])
    up = listening()
    other = other_root(repo_root) if up else None
    if other is not None:
        server_check = {
            "level": "fail",
            "detail": f"a review server for another checkout ({other}) holds port 7294",
            "remedy": "stop that checkout's review server, then make review-serve",
        }
    elif up:
        server_check = {"level": "ok", "detail": "listening on port 7294", "remedy": None}
    else:
        server_check = {
            "level": "fail" if absent_server_blocks else "warn",
            "detail": "not listening on port 7294",
            "remedy": "make review-serve",
        }
    result["checks"]["server"] = server_check
    return result, bool(result["ready"]) and (up or not absent_server_blocks) and other is None


def kerning_check(found: kern_changes.Standing) -> dict:
    """Return the checklist's kerning row: how many kern values differ from the accepted build's and how many of those are not approved in the kerning view. It warns while any is not, or while that is not known, and never fails, since a kern change takes no verdict and stops no accept."""
    clear = found.error is None and found.waiting == 0
    return {
        "level": "ok" if clear else "warn",
        "detail": f"{kern_changes.standing_text(found)}.",
        "remedy": None if clear or found.error is not None else f"look at them at {kern_changes.CHANGES_URL}",
        "changed": found.changed,
        "waiting": found.waiting,
    }


def checklist(result: dict, overall_ready: bool) -> list[str]:
    corpus = result["corpus"]
    lines = [
        f"Review corpus: {corpus['dir']}",
        f"  generated_at: {corpus['generated_at']}   repo_head: {corpus['repo_head']}",
        "",
    ]
    checks = result["checks"]
    for name in CHECK_ORDER:
        check = checks.get(name)
        if check is None:
            continue
        marker = {"ok": "✓", "warn": "!"}.get(check.get("level"), "✗")
        lines.append(f"  {marker} {name}: {check['detail']}")
        remedy = check.get("remedy")
        if check.get("level") != "ok" and remedy:
            lines.append(f"      remedy: {remedy}")
    lines.append("")
    diff = checks.get("diff")
    if not overall_ready:
        lines.append("NOT READY")
    elif isinstance(diff, dict) and diff.get("count") == 0:
        lines.append(f"READY - no unaccepted changes since {diff.get('since')}{_beside_the_count(diff)}")
    else:
        lines.append(f"READY - adjudicate at {QUEUE_URL}{_beside_the_count(diff)}")
    return lines


def _beside_the_count(diff: object) -> str:
    """What the diff row says that its count of changes leaves out, for a line that gives the count: the differences between the fonts that no unit shows, and the row's line counting the knock-on changes that have no unit of their own (`followed`, `followed_line` in `engine/sweep-blood/review_status.blood`), begun in lower case. Empty for a row that has neither."""
    if not isinstance(diff, dict):
        return ""
    out = ""
    unshown = diff.get("unshown") or 0
    if unshown:
        out += f"; {unshown:,} difference{'' if unshown == 1 else 's'} no unit shows, which `make review-accept` lists"
    followed = diff.get("followed")
    if isinstance(followed, str) and followed:
        line = followed.removesuffix(".")
        out += f"; {line[:1].lower()}{line[1:]}"
    return out


def diff_summary_line(result: dict) -> str | None:
    """The cycle summary's line, `review diff: N unaccepted changes since <sha12> (H need a verdict)`, from the status dict's diff row, followed by the differences no unit shows where the row has them (`_beside_the_count`); `review diff: ` and the row's detail for a row that counts nothing, as when the sweep binary could not answer (`status.not_checked`), or None when it has none, as for a corpus with no readable manifest."""
    diff = result.get("checks", {}).get("diff")
    if not isinstance(diff, dict):
        return None
    count = diff.get("count")
    if not isinstance(count, int):
        return f"review diff: {diff.get('detail')}"
    return (
        f"review diff: {count:,} unaccepted change{'' if count == 1 else 's'} since {diff.get('since')} "
        f"({diff.get('human', 0):,} need a verdict){_beside_the_count(diff)}"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split(".")[0] + ".")
    parser.add_argument("--json", action="store_true", help="dump the full status dict as JSON")
    args = parser.parse_args()

    result, overall_ready = readiness()
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        print("\n".join(checklist(result, overall_ready)))
    sys.exit(0 if overall_ready else 1)


if __name__ == "__main__":
    main()
