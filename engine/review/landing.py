"""The land's command line, and what the review server and the artifact cycle read of the land protocol.

The land moves a pass's corpus into place and carries the verdict store onto it, beside a running review server, in one short section under the store's lock (`engine.review.store_lock`). It runs in the sweep binary, `ams-sweep land`, which the head of `engine/sweep-blood/land.blood` describes; the artifact cycle runs it as its land step (`artifact_cycle._do_land`), with the arguments `land_argv` writes, in a session of its own that no stop signal reaches, and reads the report it writes into the run directory (`REPORT_NAME`). The tree a land swaps out waits under a discard name beside the served corpus (`discard_paths`) until the cycle deletes it.

`LAND_PROTOCOL` and `code_digest` are what the review server advertises on /capabilities, and what the artifact cycle compares with the working tree before it keeps a listening server running through a pass. The digest covers the code on both sides of the protocol: the server's modules and this one, the crate modules that decide the store's bytes, its lock and the land's steps (`CRATE_PROTOCOL_FILES`), the modules the server answers its other routes from, and the ones its /status runs.

`clone_tree` is the copy-on-write copy of a tree the fault kit snapshots `engine/out` with.
"""

from __future__ import annotations

import hashlib
import shutil
import subprocess
import sys
from pathlib import Path

from engine.tools import blood_build, sweep_binary

LAND_PROTOCOL = 2
PROTOCOL_MODULES = (
    "serve.py",
    "verdict_store.py",
    "status.py",
    "store_lock.py",
    "landing.py",
)
# The sweep crate's modules, under `review_dir`'s parent, that decide the land protocol on the binary's side, which the review server's own writer and lock must agree with: the bytes of the store and its orphan documents (verdict_store.rs, which writes and reads both, and pyform.rs, whose JSON writing and parsing that goes through), the lock (store_lock.rs) and the land's steps (land.rs). The accept writes its empty store through verdict_store.rs's writer, so accept_apply.rs decides nothing of the file's form. A server started before an edit to one of them runs through no pass that writes under it.
CRATE_PROTOCOL_FILES = (
    "sweep-rs/src/land.rs",
    "sweep-rs/src/verdict_store.rs",
    "sweep-rs/src/pyform.rs",
    "sweep-rs/src/store_lock.rs",
)
# The modules the server's /status runs beside `status.py`, under `review_dir`'s parent: the table-diff components' computation (`status.table_diff_inputs`: the fingerprint, the current snapshot's record and the accept sweep's record), what git says of the pointer (`snapshot.git_facts`), and the sweep binary's staleness check and spawn (`sweep_binary.require_current`, which hashes the binary and its sources through `blood_build` or `crate_build` and the HarfBuzz pin through `harfbuzz_source`, and `snapshot_exec.run`, which reads the answer). The rows themselves are the sweep binary's, which /status spawns afresh each time, after the staleness check, so the digest need not cover the binary for them. `STATUS_TOOL_MODULES` names those under `review_dir`'s parent's `tools/`. engine/test_landing.py walks `status.py`'s imports and keeps the two lists and their reasoned exceptions exact.
STATUS_MODULES = (
    "pipeline/fingerprint.py",
    "review/snapshot.py",
    "review/snapshot_exec.py",
    "review/sweep_record.py",
)
STATUS_TOOL_MODULES = (
    "blood_build.py",
    "blood_harfbuzz.py",
    "crate_build.py",
    "harfbuzz_source.py",
    "programs.py",
    "sweep_binary.py",
)
# The modules the server answers its other routes from, under `review_dir`: the kerning view's routes and the block writer they write through. They take no part in the land, but a server running an older copy of one, or of a module one runs, would answer the app with it until the cycle restarted it, so the digest covers them and the trees they run (`served_paths`).
SERVED_MODULES = ("kern_routes.py", "kern_writer.py")
REPORT_NAME = "land-report.json"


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
    """The command line of the land (`ams-sweep land`): carry the store at `autosave` onto the corpus at `corpus`, swapping `staged` in for `live` when both are given and with `keep_discard` leaving the swapped-out tree for the caller, and write the report into `run_dir`. `now` fixes the time every write stamps, for the tests. One of `staged` and `live` without the other, and `keep_discard` without them, raise `ValueError`, as the binary refuses them."""
    if (staged is None) != (live is None) or (keep_discard and staged is None):
        raise ValueError("the land swaps `staged` in for `live`: give both, or neither and no `keep_discard`")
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
    if staged is not None and live is not None:
        argv += ["--staged", str(staged), "--live", str(live)]
        if keep_discard:
            argv.append("--keep-discard")
    if now is not None:
        argv.append(f"--now={now}")
    return argv


def served_paths(review_dir: Path) -> list[Path]:
    """Return the files the server's other routes run, as the code digest covers them: `SERVED_MODULES` under `review_dir`, and every module of the pipeline and validation trees beside it (`review_dir`'s parent's `pipeline/` and `validation/`). The kerning routes run the kern stage, the spec loader, the table reader, the inventory's Manual digest and the build driver's minting, and those import across both trees, so the trees are named whole, as `fingerprint.pipeline_code_paths` names them for the corpus, without the kernel and the font compile. The routes run the programs as the binaries a build left, spawned afresh for each kern resolution (`kernel_exec.resolve_kern`) and each live kern preview (`compile_exec.with_kern`), so a restart would not change which binary answers. The modules of engine/tools the trees import are width and telemetry code or reached only through functions the routes never call (`engine/test_landing.py` walks the routes' imports to check it), so an edit there cannot change an answer. Globbing the two trees costs a fraction of what walking their imports would at every boot and every pass's probe."""
    review_dir = Path(review_dir)
    paths = [review_dir / name for name in SERVED_MODULES]
    for tree in ("pipeline", "validation"):
        paths += sorted((review_dir.parent / tree).glob("*.py"))
    return paths


def code_digest(review_dir: Path) -> str:
    """Return the digest of the code the land protocol depends on: `PROTOCOL_MODULES` under `review_dir`, and `CRATE_PROTOCOL_FILES` under its parent, the crate modules that write the store the server reads and take the lock its saves take; of the modules the server answers its other routes from and the pipeline and validation trees those run (`served_paths`); and of the ones the server's /status runs beside `status.py` (`STATUS_MODULES` under `review_dir`'s parent, and `STATUS_TOOL_MODULES` under its `tools/`). The server takes it at boot from the files on disk, and the cycle from the working tree, so a server whose code differs from the tree's is never trusted to run through a pass. A server started before a change to one of the modules its /status runs would go on with the code it loaded: computing the components the old way, which could call a stale corpus ready, or judging the binary stale by sources the tree no longer lists, so the next pass that writes under it restarts it."""
    review_dir = Path(review_dir)
    paths = [(name, review_dir / name) for name in PROTOCOL_MODULES]
    paths += [(name, review_dir.parent / name) for name in CRATE_PROTOCOL_FILES]
    paths += [(path.relative_to(review_dir.parent).as_posix(), path) for path in served_paths(review_dir)]
    paths += [(name, review_dir.parent / name) for name in STATUS_MODULES]
    paths += [(f"tools/{name}", review_dir.parent / "tools" / name) for name in STATUS_TOOL_MODULES]
    digest = hashlib.sha256()
    for name, path in paths:
        try:
            data = path.read_bytes()
        except OSError:
            data = b""
        digest.update(f"{name}\t{hashlib.sha256(data).hexdigest()}\n".encode())
    for line in blood_build.key_lines(review_dir.parent.parent):
        digest.update(f"{line}\n".encode())
    return digest.hexdigest()


def discard_path_for(live: Path) -> Path:
    """Return where a swapped-out tree waits to be deleted: `<live>.discard` beside the served corpus, or `<live>.discard-<n>` while a leftover holds that name, as the land names it (`move_to_discard` in `engine/sweep-blood/land.blood`). A delete cut short leaves the tree under that name, which no pass takes for a corpus it could land, and the next pass deletes it."""
    live = Path(live)
    return live.with_name(f"{live.name}.discard")


def discard_paths(live: Path) -> list[Path]:
    """Return every tree waiting to be deleted beside the served corpus `live`: `discard_path_for(live)` and its numbered siblings."""
    live = Path(live)
    return sorted(live.parent.glob(f"{live.name}.discard*"))


def clone_tree(source: Path, target: Path) -> str:
    """Copy the tree at `source` to `target`, which must not exist, and return how: `clone` for an APFS copy-on-write clone (`cp -c -R`), whose blocks the two trees share until one is written, and `copy` for a plain copy where cloning is not available."""
    source, target = Path(source), Path(target)
    if sys.platform == "darwin":
        result = subprocess.run(
            ["cp", "-c", "-R", str(source), str(target)], capture_output=True, check=False
        )
        if result.returncode == 0:
            return "clone"
        shutil.rmtree(target, ignore_errors=True)
    shutil.copytree(source, target, symlinks=True)
    return "copy"
