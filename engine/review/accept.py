"""Accept the table-diff corpus's changes, and remake the accepted snapshot on a machine without it.

The accept, `uv run python -m engine.review.accept [--apply] [--retake]` (`make review-accept`), makes the build the corpus shows the accepted one. Without `--apply` it is a dry run: it prints every refusal `--apply` would make and what `--apply` would write, writes nothing but the accept sweep's record (below), and exits 1 when `--apply` would refuse. It builds nothing: it reads the store and plans the writes in the sweep binary (`accept_plan`), and with a binary that is not the one its sources build it says so in their place, naming `make sweep-build`, and exits 1, as it does, naming the wait, when a build of the binary holds its relink lock longer than `sweep_binary.BUSY_WAIT_SECONDS`. Its refusals, each with nothing written but that record, in this order:

- the corpus under engine/out/review has no manifest that reads;
- `make verdict-ready`'s blocking checks fail (`store_guards.readiness_refusal`), among them the snapshot row and the freshness of the corpus against the sources;
- the corpus does not show engine/out/build: its after font is not Senior-Regular.otf byte for byte, or its `tables` component is not the stamp of that build's windows heads (`snapshot.tables_stamp`);
- a pass holds the artifact cycle's pass lock (taken without waiting and held to the end, `store_guards.pass_lock`);
- the corpus on disk once the sweep is done does not show engine/out/build as it is then, asked again as above, since a build can run while the sweep does;
- the accept sweep's record for the current inputs holds changes the corpus was not built with (`accept_sweep.refusal`), which the next `make artifact-cycle` adds to the corpus;
- a human unit of the corpus is blank, skipped, rejected or neither.

A kern change takes no verdict, so none refuses the accept, but a first line says how many of them the author has not approved in the kerning view (`engine/review/kern_changes.py`).

Once the refusals before it are clear, the accept, dry run and `--apply` alike, holds the pass lock and runs the accept's sweep (`engine/review/accept_sweep.py`) when no record answers for the current inputs, in one process of the sweep binary: the window diff, which compares the snapshot's windows rows with the build's and makes witness texts for every cell change, whatever context it needs (`engine/sweep-blood/window_diff.blood`), then the shaping of those witnesses beside the corpus build's candidates, which writes what it finds that no candidate of the corpus build shows to var/review/accept-sweep.json (`engine/review/sweep_record.py`), and prints each cell change no text shows. A record that already answers is read instead, so a second accept over the same inputs sweeps nothing. While a refusal before it stands, the dry run only reads the record. The sweep takes minutes, so once it is done both read the corpus again and match it with the build again (`match_refusal`). `--retake` skips the sweep with the verdict checks.

`--apply`, holding the pass lock, runs the section that holds the store's lock in the sweep binary (`ams-sweep accept-apply`, which the head of `engine/sweep-blood/accept_apply.blood` describes, through `accept_apply`), with a lifeline. It takes the store's lock, waiting for it, the path every writer of the store but the review server's saves takes, so it runs while the review server listens, which answers a save made meanwhile with a retryable 503; it checks the verdicts again, and before it installs the snapshot it compares the staged copy's font and tables' stamp with the corpus's, and for `--retake` with the build it checked, so a build that changes after every check above is refused with the snapshot, the pointer and the store as they were; then it:

1. takes a snapshot of engine/out/build into a staging directory under var/keep/review-snapshot renamed into place, keeping the snapshot it replaces as the previous one;
2. writes the tracked pointer, engine/review-snapshot.json, naming it, which goes into the commit with the edit it accepts, so the commit that last changed the pointer is the one the snapshot stands for (`snapshot.pointer_commit`);
3. keeps the store as found, gzipped, at var/keep/review-accept/store.json.gz, replacing the one the last accept kept, and writes an empty store stamped for the served corpus;
4. tells the open review tabs, when this checkout's review server listens (`store_guards.serves`), to reload onto the empty store (`ams:store/<snapshot digest>` through livereload's /forcereload, `review_server.force_reload`), so none goes on showing the verdicts the accept consumed.

The dry run reads the store and plans those writes in the binary too (`accept_plan`). A store the binary does not read is refused, dry run, `--apply` and `--retake` alike, so the accept never empties a store it cannot keep as found; the refusal says whether the review server takes it for no store or may be serving its verdicts, and what mends it, as the readiness check's store row does (`StoreRefusal` in `engine/sweep-blood/verdict_store.blood`). A stop before the binary's take installs the snapshot writes nothing, and one after it lets the binary write the pointer and the store before it ends. A binary that ends without its answer is judged by what is on disk (`accept_written`): nothing written, all of it, or part of it, for which the accept names what to run. A Ctrl-C during `--apply` ends it with exit status 130 and a line saying what is written.

`--retake` skips the verdict refusals and the readiness and corpus refusals, for a snapshot-format bump, which leaves no snapshot this checkout reads, and for a snapshot no build of its commit remakes, both of which leave the snapshot row failing and the corpus stale. It checks instead that engine/out/build's tables carry the stamp the sources on disk give (`run_build.tables_inputs`), and that the build there is one green build of them (`engine/review/settled_build.py`), so the snapshot is of this tree's build and not of one build's tables beside another's font, and it prints the span it accepts unreviewed: the commit the old snapshot stands for, or that none is known, and the corpus's counts when it can read them. The snapshot it installs is of the build that check read, by its font and its tables' stamp (`build_marks`).

The remake, `uv run python -m engine.review.accept remake [--rev REV] [--home DIR]` (`make review-snapshot-remake`), installs the snapshot the pointer names on a clone or machine without it; a cycle pass on such a machine runs it unless the snapshot it takes of engine/out/build, before it plans or once its run_build is done, installs in its place (`install_built`; `artifact_cycle.install_accepted_snapshot` says which pass takes one and when). It reads the pointer at `--rev`, by default the last commit that changed it (`snapshot.last_pointer_commit`); a snapshot under the home that already holds the pointer's digest is made current with no build. Otherwise, holding the pass lock, it exports that revision's tree with `git archive` into var/cycle/snapshot-remake/tree (no worktree, and no `.git`: the build names no commit it cannot read, `run_build.head_commit` answering None there), runs that tree's own build there (`build`, run_build's table build and glyph chain, then that tree's `engine.review.snapshot take` into a scratch home beside it), and installs the result (`snapshot.install`) once its digest is the pointer's. The tree builds into var/cycle/snapshot-remake/out, which starts from hard links to engine/out/build's windows head, head file and parts when that head reads and the two share a file system (`link_windows`, which holds the lock on engine/out/build as one of its readers and so waits for a build running there), so the tree's windows writer writes a segment of only the rows that differ, and no part when none differ, instead of the whole payload as a base, unless the parts' fold is due or a part is not the one the head records; the snapshot of such a build is installed only once its windows rows, read from the parts on disk, give the table digest its record holds (`windows_refusal`). When that check or the digest refuses it, or the build over the links fails, as it does when that revision's programs do not read a part this checkout's programs wrote, the remake says why, and, after a refusal by that check, that engine/out/build's windows head file and parts do not match their own head when they do not (`live_windows_mismatch`), and builds once more into var/cycle/snapshot-remake/unlinked/out, which starts empty, and installs that build's snapshot only once both checks pass; a build that started empty is not built again. The children run with `UV_PYTHON` at the version of the Python the remake runs under, so the tree's virtual environment is made with this checkout's Python whatever `.python-version` the tree holds or lacks: the tables' stamp hashes the pipeline's code as that Python's AST dump (`fingerprint._projected_python`), so a tree built under another minor version stamps its tables differently. They run with `UV_CACHE_DIR` at this checkout's uv cache. A digest that is not the pointer's is reported with `make review-accept ARGS='--apply --retake'` as the remedy, and the work directory is left for inspection; a pass deletes it. The load and install here run in this checkout's sweep binary, and the tree's snapshot take in the tree's own where its revision takes snapshots in the binary; a sweep binary that does not build or fails ends the remake with one line, as it ends the accept. When the pointer records the Python that took the snapshot and the remade snapshot was taken under another (`_python_clause`), the report names both. A remake that ends, alone or in a pass, appends a `snapshot-remake` check line to the cycle-timings journal with its outcome, its seconds unless it found the snapshot in the home and made it current, which records no figures even when loading the snapshot built the sweep binary, and its peak RSS and writes when it reached its sweep-binary step or the sweep binary failed (`record_remake`, which says what a skipped, a refused and a stopped remake record).

`install_built` is what a pass runs in the remake's place: it takes a snapshot of engine/out/build into var/cycle/snapshot-built and installs it only when the home holds no directory under the pointer's digest, its digest is the pointer's and its windows rows, read from the parts on disk, give the table digest its record holds (`windows_refusal`). The digest leaves out when and where a snapshot was taken, so that snapshot holds the files the remake's would hold. It appends a `snapshot-install` check line to the cycle-timings journal (`record_install`).

`uv run python -m engine.review.accept build --out DIR` is the remake's build, which it runs inside the exported tree: the tables of the tree's sources stamped as a full run stamps them, and the glyph chain over them, which writes Senior-Regular.otf and kern.tsv.
"""

from __future__ import annotations

import argparse
import contextlib
import functools
import gzip
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import time
import zlib
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.pipeline import fingerprint  # noqa: E402
from engine.review import kern_changes, snapshot, snapshot_exec  # noqa: E402
from engine.review.store_lock import LockBusy, holder  # noqa: E402
from engine.review.verdict_store import AUTOSAVE_NAME, latest_by_unit, parse_autosave_payload  # noqa: E402
from engine.tools import harfbuzz_source, peak_rss, store_guards, sweep_binary, write_meter  # noqa: E402
from engine.tools.cycle_timings import (  # noqa: E402
    CYCLE_RUN_ENV,
    OUTPUT_COUNTS_ENV,
    REFUSED_STATUS,
    CheckResult,
    record_check,
)

if TYPE_CHECKING:
    from engine.review.accept_sweep import Outcome

KEEP = Path("var") / "keep" / "review-accept"
KEPT_STORE = "store.json.gz"
REMAKE_WORK = ROOT / "var" / "cycle" / "snapshot-remake"
# Where `install_built` takes its snapshot before it moves it into the home.
BUILT_WORK = ROOT / "var" / "cycle" / "snapshot-built"
RETAKE_REMEDY = "make review-accept ARGS='--apply --retake'"
# The name of the remake's check lines in the cycle-timings journal (`record_remake`).
REMAKE_CHECK = "snapshot-remake"
# The name of the check lines of the install of a build's own snapshot that a pass runs in the remake's place (`record_install`).
INSTALL_CHECK = "snapshot-install"
# The `format` values of the sweep binary's accept-apply request and its two answers (`engine/sweep-blood/accept_apply.blood`).
ACCEPT_REQUEST_FORMAT = "ams-accept-apply-request/2"
ACCEPT_PLAN_FORMAT = "ams-accept-plan/1"
ACCEPT_APPLY_FORMAT = "ams-accept-apply/1"
# The line a whole accept ends with.
_NEXT_LINE = "next: commit {pointer} with the edit it accepts, and run `make artifact-cycle`, which builds the corpus against the new snapshot"


class Refused(RuntimeError):
    """A refusal of the accept or the remake; the message names the cause and the remedy, and nothing was written."""


class PartlyWritten(Refused):
    """A failure of the accept after the sweep binary installed the snapshot: the message says what is installed and what to run next."""


def read_corpus(corpus: Path) -> dict:
    """The corpus's manifest, refused when it does not read as a JSON object."""
    try:
        manifest = json.loads((Path(corpus) / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise Refused(f"the corpus {corpus} has no manifest that reads ({error})") from None
    if not isinstance(manifest, dict):
        raise Refused(f"the corpus {corpus} has no manifest that reads (it is not a JSON object)")
    return manifest


def build_marks(tables: Path) -> dict[str, str | None]:
    """What tells the build in `tables` from another: its Senior-Regular.otf's SHA-256 (`font`) and the stamp its windows head records (`tables`, `snapshot.tables_stamp`), each None where there is none."""
    try:
        font = fingerprint.file_sha256(Path(tables) / snapshot.FONT_NAME)
    except OSError:
        font = None
    return {"font": font, "tables": snapshot.tables_stamp(tables)}


def match_refusal(manifest: Mapping, tables: Path) -> str | None:
    """Why the corpus does not show the build in `tables`, or None when it does: its after font is that build's Senior-Regular.otf byte for byte, and its `tables` component is the stamp that build's windows heads record (`snapshot.tables_stamp`)."""
    fonts = manifest.get("fonts")
    after = fonts.get("after") if isinstance(fonts, dict) else None
    recorded = after.get("sha256") if isinstance(after, dict) else None
    built = build_marks(tables)
    if built["font"] is None or recorded != built["font"]:
        return (
            f"the corpus's after font is not {Path(tables) / snapshot.FONT_NAME}; run `make artifact-cycle`"
        )
    fp = manifest.get("inputs_fingerprint")
    stamp = built["tables"]
    if stamp is None or not isinstance(fp, dict) or fp.get("tables") != stamp:
        return f"the corpus was built over other tables than {tables} holds; run `make artifact-cycle`"
    return None


def tell_open_tabs(store: Path, digest: str) -> bool:
    """Tell the tabs open on this checkout's review server, when it listens and may write `store` (`store_guards.serves`), to reload onto the store the accept emptied (`ams:store/<digest>`, `review_server.force_reload`), and return whether the server took it."""
    from engine.tools.review_server import force_reload

    return store_guards.serves(store) and force_reload(f"ams:store/{digest}")


def tables_current(tables: Path) -> bool:
    """Whether the tables in `tables` carry the stamp the sources on disk give (`run_build.tables_inputs`), which a retake requires of the build it snapshots."""
    from engine.pipeline import run_build

    return snapshot.tables_stamp(tables) == run_build.tables_inputs()


def unsettled(tables: Path) -> str | None:
    """Why the build in `tables` is no green build of the sources on disk (`settled_build.refusal`), which a retake requires too."""
    from engine.review import settled_build

    return settled_build.refusal(tables)


def default_sweep(*, store: Path, tables: Path, home: Path, run: bool = True) -> Outcome:
    """The accept's sweep over the current snapshot under `home` and the build in `tables`, with its record beside `store` (`accept_sweep.ensure`); with `run` unset it only reads the record that answers for these inputs."""
    from engine.review import accept_sweep

    return accept_sweep.ensure(store=store, tables=tables, home=home, run=run)


# --- the section in the sweep binary ---------------------------------------------------


class Interrupted(KeyboardInterrupt):
    """A Ctrl-C that ended the accept's section, carrying what `accept_written` judged is on disk once the binary beside it had ended."""

    def __init__(self, written: Written) -> None:
        super().__init__(written.state)
        self.written = written


def accept_request(
    mode: str,
    *,
    store: Path,
    corpus: Path,
    tables: Path,
    home: Path,
    pointer: Path,
    retake: bool,
    swept: Outcome | None,
    checked: Mapping[str, str | None] | None = None,
    take: dict | None = None,
) -> dict:
    """The sweep binary's request for the accept's section (`mode` `apply`) or the dry run's reading of the store (`plan`), `ACCEPT_REQUEST_FORMAT`, which `parse_accept_request` in `engine/sweep-blood/accept_apply.blood` reads; `swept` is the accept's sweep's `accept_sweep.Outcome`, or None, and `checked` the build a retake's caller checked (`build_marks`), None for anything but its `apply`. Git is asked only for a retake, whose span line names the commit the old snapshot stands for."""
    return {
        "format": ACCEPT_REQUEST_FORMAT,
        "mode": mode,
        "store": str(store),
        "corpus": str(corpus),
        "tables": str(tables),
        "home": str(home),
        "pointer": str(pointer),
        "retake": retake,
        "checked": None if checked is None else dict(checked),
        "git": snapshot.git_facts(Path(store).parent) if retake else {"commit": None, "digest": None},
        "sweep": None if swept is None else {"path": str(swept.path), "record": swept.record},
        "take": take,
    }


def accept_plan(
    *, store: Path, corpus: Path, tables: Path, home: Path, pointer: Path, retake: bool, swept: Outcome | None
) -> dict:
    """The dry run's reading of the store and its plan of `--apply`'s writes, in the sweep binary (`ams-sweep accept-apply` in plan mode, without the store's lock): `{refusal, span, lines}`, the store's or the verdicts' refusal, a retake's span line, and the plan's lines. It builds nothing: a binary that is not the one its sources build raises `sweep_binary.SweepStaleError`, and one a build holds raises `SweepBusyError`."""
    request = accept_request(
        "plan",
        store=store,
        corpus=corpus,
        tables=tables,
        home=home,
        pointer=pointer,
        retake=retake,
        swept=swept,
    )
    ran = snapshot_exec.run(["accept-apply", "-"], json.dumps(request).encode(), lifeline=False, build=False)
    return snapshot_exec.answer(
        ran.stdout, "accept-apply", frozenset({"format", "refusal", "span", "lines"}), ACCEPT_PLAN_FORMAT
    )


def _say_to(say: Callable[[str], None]) -> Callable[[str], None]:
    """Route a line the binary says: a line of the take's (`snapshot: `) to stderr, as the snapshot's warnings go, and every other to `say`."""

    def routed(line: str) -> None:
        if line.startswith("snapshot: "):
            print(line, file=sys.stderr, flush=True)
        else:
            say(line)

    return routed


@dataclass(frozen=True)
class Held:
    """What a checkout holds of an accept's writes (`held_now`): the snapshot directory `current` names, None for none or a `current` that does not read, and the bytes of the pointer, the store and the store the last accept kept (`KEEP` / `KEPT_STORE` beside the store), None for no file."""

    current: str | None
    pointer: bytes | None
    store: bytes | None
    kept: bytes | None


def held_now(*, store: Path, home: Path, pointer: Path) -> Held:
    """What the checkout holds of an accept's writes now."""
    try:
        named = snapshot.read_current(Path(home)).name
    except snapshot.SnapshotError:
        named = None

    def read(path: Path) -> bytes | None:
        try:
            return Path(path).read_bytes()
        except OSError:
            return None

    return Held(named, read(pointer), read(store), read(Path(store).parent / KEEP / KEPT_STORE))


@dataclass(frozen=True)
class Written:
    """What an accept wrote (`accept_written`): `state` is `none`, `all` or `part`; `digest` the snapshot the pointer names when this accept wrote it; `message` what is on disk, for a partial write what to run, and last why the accept was judged from disk, empty for an accept the binary answered for; and `saved_since`, for a whole accept, whether a save has reached the emptied store since."""

    state: str
    digest: str | None
    message: str
    saved_since: bool = False


def _pointer_digest(raw: bytes | None, pointer: Path) -> str | None:
    if raw is None:
        return None
    try:
        return snapshot.parse_pointer(raw.decode("utf-8"), str(pointer))["digest"]
    except snapshot.SnapshotError, UnicodeDecodeError:
        return None


def _empty_for(raw: bytes | None, stamp: object) -> bool:
    """Whether the store's bytes read as the empty store an accept writes for the corpus stamped `stamp`: no verdict and no tombstone."""
    if raw is None or not isinstance(stamp, str):
        return False
    try:
        document = parse_autosave_payload(raw)
    except ValueError:
        return False
    return (
        document is not None
        and document["manifest_generated_at"] == stamp
        and document["verdicts"] == []
        and not document.get("cleared")
    )


def _verdicts_in(raw: bytes | None) -> dict[str, tuple] | None:
    """The store's latest record by unit as `(verdict, note, at)`, or None for no store or one that does not read."""
    try:
        document = parse_autosave_payload(raw) if raw is not None else None
    except ValueError:
        return None
    if document is None:
        return None
    return {
        unit: (record.get("verdict"), record.get("note") or "", record.get("at"))
        for unit, record in latest_by_unit(document["verdicts"]).items()
    }


def _kept_as(kept: bytes | None, found: bytes | None) -> bool:
    """Whether the kept copy's bytes unpack to `found`, the store as the accept found it."""
    if kept is None or found is None:
        return False
    try:
        return gzip.decompress(kept) == found
    except OSError, EOFError:
        return False


def accept_written(
    before: Held,
    after: Held,
    *,
    store: Path,
    home: Path,
    pointer: Path,
    stamp: object,
    retake: bool,
    cause: str,
) -> Written:
    """What an accept wrote, judged by what each of its writes is now, never by whether a file merely differs from before nor from `current` alone; `before` is what the checkout held before the binary started, `after` what it holds now.

    The snapshot counts as installed when `current` moved to it, or when the pointer changed and names the snapshot `current` names; the pointer as written when its content changed to name that snapshot. The store counts as kept and emptied by what the files hold: when the copy the accept keeps of it (`KEEP` / `KEPT_STORE`) changed or the store did, and the store reads as the empty store this accept writes for the corpus stamped `stamp`; or when the kept copy unpacks to the store as this run found it and the store holds none of the verdicts it held then, as they were: the accept kept it and emptied it, and a save has reached it since (`saved_since`), as a tab's save that met the accept's lock and was sent again does. That holds whether this run wrote the kept copy or a run before it kept the same bytes and died before it emptied the store, which a retake then empties; a store that still holds a verdict it was found with, one a save cleared or one a tab sent again, is not judged emptied, and a store found empty counts only when this run wrote the kept copy. The accept is whole when the store is emptied and the pointer names the snapshot `current` names, which an accept of the snapshot already accepted leaves with neither of them changed. A store that changed otherwise was changed by another writer, the review server's save, and is said to be.

    The message leads with what is on disk, then for a partial write what to run, then in parentheses `cause`, why the accept was judged from disk. Nothing written gives a message that says the home, the pointer and the store are as the accept found them, which its caller follows with its own line that nothing was written. Every remedy that runs an accept again says that it replaces the kept copy, and once this accept has kept the store it found, none is advised before that copy is set aside, since it is then the only copy of the verdicts the accept took.
    """
    store_name = Path(store).name
    pointer_name = Path(pointer).name
    kept = Path(store).parent / KEEP / KEPT_STORE
    after_digest = _pointer_digest(after.pointer, Path(pointer))
    pointer_changed = after.pointer != before.pointer
    names_current = (
        after_digest is not None
        and after.current is not None
        and after_digest[: snapshot.DIGEST_NAME_LENGTH] == after.current
    )
    installed = (
        after.current
        if after.current is not None
        and (after.current != before.current or (pointer_changed and names_current))
        else None
    )
    pointed = installed is not None and pointer_changed and names_current
    kept_changed = after.kept is not None and after.kept != before.kept
    found_verdicts = _verdicts_in(before.store) or {}
    now_verdicts = _verdicts_in(after.store) or {}
    saved_since = (
        _kept_as(after.kept, before.store)
        and after.store != before.store
        and not _empty_for(after.store, stamp)
        and (bool(found_verdicts) or kept_changed)
        and all(now_verdicts.get(unit) != verdict for unit, verdict in found_verdicts.items())
    )
    emptied = saved_since or (
        _empty_for(after.store, stamp)
        and after.kept is not None
        and (kept_changed or after.store != before.store)
    )
    if emptied:
        store_said = f"{store_name} is emptied, kept as found at {kept}" + (
            ", and a save has reached it since" if saved_since else ""
        )
    elif after.store == before.store:
        store_said = f"{store_name} is as found"
    else:
        store_said = f"{store_name} was changed by another writer meanwhile, not by the accept"
    if installed is None and not pointed and not emptied:
        if after.store == before.store:
            message = f"{home}, {pointer_name} and {store_name} are as the accept found them ({cause})"
        else:
            message = f"{home} and {pointer_name} are as the accept found them, and {store_name} was changed by another writer, not by the accept ({cause})"
        return Written("none", None, message)
    if emptied and names_current:
        return Written(
            "all",
            after_digest,
            f"the accept is written whole: the snapshot {after.current} is current under {home} and {pointer_name} names it; {store_said} ({cause})",
            saved_since,
        )
    snapshot_said = (
        f"the snapshot {installed} is current under {home}"
        if installed is not None
        else f"no snapshot is newly current under {home}"
    )
    replacing = f"keeping {store_name} as found at {kept} in place of the copy there"
    if kept_changed and not emptied:
        recovery = (
            f"{kept} holds the store the accept found, with the verdicts it took: copy it aside before anything else, "
            f"since an accept run again, `make review-accept ARGS='--apply --retake'` among them, replaces it, {replacing}; "
            f"then `make review-accept ARGS='--apply --retake'` writes the rest and empties {store_name}"
        )
    elif not pointed and installed is not None:
        if retake:
            recovery = f"`make review-accept ARGS='--apply --retake'` again keeps that snapshot and writes the rest, {replacing}"
        else:
            accepted = (
                f"the accepted snapshot {before.current}" if before.current else "the accepted snapshot"
            )
            recovery = (
                f"`make review-snapshot-remake` makes {accepted} current again, keeping {installed} beside it, and "
                f"`make review-accept ARGS=--apply` then keeps {installed} and writes the rest, {replacing}"
            )
    elif pointed and not emptied:
        recovery = (
            f"`make review-accept ARGS='--apply --retake'` writes the rest, {replacing}, and empties it"
        )
    else:
        recovery = "look at the home, the pointer and the store before running the accept again"
    message = (
        f"the accept is written in part: {snapshot_said}; "
        f"{pointer_name} {'names it' if pointed else 'is not written'}; {store_said}; {recovery} ({cause})"
    )
    return Written("part", after_digest if pointed else None, message)


def _cause_of(error: Exception) -> str:
    """The first clause of a binary's failure, without the lines it said: `the sweep binary exited -9 on accept-apply`, not the plan lines that follow it."""
    first = str(error).strip().splitlines()[0] if str(error).strip() else type(error).__name__
    return first.split(": ", 1)[0]


def accept_apply(
    *,
    spec=None,
    repo_root: Path = snapshot.REPO_ROOT,
    say: Callable[[str], None] = print,
    now: str | None = None,
    store: Path,
    corpus: Path,
    tables: Path,
    home: Path,
    pointer: Path,
    retake: bool,
    swept: Outcome | None,
    checked: Mapping[str, str | None] | None = None,
) -> Written:
    """Run the accept's section in the sweep binary (`ams-sweep accept-apply`, `accept_request`'s arguments) with a lifeline, saying its lines through `say` as they come, and return the whole accept once everything is written (`Written` in state `all`, its `digest` the snapshot's, its message empty when the binary answered). The take reads `spec`'s dump, this checkout's store when None, as `snapshot_exec.write_spec` writes it; `now`, for the tests, fixes the time the empty store is stamped. Raises `Refused` with the binary's refusal, nothing written, and `PartlyWritten` with its message when a step after the take's install failed. A binary that does not build, or fails its first run, raises `Refused`, nothing having run. One that ends without its answer, by a stop before the take's install (exit 3), a crash or SIGKILL, is judged by what is on disk against what was there before it (`accept_written`): nothing written raises `Refused`, everything written returns that judgment, and part of it raises `PartlyWritten` naming what is written. A Ctrl-C to this process, which reaches the binary beside it, is waited out as `snapshot_exec.run` waits for a binary that finishes after its commit, and `Interrupted` is raised with the state on disk."""
    places = dict(store=store, home=home, pointer=pointer)
    with tempfile.TemporaryDirectory(prefix="accept-apply-spec-") as scratch:
        try:
            spec_path = snapshot_exec.write_spec(spec, Path(repo_root), Path(scratch) / "spec.json")
        except snapshot_exec.Refused as refusal:
            raise Refused(str(refusal)) from None
        take = {
            "spec": str(spec_path),
            "source": snapshot._relative(Path(tables), Path(repo_root)),
            "python": platform.python_version(),
        }
        request = accept_request(
            "apply",
            store=store,
            corpus=corpus,
            tables=tables,
            home=home,
            pointer=pointer,
            retake=retake,
            swept=swept,
            checked=checked,
            take=take,
        )
        try:
            sweep_binary.ensure_built()
        except (sweep_binary.SweepBuildError, sweep_binary.SweepRunError) as error:
            said = "; ".join(line.strip() for line in str(error).splitlines() if line.strip())
            raise Refused(f"the sweep binary failed, and {home} is as it was: {said}") from None
        try:
            stamp = read_corpus(corpus).get("generated_at")
        except Refused:
            stamp = None
        before = held_now(**places)

        def judged(cause: str) -> Written:
            return accept_written(
                before, held_now(**places), stamp=stamp, retake=retake, cause=cause, **places
            )

        try:
            ran = snapshot_exec.run(
                ["accept-apply", "-", *([f"--now={now}"] if now else [])],
                json.dumps(request).encode(),
                lifeline=True,
                say=_say_to(say),
            )
            found = snapshot_exec.answer(
                ran.stdout,
                "accept-apply",
                frozenset({"format", "state", "digest", "message"}),
                ACCEPT_APPLY_FORMAT,
            )
        except snapshot_exec.Refused as refusal:
            raise Refused(str(refusal)) from None
        except sweep_binary.SweepRunError as error:
            return _whole(judged(f"the sweep binary ended without its answer: {_cause_of(error)}"))
        except KeyboardInterrupt:
            raise Interrupted(judged("interrupted")) from None
    if found["state"] == "accepted" and isinstance(found["digest"], str):
        return Written("all", found["digest"], "")
    if found["state"] == "partly-written" and isinstance(found["message"], str):
        raise PartlyWritten(found["message"])
    return _whole(judged("the sweep binary answered in another form than its own"))


def _whole(written: Written) -> Written:
    """An accept judged whole, or the refusal or partial write a judgment of less is."""
    if written.state == "none":
        raise Refused(written.message)
    if written.state == "part":
        raise PartlyWritten(written.message)
    assert written.digest is not None
    return written


def run(
    *,
    store: Path,
    corpus: Path,
    tables: Path,
    home: Path,
    pointer: Path,
    apply: bool = False,
    retake: bool = False,
    readiness: Callable[[], tuple[dict, bool]] | None = None,
    stamped: Callable[[Path], bool] = tables_current,
    settled: Callable[[Path], str | None] = unsettled,
    tell: Callable[[Path, str], bool] = tell_open_tabs,
    sweep: Callable[..., Outcome] | None = None,
    spec=None,
) -> int:
    """Run the accept of the corpus at `corpus` into `home` and `pointer` from the build in `tables`, clearing `store`: the dry run, or with `apply` the accept. `readiness` is `make verdict-ready`'s answer without the server row, `stamped` whether the build's tables carry the sources' stamp and `settled` why it is no green build of them (the retake's checks), `tell` tells the open review tabs to reload onto the emptied store (`tell_open_tabs`), `sweep(run=…)` is the accept's sweep (`default_sweep`), which returns an `accept_sweep.Outcome` and with `run=False` only reads the record for the current inputs, and `spec` is the spec the take reads, this checkout's store when None. The store's reading and the section that holds its lock run in the sweep binary (`accept_plan`, `accept_apply`). A Ctrl-C during `--apply` ends it with exit status 130 and a line saying what is written."""
    if sweep is None:
        sweep = functools.partial(default_sweep, store=store, tables=tables, home=home)
    if readiness is None:
        from engine.tools import verdict_ready

        readiness = functools.partial(
            verdict_ready.readiness,
            with_server=False,
            repo_root=store.parent,
            review_dir=corpus,
            build_out=tables,
            autosave_path=store,
        )
    refusals: list[str] = []
    try:
        manifest = read_corpus(corpus)
    except Refused as refused:
        print(f"ERROR: {refused}. Nothing was written.")
        return 1
    stamp = manifest.get("generated_at")
    checked = None
    # Counted now, since once the accept is written no value differs from the accepted build's. A count that cannot be made is not worth a line here: the checklist gives why.
    kerned = kern_changes.standing(store.parent, tables, home)
    if kerned.waiting:
        print(
            f"NOTE: {kern_changes.standing_text(kerned)}; the accept takes them as they are, and does not wait for them. They are at {kern_changes.CHANGES_URL}"
        )
    if retake:
        # The checks wait for a run that is writing the build, whose half-written files they would refuse. The lock is let go before the pass lock is taken, so the take compares the build with these marks again.
        with snapshot.reading(tables):
            checked = build_marks(tables)
            if not stamped(tables):
                refusals.append(
                    f"{tables}'s tables do not carry the stamp the sources on disk give, so a snapshot of them is not of this tree's build; run `uv run python -m engine.pipeline.run_build` or `make artifact-cycle`"
                )
            else:
                refusal = settled(tables)
                if refusal is not None:
                    refusals.append(f"a snapshot would take the files of no one green build: {refusal}")
    else:
        refusal = store_guards.readiness_refusal(
            *readiness(), "the corpus may not show the build the accept would take"
        )
        if refusal is not None:
            refusals.append(refusal)
        else:
            mismatch = match_refusal(manifest, tables)
            if mismatch is not None:
                refusals.append(mismatch)
    named: snapshot.Current | None = None
    try:
        named = snapshot.read_current(home)
    except snapshot.SnapshotError as error:
        refusals.append(str(error))
    swept: Outcome | None = None
    if not apply:
        unbuilt = None
        unread = "is stale"
        try:
            with sweep_binary.spawn_held(sweep_binary.BUSY_WAIT_SECONDS):
                sweep_binary.require_current()
        except sweep_binary.SweepStaleError as error:
            unbuilt = str(error)
        except sweep_binary.SweepBusyError:
            unbuilt = f"a build of the sweep binary holds {sweep_binary.LOCK_PATH}; wait for the sweep binary's build to end"
            unread = "is being built"
        if unbuilt is None:
            sweep_binary.adopt_parent_build()
        if holder(store_guards.pass_lock_path_for(store)) is not None:
            refusals.append(store_guards.pass_refusal(store))
        if not retake and named is not None and unbuilt is None:
            swept, refusal = _dry_sweep(sweep, store, corpus, tables, manifest, blocked=bool(refusals))
            if refusal is not None:
                refusals.append(refusal)
        planned = {"refusal": None, "span": None, "lines": []}
        if unbuilt is None:
            try:
                planned = accept_plan(
                    store=store,
                    corpus=corpus,
                    tables=tables,
                    home=home,
                    pointer=pointer,
                    retake=retake,
                    swept=swept,
                )
            except (snapshot_exec.Refused, sweep_binary.SweepBuildError, sweep_binary.SweepRunError) as error:
                print(f"ERROR: the sweep binary failed: {error}. Nothing was written.")
                return 1
        if planned["refusal"] is not None:
            refusals.append(planned["refusal"])
        if retake and planned["span"] is not None:
            print(planned["span"])
        print("--apply would:")
        for line in planned["lines"]:
            print(f"  {line}")
        if unbuilt is not None:
            print(
                f"  (not listed: the dry run builds nothing, and the sweep binary that reads the store and plans the writes {unread})"
            )
        for refusal in refusals:
            print(f"ERROR: --apply would refuse: {refusal}.")
        if unbuilt is not None:
            print(
                f"ERROR: the dry run cannot read the store or list the writes: {unbuilt}; a dry run builds nothing."
            )
        wrote = swept is not None and swept.swept
        print(
            "dry run: nothing written"
            + (
                f" but the accept sweep's record, {swept.path}, which the corpus build reads"
                if swept is not None and wrote
                else ""
            )
            + "; `make review-accept ARGS=--apply` writes the accept"
        )
        return 1 if refusals or unbuilt is not None else 0
    try:
        if refusals:
            raise Refused(refusals[0])
        if not isinstance(stamp, str):
            raise Refused(f"the corpus {corpus} names no generated_at")
        with store_guards.pass_lock(store):
            if not retake:
                from engine.review import accept_sweep

                try:
                    swept = sweep()
                except accept_sweep.SweepError as error:
                    raise Refused(str(error)) from None
                # The pass lock keeps a pass out, not a build run by itself, and the sweep takes minutes; a pass may also have landed a corpus before the lock was taken.
                manifest = read_corpus(corpus)
                refusal = match_refusal(manifest, tables) or accept_sweep.refusal(manifest, swept)
                if refusal is not None:
                    raise Refused(refusal)
            # No run replaces a file of the build while the take reads it; the binary compares the build with the one checked above once more.
            with snapshot.reading(tables):
                written = accept_apply(
                    spec=spec,
                    store=store,
                    corpus=corpus,
                    tables=tables,
                    home=home,
                    pointer=pointer,
                    retake=retake,
                    swept=swept,
                    checked=checked,
                )
    except LockBusy:
        message = store_guards.pass_refusal(store)
    except PartlyWritten as written:
        print(f"ERROR: {written}.")
        return 1
    except Refused as refused:
        message = str(refused)
    except Interrupted as stopped:
        written = stopped.written
        if written.state == "none":
            print(f"ERROR: {written.message}. Nothing was written" + _record_clause(swept) + ".")
            return 130
        print(f"ERROR: {written.message}.")
        if written.state == "all" and written.digest is not None:
            try:
                told = tell(store, written.digest[:12])
            except KeyboardInterrupt:
                told = False
            print(
                "the open review tabs reload onto it"
                if told
                else "no open review tab is told to reload onto it: this checkout's review server does not listen, or did not take it"
            )
            print(_NEXT_LINE.format(pointer=pointer.name))
        return 130
    except KeyboardInterrupt:
        print(
            "ERROR: interrupted before the accept's section. Nothing was written"
            + _record_clause(swept)
            + "."
        )
        return 130
    else:
        digest = written.digest
        assert digest is not None
        if written.message:
            print(written.message + ".")
        try:
            told = tell(store, digest[:12])
            print(
                f"accepted: the snapshot {digest[:12]} is current and {pointer.name} names it; {store.name} is "
                + ("emptied, and a save has reached it since" if written.saved_since else "empty")
                + ("; the open review tabs reload onto it" if told else "")
            )
            print(_NEXT_LINE.format(pointer=pointer.name))
        except KeyboardInterrupt:
            print(
                f"ERROR: interrupted after the accept was written whole: the snapshot {digest[:12]} is current and "
                f"{pointer.name} names it; {store.name} is empty; the open review tabs may not be told to reload onto it."
            )
            print(_NEXT_LINE.format(pointer=pointer.name))
            return 130
        return 0
    print(f"ERROR: {message}. Nothing was written" + _record_clause(swept) + ".")
    return 1


def _record_clause(swept: Outcome | None) -> str:
    """The clause a line that says nothing was written adds for the accept sweep's record, when this run wrote it."""
    return f" but the accept sweep's record, {swept.path}" if swept is not None and swept.swept else ""


def _dry_sweep(
    sweep: Callable[..., Outcome],
    store: Path,
    corpus: Path,
    tables: Path,
    manifest: Mapping,
    *,
    blocked: bool,
) -> tuple[Outcome | None, str | None]:
    """The dry run's sweep: with the refusals so far `blocked`, only the record that answers for the current inputs, else the sweep itself, holding the pass lock, so no pass starts while it runs, after which the corpus is read and matched with the build again, as `--apply` does; then the refusal the match or the record makes, if any (`match_refusal`, `accept_sweep.refusal`). Returns the sweep's outcome, None when no record answers, and the refusal."""
    from engine.review import accept_sweep

    swept: Outcome | None = None
    moved: str | None = None
    try:
        if blocked:
            swept = sweep(run=False)
        else:
            with store_guards.pass_lock(store):
                swept = sweep()
                manifest = read_corpus(corpus)
                moved = match_refusal(manifest, tables)
    except Refused as refused:
        return None, str(refused)
    except LockBusy:
        return None, store_guards.pass_refusal(store)
    except accept_sweep.SweepError as error:
        return None, str(error)
    if swept is not None and swept.record is None:
        swept = None
    return swept, moved or accept_sweep.refusal(manifest, swept)


# --- the remake ------------------------------------------------------------------------


def export_tree(revision: str, target: Path, repo_root: Path = ROOT) -> None:
    """Write the tree `revision` names into `target` with `git archive`, which leaves out `.git` and every ignored file."""
    target.mkdir(parents=True)
    archive = subprocess.Popen(
        ["git", "archive", "--format=tar", revision], cwd=repo_root, stdout=subprocess.PIPE
    )
    try:
        subprocess.run(["tar", "-x", "-f", "-", "-C", str(target)], stdin=archive.stdout, check=True)
    finally:
        assert archive.stdout is not None
        archive.stdout.close()
        status = archive.wait()
    if status != 0:
        raise Refused(f"`git archive {revision}` exited {status}")


def remake_environment(repo_root: Path = ROOT) -> dict[str, str]:
    """The environment the remake's children run with: this one without the virtual environment `uv run` names for this checkout, so the tree's `uv run` makes its own, and without the run id and the counts file of a cycle pass that runs the remake (`cycle_timings.CYCLE_RUN_ENV`, `cycle_timings.OUTPUT_COUNTS_ENV`), so the tree's build runs as it runs under a remake started by hand and adds nothing to the pass's counts file, with `UV_PYTHON` at the version of the Python this process runs under, so the tree's environment is made with it, and `UV_CACHE_DIR` at this checkout's uv cache unless it names one already."""
    environment = {
        key: value
        for key, value in os.environ.items()
        if key not in ("VIRTUAL_ENV", "UV_PROJECT_ENVIRONMENT", CYCLE_RUN_ENV, OUTPUT_COUNTS_ENV)
    }
    environment["UV_PYTHON"] = platform.python_version()
    environment.setdefault("UV_CACHE_DIR", str(Path(repo_root) / ".uv-cache"))
    return environment


def build_in_tree(
    tree: Path, out: Path, scratch_home: Path, environment: Mapping[str, str], *, repo_root: Path = ROOT
) -> None:
    """Run the exported tree's own build and snapshot: its `engine.review.accept build` into `out`, then its `engine.review.snapshot take` of `out` into `scratch_home`, each with `uv run` in the tree, its output on this terminal, after the HarfBuzz source the tree's sweep binary is built from is copied into the tree from `repo_root`'s when the two pin the same one (`harfbuzz_source.seed_source`), so the tree builds without the network as long as `uv.lock`'s uharfbuzz is the one this checkout pins."""
    try:
        harfbuzz_source.seed_source(tree, repo_root)
    except harfbuzz_source.HarfBuzzSourceError as error:
        raise Refused(
            f"the HarfBuzz source the tree's sweep binary is built from is not at hand: {error}"
        ) from None
    for argv in (
        ["uv", "run", "python", "-m", "engine.review.accept", "build", "--out", str(out)],
        [
            "uv",
            "run",
            "python",
            "-m",
            "engine.review.snapshot",
            "take",
            "--tables",
            str(out),
            "--home",
            str(scratch_home),
        ],
    ):
        print(f"remake: {' '.join(argv[3:])}", flush=True)
        finished = subprocess.run(argv, cwd=tree, env=dict(environment), stdin=subprocess.DEVNULL)
        if finished.returncode != 0:
            raise Refused(f"`{' '.join(argv)}` in {tree} exited {finished.returncode}")


def _python_clause(pointer: Mapping, remade: snapshot.Snapshot, environment: Mapping[str, str]) -> str:
    """The clause the remake's refusal adds when the Python that took the accepted snapshot, which the pointer records, is not the one that took the remade snapshot: the version the remade snapshot's record holds, or, from a tree whose snapshot records none, `UV_PYTHON`, the one the remake had the tree's environment made with. Empty when the two are the same or either is unknown."""
    taken = pointer.get("python")
    remade_under = remade.python or environment.get("UV_PYTHON")
    if not isinstance(taken, str) or not remade_under or taken == remade_under:
        return ""
    return (
        f"; Python {taken} took the accepted snapshot and Python {remade_under} the remade one, and the tables' "
        "stamp hashes the pipeline's code as the AST dump of the Python that builds it, which differs between minor "
        "versions"
    )


def remake(
    *,
    revision: str | None = None,
    home: Path = snapshot.DEFAULT_HOME,
    work: Path = REMAKE_WORK,
    store: Path = ROOT / AUTOSAVE_NAME,
    repo_root: Path = ROOT,
    export: Callable[[str, Path], None] | None = None,
    build: Callable[[Path, Path, Path], None] | None = None,
    pass_held: bool = False,
    live: Path | None = None,
) -> int:
    """Install the snapshot the pointer at `revision` names (the module docstring). `pass_held` says the caller holds the pass lock, as a cycle pass that runs the remake does (`artifact_cycle.install_accepted_snapshot`), so the remake does not take it. `export(revision, tree)` writes the tree and `build(tree, out, scratch_home)` builds and snapshots it; both default to the real ones. The pass lock is the one beside `store`. `live` is the build whose windows parts `out` starts from (`link_windows`), by default `repo_root`'s engine/out/build; when they are linked, the remade snapshot's windows rows must give the table digest its record holds (`windows_refusal`) before it is installed, and a snapshot that misses the pointer's digest or fails that check is built once more into an empty directory and held to both (`_linked_refusal`). So is one whose build over the links fails, as it does when `revision`'s programs do not read a part this checkout's programs wrote. What can refuse the install without the build is checked before the export: a `current` under `home` that names nothing (`snapshot.read_current`), a `work` on another file system than `home`, and this checkout's sweep binary, which loads and installs the remade snapshot, failing to build."""
    started = time.perf_counter()
    tally = write_meter.Tally()
    worked = locked = False
    try:
        revision = revision or snapshot.last_pointer_commit(repo_root)
        if revision is None:
            raise Refused(
                f"no commit has changed {snapshot.POINTER_RELATIVE}, so no build remakes a snapshot; take one with {RETAKE_REMEDY}"
            )
        try:
            pointer = snapshot.pointer_at(revision, repo_root)
        except snapshot.SnapshotError as error:
            raise Refused(f"{error}; take a snapshot with {RETAKE_REMEDY}") from None
        digest = str(pointer["digest"])
        if pointer.get("snapshot_format") != snapshot.SNAPSHOT_FORMAT:
            raise Refused(
                f"{revision}'s pointer names an {pointer.get('snapshot_format')!r} snapshot, and this checkout reads only "
                f"{snapshot.SNAPSHOT_FORMAT}; take one with {RETAKE_REMEDY}"
            )
        try:
            named = snapshot.read_current(home)
        except snapshot.SnapshotError as error:
            raise Refused(str(error)) from None
        if named.dangling:
            print(
                f"remake: the current snapshot under {home}, {named.name}, is gone, so the install deletes no other snapshot",
                flush=True,
            )
        found = snapshot.find(home, digest)
        if found is not None:
            try:
                snapshot.make_current(found, home)
            except snapshot.SnapshotError as error:
                raise Refused(f"{found.directory} is not made current: {error}") from None
            print(
                f"remake: {home} already holds {digest[:12]}, the snapshot {revision[:12]}'s pointer names; it is current"
            )
            record_remake(None, worked=False)
            return 0
        if (apart := _apart(work, home)) is not None:
            raise Refused(apart)
        worked = True
        sweep_binary.ensure_built()
        with contextlib.nullcontext() if pass_held else store_guards.pass_lock(store):
            shutil.rmtree(work, ignore_errors=True)
            tree, out, scratch_home = work / "tree", work / "out", work / "home"
            print(f"remake: exporting {revision[:12]} into {tree}", flush=True)
            (export or functools.partial(export_tree, repo_root=repo_root))(revision, tree)
            live = Path(repo_root) / "engine" / "out" / "build" if live is None else live
            unlinked = link_windows(live, out)
            if unlinked is None:
                print(f"remake: {out} starts from hard links to the windows parts of {live}", flush=True)
            else:
                print(
                    f"remake: {out} does not start from the windows parts of {live}, since {unlinked}",
                    flush=True,
                )
            environment = remake_environment(repo_root)
            builder = build or functools.partial(build_in_tree, environment=environment)
            remade = None
            linked_fault = again = ""
            try:
                remade = _build_remade(builder, tree, out, scratch_home, revision)
            except Refused as refused:
                if unlinked is not None:
                    raise
                linked_fault = f"failed: {refused}"
            else:
                if unlinked is None and (why := _linked_refusal(remade, digest, work, live)) is not None:
                    linked_fault = f"gives the snapshot {remade.digest[:12]}, {why}"
            if remade is None or linked_fault:
                out, scratch_home = work / "unlinked" / "out", work / "unlinked" / "home"
                print(
                    f"remake: the build of {revision[:12]} over the windows parts of {live} {linked_fault}, "
                    f"so it builds once more into an empty directory, {out}",
                    flush=True,
                )
                again = (
                    f" into an empty directory, after the build over the windows parts of {live} "
                    f"{'failed' if remade is None else 'was refused'},"
                )
                try:
                    remade = _build_remade(builder, tree, out, scratch_home, revision)
                except Refused as refused:
                    raise Refused(f"the build of {revision[:12]}{again} failed: {refused}") from None
                if remade.digest == digest and (why := windows_refusal(remade, work)) is not None:
                    raise Refused(
                        f"the build of {revision[:12]}{again} gives the snapshot {digest[:12]}, but {why} "
                        f"({work} is left for inspection)"
                    )
            if remade.digest != digest:
                raise Refused(
                    f"the build of {revision[:12]}{again} gives the snapshot {remade.digest[:12]}, not {digest[:12]}, the one its "
                    f"pointer names, so that commit does not remake it{_python_clause(pointer, remade, environment)} "
                    f"({work} is left for inspection); take one with {RETAKE_REMEDY}"
                )
            try:
                installed = snapshot.install(remade.directory, home)
            except snapshot.SnapshotError as error:
                raise Refused(
                    f"the snapshot the build of {revision[:12]}{again} took does not install under {home}: {error} ({work} is left for inspection)"
                ) from None
            except (sweep_binary.SweepBuildError, sweep_binary.SweepRunError) as error:
                if _installed(home, digest):
                    shutil.rmtree(work, ignore_errors=True)
                    print(
                        f"remake: the sweep binary failed after it installed {digest[:12]}, the snapshot {revision[:12]}'s pointer names, "
                        f"which is current under {home} ({error})"
                    )
                    record_remake(None, worked=True, started=started, tally=tally)
                    return 0
                raise Refused(
                    f"the sweep binary failed, and {home} is as it was: {error} ({work} is left for inspection)"
                ) from None
            shutil.rmtree(work, ignore_errors=True)
        print(
            f"remake: installed {installed.digest[:12]}, the snapshot {revision[:12]}'s pointer names, as current under "
            f"{home} in {time.perf_counter() - started:.0f}s"
        )
        record_remake(None, worked=True, started=started, tally=tally)
        return 0
    except LockBusy:
        message = store_guards.pass_refusal(store)
        locked = True
    except Refused as refused:
        message = str(refused)
    except snapshot.SnapshotError as error:
        message = str(error)
    except (sweep_binary.SweepBuildError, sweep_binary.SweepRunError) as error:
        message = f"the sweep binary failed: {error}"
        worked = True
    print(f"ERROR: {message}.")
    record_remake(f"{REMAKE_CHECK}: {message}", worked=worked, refused=locked, started=started, tally=tally)
    return 1


def _build_remade(
    build: Callable[[Path, Path, Path], None], tree: Path, out: Path, scratch_home: Path, revision: str
) -> snapshot.Snapshot:
    """Run the remake's `build(tree, out, scratch_home)` and load the snapshot it took into `scratch_home`; a build that took none, or whose snapshot does not read, raises `Refused`."""
    build(tree, out, scratch_home)
    directory = snapshot.current(scratch_home)
    if directory is None:
        raise Refused(f"the build of {revision[:12]} took no snapshot into {scratch_home}")
    try:
        return snapshot.load(directory)
    except snapshot.SnapshotError as error:
        raise Refused(f"the snapshot the build of {revision[:12]} took does not read here: {error}") from None


def _linked_refusal(remade: snapshot.Snapshot, digest: str, work: Path, live: Path) -> str | None:
    """Why the remake builds once more into an empty directory after the snapshot `remade`, built over links to the windows parts of the build in `live` (`link_windows`): its digest is not `digest`, or its windows rows do not give the table digest its record holds (`windows_refusal`), which it follows, when `live`'s own head file and parts are not the ones its head records, with why they are not (`live_windows_mismatch`). None when neither refuses it."""
    if remade.digest != digest:
        return f"not {digest[:12]}, the one its pointer names"
    if (why := windows_refusal(remade, work)) is None:
        return None
    if (mismatch := live_windows_mismatch(live)) is not None:
        why += f", and the windows parts of {live} do not match their own head: {mismatch}"
    return f"but {why}"


def live_windows_mismatch(live: Path) -> str | None:
    """Why the head file and parts of the build in `live` are not the ones its windows head records, each by its size and sha256 (`table.read_head_line`, `row_delta.open_parts`), read holding the lock on `live` as one of its readers (`snapshot.reading`). A missing part is a mismatch. None when they match, when the head does not read, and when a read fails with an OS error, as it does for a missing head file, or the head file does not decompress, none of which says whether they match."""
    from engine.pipeline import row_delta, table

    try:
        with snapshot.reading(live):
            try:
                head = table.windows_head(live)
            except ValueError:
                return None
            try:
                table.read_head_line(live)
                row_delta.open_parts(live, head, sha256=True).close()
            except ValueError as error:
                return str(error)
    except OSError, EOFError, zlib.error:
        return None
    return None


def record_remake(
    failure: str | None,
    *,
    worked: bool,
    refused: bool = False,
    started: float | None = None,
    tally: write_meter.Tally | None = None,
) -> None:
    """Record one remake as a kind:"check" line under `REMAKE_CHECK` in the cycle-timings journal (`cycle_timings.record_check`), whether `make review-snapshot-remake` ran it or a pass ran it (`artifact_cycle.install_accepted_snapshot`): a pass that runs it before it plans runs it before its own timings begin, so its seconds and writes are on this line and in neither the pass's run line nor its write class, and one that runs it after its run_build runs it outside any step of its timings, so they are in the pass's run line too, and that pass has no write class (`cycle_timings.CycleTimings.unclass_writes`). `worked` says the remake passed every refusal that needs no build and reached its own build check of the sweep binary (`sweep_binary.ensure_built`), or that the sweep binary failed wherever it ran, loading the snapshot the home holds (`snapshot.find`) or making it current included. A remake that found the snapshot in the home and made it current is skipped, with no seconds, peak RSS or writes, as a check that did not run is, even when loading the snapshot built the sweep binary first. Any other is green when it installed the snapshot and red with `failure` otherwise, with its seconds since `started`; a red one has the status `REFUSED_STATUS`, whose seconds `make cycle-timings --by-step` leaves out, when it refused before it worked or found the pass lock held (`refused`), and `FAILED` otherwise. One that worked also has the larger of this process's peak RSS and the largest peak among the children it reaped (`peak_rss.process_peak_rss_bytes`), which under a pass covers the children the pass reaped before the remake too, and what this process and the children it reaped wrote since `tally` began (`write_meter.Tally`). A remake that builds twice, once over the live windows parts and once into an empty directory (`remake`), records one line, whose seconds and writes cover both builds and whose failure says it was the second when the second build fails or its checks or `snapshot.install` refuse its snapshot. A remake stopped by a signal or by an exception it does not catch records nothing. Nothing here raises (`record_check`)."""
    if failure is None and not worked:
        result = CheckResult(
            check=REMAKE_CHECK, outcome="skipped", status="skipped", failures=[], failed_ids=[]
        )
        record_check(result)
        return
    result = CheckResult(
        check=REMAKE_CHECK,
        outcome="green" if failure is None else "red",
        status="green" if failure is None else "FAILED" if worked and not refused else REFUSED_STATUS,
        failures=[] if failure is None else [failure],
        failed_ids=[],
    )
    record_check(
        result,
        elapsed_s=None if started is None else time.perf_counter() - started,
        peak_rss_bytes=peak_rss.process_peak_rss_bytes() if worked else None,
        written=tally.figure() if worked and tally is not None else None,
    )


def _apart(work: Path, home: Path) -> str | None:
    """The remake's refusal when `work`, where the tree's build takes its snapshot, and `home`, which the install moves it into by one rename, are on different file systems, judged by their nearest directories that exist (`_device`); None when they share one."""
    if _device(work) == _device(home):
        return None
    return f"{work} and {home} are on different file systems, and the install moves the remade snapshot into {home} by one rename; put the two on one"


def _device(path: Path) -> int:
    """The file system of `path`'s nearest directory that exists."""
    path = path.absolute()
    while not path.exists():
        path = path.parent
    return path.stat().st_dev


def link_windows(live: Path, out: Path) -> str | None:
    """Make `out`, where the remake's tree builds, start from the windows rows of the build in `live`: hard-link the table's windows head, the head file its stamps name and every part it lists into `out`, holding the lock on `live` as one of its readers (`snapshot.reading`). The tree's windows writer then checks each part's size and sha256 against the head and writes a segment of only the rows that differ, and no part when none differ, where a build into an empty directory writes the whole payload as a base; a writer whose fold is due, or that cannot read the head or finds a part that is not the one the head records, writes a base. Every writer of the parts makes each file under a staging name and renames it into place, and deletes only parts no head lists, so no build in `out` writes into `live`'s files. Returns None once they are linked, and otherwise why not, leaving no `out` it made: `live` holds no build, `out` exists already, `out` is on another file system than `live`, `live`'s head or head file does not read (`table.read_head_line`), or a link fails."""
    from engine.pipeline import table

    if not live.is_dir():
        return f"{live} holds no build"
    if out.exists() or out.is_symlink():
        return f"{out} exists already"
    if _device(out) != _device(live):
        return f"{out} and {live} are on different file systems"
    try:
        with snapshot.reading(live):
            head, _line = table.read_head_line(live)
            names = [
                table.windows_head_path(live).name,
                head.stamps[table.HEAD_FILE_STAMP]["name"],
                *(part.name for part in head.parts),
            ]
            out.mkdir(parents=True)
            for name in names:
                os.link(live / name, out / name)
    except (OSError, ValueError) as error:
        shutil.rmtree(out, ignore_errors=True)
        return f"the windows parts of {live} are not linked: {error}"
    return None


def install_built(
    digest: str,
    *,
    tables: Path = snapshot.BUILD_DIR,
    home: Path = snapshot.DEFAULT_HOME,
    work: Path = BUILT_WORK,
    spec=None,
    repo_root: Path = ROOT,
) -> str | None:
    """Install the snapshot of the build in `tables` as the current one under `home` when it is the snapshot with `digest`, for a cycle pass that holds the pass lock and lacks the accepted snapshot (`artifact_cycle.install_accepted_snapshot`), in place of the remake, which builds the same snapshot again in an exported tree. Returns None once that snapshot is installed and current, and otherwise why it is not, for the caller to remake it. In order: `home` must not hold a directory under the digest's name (`held_refusal`), since the install would keep that directory and delete the one this checks; `work` must share a file system with `home`, since the install moves the snapshot in by one rename (`_apart`); holding the lock on `tables` as one of its readers (`snapshot.reading`), the build must be one whose snapshot this takes (`built_refusal`), and a take of it into a scratch home under `work` must not refuse (`snapshot.take`, which refuses a build with a file missing or a windows part that is not the size its head records); the snapshot's digest must be `digest`; and its windows rows must give the table digest its record holds (`windows_refusal`). Only then does `snapshot.install` move it into `home`. A refusal leaves `home` as it was, but for the one `snapshot.install` names, a `current` that cannot be written once the snapshot is moved in. The snapshot's windows parts are hard links to the build's, as an accept's are. `spec` is the take's. `work` is deleted before and after. Each call that ends without an exception it does not catch appends a `snapshot-install` check line to the cycle-timings journal (`record_install`)."""
    started = time.perf_counter()
    tally = write_meter.Tally()
    why, took = _install_built(digest, tables=tables, home=home, work=work, spec=spec, repo_root=repo_root)
    record_install(why, took=took, started=started, tally=tally)
    return why


def _install_built(
    digest: str, *, tables: Path, home: Path, work: Path, spec, repo_root: Path
) -> tuple[str | None, bool]:
    """`install_built`'s steps: why the snapshot is not installed, None once it is, and whether a snapshot of `tables` was taken."""
    if (why := held_refusal(digest, home)) is not None or (why := _apart(work, home)) is not None:
        return why, False
    took = False
    shutil.rmtree(work, ignore_errors=True)
    try:
        work.mkdir(parents=True)
        with snapshot.reading(tables):
            if (why := built_refusal(tables)) is not None:
                return why, took
            took = True
            taken = snapshot.take(tables, work / "home", spec=spec, repo_root=repo_root)
        if taken.digest != digest:
            return f"the snapshot of {tables} is {taken.digest[:12]}, not {digest[:12]}", took
        if (why := windows_refusal(taken, work)) is not None:
            return why, took
        try:
            snapshot.install(taken.directory, home)
        except (sweep_binary.SweepBuildError, sweep_binary.SweepRunError) as error:
            if _installed(home, digest):
                print(f"the sweep binary failed after it installed {digest[:12]} under {home} ({error})")
                return None, took
            return f"the sweep binary failed, and {home} is as it was: {error}", took
        return None, took
    except snapshot.SnapshotError as error:
        return str(error), took
    except (sweep_binary.SweepBuildError, sweep_binary.SweepRunError) as error:
        return f"the sweep binary failed: {error}", took
    except OSError as error:
        return f"the snapshot of {tables} is not taken: {error}", took
    finally:
        shutil.rmtree(work, ignore_errors=True)


def held_refusal(digest: str, home: Path) -> str | None:
    """Why `install_built` leaves the snapshot with `digest` to the remake when `home` already holds a directory under its name, or None when it holds none. `snapshot.install` keeps such a directory when it loads, which checks each windows part by its size alone, and deletes the snapshot it was given, so the install would make current a directory whose rows nothing read; the remake makes it current with no build when it loads as that snapshot (`snapshot.find`), and otherwise builds the snapshot and installs it as `snapshot.install` says."""
    directory = home / digest[: snapshot.DIGEST_NAME_LENGTH]
    if directory.exists() or directory.is_symlink():
        return f"{home} already holds {directory.name}"
    return None


def record_install(
    failure: str | None,
    *,
    took: bool,
    started: float,
    tally: write_meter.Tally,
) -> None:
    """Record one `install_built` as a kind:"check" line under `INSTALL_CHECK` in the cycle-timings journal (`cycle_timings.record_check`), with no run, as the remake's line has none (`record_remake`). It is green when it installed the snapshot and red with `failure` otherwise, with its seconds since `started`; a red one has the status `REFUSED_STATUS`, whose seconds and writes `make cycle-timings` leaves out of `--by-step` and `--writes`, when it refused before it took a snapshot (`took`), and `FAILED` once it took one. One that took a snapshot also has the larger of this process's peak RSS and the largest peak among the children it reaped (`peak_rss.process_peak_rss_bytes`), which under a pass covers the children the pass reaped before the install too, and what this process and the children it reaped wrote since `tally` began (`write_meter.Tally`). Nothing here raises (`record_check`)."""
    result = CheckResult(
        check=INSTALL_CHECK,
        outcome="green" if failure is None else "red",
        status="green" if failure is None else "FAILED" if took else REFUSED_STATUS,
        failures=[] if failure is None else [f"{INSTALL_CHECK}: {failure}"],
        failed_ids=[],
    )
    record_check(
        result,
        elapsed_s=time.perf_counter() - started,
        peak_rss_bytes=peak_rss.process_peak_rss_bytes() if took else None,
        written=tally.figure() if took else None,
    )


def built_refusal(tables: Path) -> str | None:
    """Why `install_built` takes no snapshot of the build in `tables`, or None when it takes one: the build must be one green build of the sources on disk (`unsettled`) whose tables carry the stamp those sources give (`tables_current`), as a retake requires. A source that does not read, which leaves the question unanswered, is a refusal too."""
    try:
        if (why := unsettled(tables)) is not None:
            return why
        if not tables_current(tables):
            return f"the tables in {tables} do not carry the stamp the sources on disk give"
    except Exception as error:
        return f"whether {tables} is a green build of the sources on disk is not known: {error!r}"
    return None


def windows_refusal(taken: snapshot.Snapshot, work: Path) -> str | None:
    """Why the windows rows of the snapshot `taken` are not the table its record holds, or None when they are: the table digest recomputed from the parts on disk, each part's size and sha256 checked against the head (`table.materialized_table_digest`), with the snapshot's join table unpacked into `work`, must be the `table_digest` its record holds. The take and the load check each part by its size alone and the record's digest from the head, which holds the digest the kernel computed in memory, so this is what checks the rows themselves."""
    from engine.pipeline import table

    windows = taken.record.get("windows")
    entry = windows.get(table.TABLE) if isinstance(windows, dict) else None
    recorded = entry.get("table_digest") if isinstance(entry, dict) else None
    joins = table.joins_path(work)
    try:
        joins.write_bytes(gzip.decompress((taken.directory / f"{joins.name}.gz").read_bytes()))
        digest = table.materialized_table_digest(taken.windows, table.read_join_tsv(joins))
    except (OSError, ValueError, EOFError, zlib.error) as error:
        return f"the windows rows of {taken.directory} do not read: {error}"
    if digest != recorded:
        return f"the windows rows of {taken.directory} give the table digest {digest[:12]}, not {str(recorded)[:12]}, the one its record holds"
    return None


def _installed(home: Path, digest: str) -> bool:
    """Whether `current` under `home` names the snapshot with `digest` and its record says so, read without the binary."""
    try:
        named = snapshot.read_current(home)
    except snapshot.SnapshotError:
        return False
    if named.directory is None or named.name != digest[: snapshot.DIGEST_NAME_LENGTH]:
        return False
    try:
        record = json.loads((named.directory / snapshot.RECORD_NAME).read_text(encoding="utf-8"))
    except OSError, ValueError:
        return False
    return isinstance(record, dict) and record.get("digest") == digest


def build_sources(out: Path) -> None:
    """Build what a snapshot is taken from into `out` from this tree's sources, as a full run builds it: its table (`table_build_exec.write_tables`), stamped with `run_build.tables_inputs`, and what the glyph chain makes over it (`run_build._run_glyph_chain`), which writes Senior-Regular.otf and kern.tsv beside it. Both binaries are built first."""
    from engine.pipeline import run_build, table_build_exec
    from engine.pipeline.spec_load import load_default_spec

    out.mkdir(parents=True, exist_ok=True)
    inputs = run_build.tables_inputs()
    spec = load_default_spec()
    table_build_exec.write_tables(spec, out, inputs)
    run_build._run_glyph_chain(spec, out, None, inputs)


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == "build":
        parser = argparse.ArgumentParser(prog="engine.review.accept build", description=build_sources.__doc__)
        parser.add_argument("--out", type=Path, required=True, help="the directory to build into")
        args = parser.parse_args(argv[1:])
        build_sources(args.out.absolute())
        return 0
    if argv and argv[0] == "remake":
        parser = argparse.ArgumentParser(
            prog="engine.review.accept remake",
            description="Install the snapshot engine/review-snapshot.json names, from a build of the commit that last changed it.",
        )
        parser.add_argument(
            "--rev",
            help="the commit or tree whose pointer and sources to remake from (default: the last commit that changed the pointer)",
        )
        parser.add_argument(
            "--home",
            type=Path,
            default=snapshot.DEFAULT_HOME,
            help="where the snapshots live (default: %(default)s)",
        )
        args = parser.parse_args(argv[1:])
        return remake(revision=args.rev, home=args.home.absolute())
    parser = argparse.ArgumentParser(
        prog="engine.review.accept",
        description="Accept the table-diff corpus's changes: take a snapshot of engine/out/build, point engine/review-snapshot.json at it and empty the verdict store; without --apply, a dry run.",
    )
    parser.add_argument("--apply", action="store_true", help="write the accept")
    parser.add_argument(
        "--retake",
        action="store_true",
        help="skip the verdict, readiness and corpus refusals, for a snapshot-format bump or a snapshot no build remakes, and say what span is accepted unreviewed",
    )
    parser.add_argument(
        "--autosave",
        type=Path,
        default=ROOT / AUTOSAVE_NAME,
        help="the store to empty (default: %(default)s)",
    )
    parser.add_argument(
        "--corpus", type=Path, help="the served corpus (default: engine/out/review beside --autosave)"
    )
    parser.add_argument(
        "--tables",
        type=Path,
        default=snapshot.BUILD_DIR,
        help="the build to accept (default: %(default)s)",
    )
    parser.add_argument(
        "--home",
        type=Path,
        default=snapshot.DEFAULT_HOME,
        help="where the snapshots live (default: %(default)s)",
    )
    parser.add_argument(
        "--pointer",
        type=Path,
        default=snapshot.POINTER_PATH,
        help="the pointer to write (default: %(default)s)",
    )
    args = parser.parse_args(argv)
    store = args.autosave.absolute()
    try:
        status = run(
            store=store,
            corpus=(args.corpus or store.parent / "engine" / "out" / "review").absolute(),
            tables=args.tables.absolute(),
            home=args.home.absolute(),
            pointer=args.pointer.absolute(),
            apply=args.apply,
            retake=args.retake,
        )
    except KeyboardInterrupt:
        if not args.apply:
            raise
        print("ERROR: interrupted before the accept's section. Nothing was written.")
        return 130
    return status


if __name__ == "__main__":
    sys.exit(main())
