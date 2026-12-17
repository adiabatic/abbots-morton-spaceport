"""Run the review control plane's subcommands of the sweep binary where the Python in `engine/review` runs today: the land (`ams-sweep land`, `engine/sweep-rs/src/land.rs`) for `engine/review/landing.py`'s command line, which the artifact cycle spawns as a step of its own, the readiness check (`ams-sweep review-status`, `engine/sweep-rs/src/review_status.rs`) for `engine/review/status.py`'s `compute_status`, and the accept's store section (`ams-sweep accept-apply`, `engine/sweep-rs/src/accept_apply.rs`) for `engine/review/accept.py`'s `run`. Each function takes the arguments of the Python it stands beside and does what it does through the binary. No live path calls this module; the parity harness (`engine/tools/control_plane_parity.py`) runs it beside the Python.

The land runs as the cycle runs `python -m engine.review.landing`: a process of its own, given the same arguments (`land_argv`), its lines on stdout and its report under `--run-dir`. The binary must be built first (`sweep_binary.ensure_built`), which a pass whose corpus build was skipped has not done.

`accept_plan` and `accept_apply` run the accept's section that holds the verdict store's lock, and the dry run's reading of the store, in the binary (`ams-sweep accept-apply`, `engine/sweep-rs/src/accept_apply.rs`), and `accept_run` is `accept.run` with that section and that reading through them: its refusals before the section, the sweep, the pass lock, the reload it sends the open tabs and its last two lines are `accept.run`'s. The binary says the section's lines on stderr; a line of the take's (`snapshot: `) goes to stderr here, as `snapshot._warn` sends it, and every other to `say`, which prints it.

`compute_status` takes `status.compute_status`'s arguments and returns the same dict. It computes here what the crate takes from its caller (`status_request`): the table-diff components the sources give now, through the same `recompute_table_diff` (`status.table_diff_inputs` by default), only when the manifest records a fingerprint to compare them with, as `compute_status` calls it, and `None` when it raises; and what git says of the tracked pointer, only when the manifest's baseline names a digest. It takes no `autosave`: the crate reads the store from its file, which the review server writes before every reply, and a server whose file it refuses reads it as no store. With `build` unset it builds nothing and the binary must be current (`snapshot_exec.run`), as the server's `/status` must.
"""

from __future__ import annotations

import json
import platform
import subprocess
import sys
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from engine.review import accept, snapshot, snapshot_exec, status, verdict_store
from engine.review.store_lock import LockBusy, holder
from engine.tools import store_guards, sweep_binary

STATUS_REQUEST_FORMAT = "ams-review-status-request/1"
STATUS_ANSWER_FORMAT = "ams-review-status/1"
ACCEPT_REQUEST_FORMAT = "ams-accept-apply-request/1"
ACCEPT_PLAN_FORMAT = "ams-accept-plan/1"
ACCEPT_APPLY_FORMAT = "ams-accept-apply/1"


def land_argv(
    autosave: Path,
    run_dir: Path,
    corpus: Path,
    *,
    staged: Path | None = None,
    live: Path | None = None,
    keep_discard: bool = False,
    now: str | None = None,
) -> list[str]:
    """The command line of the land the cycle spawns in place of `python -m engine.review.landing` with the same arguments; `now` fixes the time every write stamps (`land.rs`'s `--now`), for the parity harness."""
    argv = [
        str(sweep_binary.BINARY),
        "land",
        "--autosave",
        str(autosave),
        "--run-dir",
        str(run_dir),
        "--corpus",
        str(corpus),
    ]
    if staged is not None or live is not None:
        argv += ["--staged", str(staged), "--live", str(live)]
        if keep_discard:
            argv.append("--keep-discard")
    if now is not None:
        argv.append(f"--now={now}")
    return argv


def land(
    autosave: Path,
    run_dir: Path,
    corpus: Path,
    *,
    staged: Path | None = None,
    live: Path | None = None,
    keep_discard: bool = False,
) -> subprocess.CompletedProcess[str]:
    """Run the land in the binary, built first, and return the finished process, its stdout and stderr as text: `landing.main` with the same arguments."""
    sweep_binary.ensure_built()
    return subprocess.run(
        land_argv(autosave, run_dir, corpus, staged=staged, live=live, keep_discard=keep_discard),
        capture_output=True,
        text=True,
        check=False,
    )


def git_facts(repo_root: Path) -> dict:
    """What git says of the tracked pointer under `repo_root`: the last commit that changed it (`snapshot.last_pointer_commit`) and the digest the pointer at that commit names (`snapshot.pointer_at`), each None when there is none or it does not read."""
    commit = snapshot.last_pointer_commit(Path(repo_root))
    digest = None
    if commit is not None:
        try:
            digest = snapshot.pointer_at(commit, Path(repo_root)).get("digest")
        except snapshot.SnapshotError:
            digest = None
    return {"commit": commit, "digest": digest if isinstance(digest, str) else None}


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


def accept_request(
    mode: str,
    *,
    store: Path,
    corpus: Path,
    tables: Path,
    home: Path,
    pointer: Path,
    retake: bool,
    swept,
    take: dict | None = None,
) -> dict:
    """The `ams-accept-apply-request/1` request for the accept's section (`mode` `apply`) or the dry run's reading (`plan`); `swept` is the accept's sweep's `accept_sweep.Outcome`, or None. Git is asked only for a retake, whose span line names the commit the old snapshot stands for."""
    return {
        "format": ACCEPT_REQUEST_FORMAT,
        "mode": mode,
        "store": str(store),
        "corpus": str(corpus),
        "tables": str(tables),
        "home": str(home),
        "pointer": str(pointer),
        "retake": retake,
        "git": git_facts(Path(store).parent) if retake else {"commit": None, "digest": None},
        "sweep": None if swept is None else {"path": str(swept.path), "record": swept.record},
        "take": take,
    }


def accept_plan(
    *, store: Path, corpus: Path, tables: Path, home: Path, pointer: Path, retake: bool, swept
) -> dict:
    """The dry run's reading of the store and its plan (`accept_request`'s arguments with no `take`): `{refusal, span, lines}`, as `accept-apply`'s plan answers."""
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
    ran = snapshot_exec.run(["accept-apply", "-"], json.dumps(request).encode(), lifeline=False)
    return snapshot_exec.answer(
        ran.stdout, "accept-apply", frozenset({"format", "refusal", "span", "lines"}), ACCEPT_PLAN_FORMAT
    )


def _say_to(say: Callable[[str], None]) -> Callable[[str], None]:
    def routed(line: str) -> None:
        if line.startswith("snapshot: "):
            print(line, file=sys.stderr, flush=True)
        else:
            say(line)

    return routed


KEPT_STORE = Path("var") / "keep" / "review-accept" / "store.json.gz"


@dataclass(frozen=True)
class Held:
    """What a checkout holds of an accept's writes (`held_now`): the snapshot directory `current` names, None for none or a `current` that does not read, and the bytes of the pointer, the store and the store the last accept kept (`KEPT_STORE` beside the store), None for no file."""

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

    return Held(named, read(pointer), read(store), read(Path(store).parent / KEPT_STORE))


@dataclass(frozen=True)
class Written:
    """What an accept that ended without its answer wrote, read from disk against what was there before it (`accept_written`): `state` is `none`, `all` or `part`; `digest` the snapshot the pointer names when this accept wrote it; `message` what is written, and for a partial write what to run."""

    state: str
    digest: str | None
    message: str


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
        document = verdict_store.parse_autosave_payload(raw)
    except ValueError:
        return False
    return (
        document is not None
        and document["manifest_generated_at"] == stamp
        and document["verdicts"] == []
        and not document.get("cleared")
    )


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
    """What an accept wrote, judged by what each of its writes is now, never by whether a file merely differs from before nor from `current` alone. The snapshot counts as installed when `current` moved to it, or when the pointer changed and names the snapshot `current` names; the pointer as written when its content changed to name that snapshot; the store as emptied when it reads as the empty store this accept writes for the corpus stamped `stamp` and the copy the accept keeps of it changed or the store did. The accept is whole when the store is emptied and the pointer names the snapshot `current` names, which an accept of the snapshot already accepted leaves with neither of them changed. A store that changed otherwise was changed by another writer, the review server's save, and is said to be. Nothing this accept writes having happened is `none`, whose message says nothing is written and advises nothing. `cause` says why the answer is missing."""
    store_name = Path(store).name
    pointer_name = Path(pointer).name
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
    emptied = (
        _empty_for(after.store, stamp)
        and after.kept is not None
        and (after.kept != before.kept or after.store != before.store)
    )
    if emptied:
        store_said = f"{store_name} is emptied, kept as found at {Path(store).parent / KEPT_STORE}"
    elif after.store == before.store:
        store_said = f"{store_name} is as found"
    else:
        store_said = f"{store_name} was changed by another writer meanwhile, not by the accept"
    if installed is None and not pointed and not emptied:
        if after.store == before.store:
            message = f"{cause}, and nothing is written: {home}, {pointer_name} and {store_name} are as the accept found them"
        else:
            message = f"{cause}, and the accept wrote nothing: {home} and {pointer_name} are as it found them; {store_said}"
        return Written("none", None, message)
    if emptied and names_current:
        return Written("all", after_digest, f"{cause} after it wrote the whole accept")
    snapshot_said = (
        f"the snapshot {installed} is current under {home}"
        if installed is not None
        else f"no snapshot is newly current under {home}"
    )
    if not pointed and installed is not None:
        if retake:
            recovery = (
                "`make review-accept ARGS='--apply --retake'` again keeps that snapshot and writes the rest"
            )
        else:
            accepted = (
                f"the accepted snapshot {before.current}" if before.current else "the accepted snapshot"
            )
            recovery = (
                f"`make review-snapshot-remake` makes {accepted} current again, keeping {installed} beside it, and "
                f"`make review-accept ARGS=--apply` then keeps {installed} and writes the rest"
            )
    elif pointed and not emptied:
        recovery = f"`make review-accept ARGS='--apply --retake'` keeps {store_name} as found and empties it"
    else:
        recovery = "look at the home, the pointer and the store before running the accept again"
    message = (
        f"{cause} after it wrote part of the accept: {snapshot_said}; "
        f"{pointer_name} {'names it' if pointed else 'is not written'}; {store_said}; {recovery}"
    )
    return Written("part", after_digest if pointed else None, message)


def accept_apply(
    *,
    spec=None,
    repo_root: Path = snapshot.REPO_ROOT,
    configs: Sequence[str] = snapshot.SETTLED_CONFIGS,
    say: Callable[[str], None] = print,
    now: str | None = None,
    store: Path,
    corpus: Path,
    tables: Path,
    home: Path,
    pointer: Path,
    retake: bool,
    swept,
) -> str:
    """The accept's section in the binary, with a lifeline (`accept_request`'s arguments): returns the digest of the snapshot it took once everything is written; raises `accept.Refused` with the binary's refusal, nothing written, and `accept.PartlyWritten` with its message when a step after the take's install failed. The take's spec is written as `snapshot.take` writes it (`snapshot_exec.write_spec`). A binary that does not build raises `accept.Refused`, nothing having run. One that ends without its answer, by a stop before the take's install (exit 3), a crash or SIGKILL, or a Ctrl-C to this process, is judged by what is on disk against what was there before it (`accept_written`): nothing written raises `accept.Refused`, everything written returns the digest, and part of it raises `accept.PartlyWritten` naming what is written; a Ctrl-C says the state through `say` and raises again."""
    places = dict(store=store, home=home, pointer=pointer)
    with tempfile.TemporaryDirectory(prefix="accept-apply-spec-") as scratch:
        try:
            spec_path = snapshot_exec.write_spec(spec, Path(repo_root), Path(scratch) / "spec.json")
        except snapshot_exec.Refused as refusal:
            raise accept.Refused(str(refusal)) from None
        take = {
            "spec": str(spec_path),
            "configs": list(configs),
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
            take=take,
        )
        try:
            sweep_binary.ensure_built()
        except sweep_binary.SweepBuildError as error:
            raise accept.Refused(f"the sweep binary failed, and {home} is as it was: {error}") from None
        stamp = status._load_json_dict(Path(corpus) / "manifest.json") or {}
        before = held_now(**places)

        def judged(cause: str) -> str:
            written = accept_written(
                before,
                held_now(**places),
                stamp=stamp.get("generated_at"),
                retake=retake,
                cause=cause,
                **places,
            )
            if written.state == "none":
                raise accept.Refused(written.message)
            if written.state == "part":
                raise accept.PartlyWritten(written.message)
            assert written.digest is not None
            return written.digest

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
            raise accept.Refused(str(refusal)) from None
        except sweep_binary.SweepRunError as error:
            return judged(f"the sweep binary ended without its answer ({error})")
        except KeyboardInterrupt:
            written = accept_written(
                before,
                held_now(**places),
                stamp=stamp.get("generated_at"),
                retake=retake,
                cause="interrupted",
                **places,
            )
            say(f"ERROR: {written.message}.")
            raise
    if found["state"] == "accepted" and isinstance(found["digest"], str):
        return found["digest"]
    if found["state"] == "partly-written" and isinstance(found["message"], str):
        raise accept.PartlyWritten(found["message"])
    return judged(f"the sweep binary answered {str(found)[:300]}")


def accept_run(
    *,
    store: Path,
    corpus: Path,
    tables: Path,
    home: Path,
    pointer: Path,
    apply: bool = False,
    retake: bool = False,
    readiness: Callable[[], tuple[dict, bool]] | None = None,
    stamped: Callable[[Path], bool] = accept.tables_current,
    tell: Callable[[Path, str], bool] = accept.tell_open_tabs,
    sweep: Callable | None = None,
    spec=None,
    now: str | None = None,
) -> int:
    """`accept.run` with its store's reading and its locked section in the binary (the module docstring); the arguments are `accept.run`'s, `spec` standing for its `take` and `now` fixing the time the empty store is stamped, for the parity harness."""
    import functools

    from engine.review import accept_sweep
    from engine.tools import verdict_ready

    if sweep is None:
        sweep = functools.partial(accept.default_sweep, store=store, tables=tables, home=home)
    if readiness is None:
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
        manifest = accept.read_corpus(corpus)
    except accept.Refused as refused:
        print(f"ERROR: {refused}. Nothing was written.")
        return 1
    stamp = manifest.get("generated_at")
    if retake:
        if not stamped(tables):
            refusals.append(
                f"{tables}'s tables do not carry the stamp the sources on disk give, so a snapshot of them is not of this tree's build; run `uv run python -m engine.pipeline.run_build` or `make artifact-cycle`"
            )
    else:
        refusal = store_guards.readiness_refusal(
            *readiness(), "the corpus may not show the build the accept would take"
        )
        if refusal is not None:
            refusals.append(refusal)
        else:
            mismatch = accept.match_refusal(manifest, tables)
            if mismatch is not None:
                refusals.append(mismatch)
    named: snapshot.Current | None = None
    try:
        named = snapshot.read_current(home)
    except snapshot.SnapshotError as error:
        refusals.append(str(error))
    swept = None
    if not apply:
        if holder(store_guards.pass_lock_path_for(store)) is not None:
            refusals.append(store_guards.pass_refusal(store))
        if not retake and named is not None:
            swept, refusal = accept._dry_sweep(sweep, store, manifest, blocked=bool(refusals))
            if refusal is not None:
                refusals.append(refusal)
        planned = accept_plan(
            store=store, corpus=corpus, tables=tables, home=home, pointer=pointer, retake=retake, swept=swept
        )
        if planned["refusal"] is not None:
            refusals.append(planned["refusal"])
        if retake:
            print(planned["span"])
        print("--apply would:")
        for line in planned["lines"]:
            print(f"  {line}")
        for refusal in refusals:
            print(f"ERROR: --apply would refuse: {refusal}.")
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
        return 1 if refusals else 0
    try:
        if refusals:
            raise accept.Refused(refusals[0])
        if not isinstance(stamp, str):
            raise accept.Refused(f"the corpus {corpus} names no generated_at")
        with store_guards.pass_lock(store):
            if not retake:
                try:
                    swept = sweep()
                except accept_sweep.SweepError as error:
                    raise accept.Refused(str(error)) from None
                refusal = accept_sweep.refusal(manifest, swept)
                if refusal is not None:
                    raise accept.Refused(refusal)
            digest = accept_apply(
                spec=spec,
                now=now,
                store=store,
                corpus=corpus,
                tables=tables,
                home=home,
                pointer=pointer,
                retake=retake,
                swept=swept,
            )
        told = tell(store, digest[:12])
        print(
            f"accepted: the snapshot {digest[:12]} is current and {pointer.name} names it; {store.name} is "
            "empty" + ("; the open review tabs reload onto it" if told else "")
        )
        print(
            f"next: commit {pointer.name} with the edit it accepts, and run `make artifact-cycle`, which builds the "
            "corpus against the new snapshot"
        )
        return 0
    except LockBusy:
        message = store_guards.pass_refusal(store)
    except accept.PartlyWritten as written:
        print(f"ERROR: {written}.")
        return 1
    except accept.Refused as refused:
        message = str(refused)
    print(
        f"ERROR: {message}. Nothing was written"
        + (f" but the accept sweep's record, {swept.path}" if swept is not None and swept.swept else "")
        + "."
    )
    return 1
