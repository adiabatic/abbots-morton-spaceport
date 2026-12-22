"""Read, write and delete the green records that keyed stages skip on, and compute the two digests their keys are built from. The module imports only the standard library, so `pyright_gate`, which the root conftest imports, can use it without importing the cycle driver, which would put the whole pipeline into every engine test's closure (`engine.tools.cycle_paths` says why that matters). `artifact_cycle` imports every name here and re-exports them.

A record is `{format, fingerprint, finished_at}` plus whatever the stage stores beside its key: the per-label digest map behind the fingerprint, the contracts lane's per-test closures, or a sweep's maximum length. A writer records a green only when the key still matches after the work has run. `clear_contradicted_green` deletes a record when a red run over content with the same key contradicts it.

A run_build record also vouches for the files under engine/out/build. It holds the digest of each font it passed (`FONTS_KEY`), so a font something else has written there since, or a build killed after it, is seen (`artifacts_replaced`). The digest cannot name the other files, so a pass that is about to replace them marks it first (`mark_artifacts_replaced`): the mark empties `fingerprint`, which no key equals, so nothing skips on the record, and keeps the key under `REPLACED_KEY`, beside the per-label map, which still says what the last green build read. `restore_artifacts` takes back a mark whose run is known to have written the same files again.
"""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Callable, Iterable, Sequence
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def read_green_record(path: Path) -> dict | None:
    """Return a gate's green record, or None when it is absent or malformed."""
    try:
        record = json.loads(path.read_text())
    except OSError, ValueError:
        return None
    if isinstance(record, dict) and isinstance(record.get("fingerprint"), str):
        return record
    return None


def _write_record(path: Path, record: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(record) + "\n")
    os.replace(tmp, path)


def _record_outcome(path: Path, payload: dict) -> None:
    stamp = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    _write_record(path, {"format": f"ams-{path.stem}/1", **payload, "finished_at": stamp})


def record_green(
    path: Path,
    fingerprint: str,
    files: dict[str, str] | None = None,
    closures: dict | None = None,
    fonts: Sequence[Path] = (),
) -> None:
    """Write a green record for `fingerprint` to `path`. `files` is the `label -> digest` map behind the fingerprint, stored so a later skip miss can name the inputs that changed. `closures` is the contracts lane's per-test input closure over those labels (`engine.tools.contracts_closure`), which lets a skip miss run only the tests the changed inputs reach. `fonts` is the fonts a run_build green vouches for, whose digests as they stand are stored (`artifacts_replaced`)."""
    payload: dict = {"fingerprint": fingerprint}
    if fonts:
        payload[FONTS_KEY] = _font_digests(fonts)
    if files is not None:
        payload["files"] = files
    if closures is not None:
        payload["closures"] = closures
    _record_outcome(path, payload)


# The key of a record whose artifacts a pass has replaced, or was about to: the fingerprint the record was written under (`mark_artifacts_replaced`).
REPLACED_KEY = "replaced"
# The digests of the fonts a run_build green vouches for, by path under the checkout.
FONTS_KEY = "fonts"


def _font_digests(paths: Iterable[Path]) -> dict[str, str]:
    return {
        (path.relative_to(ROOT) if path.is_relative_to(ROOT) else path).as_posix(): _sha256_path(path)
        for path in paths
    }


def mark_artifacts_replaced(path: Path) -> None:
    """Mark the green record at `path` as one whose artifacts are no longer the ones on disk, before the caller replaces the first of them. Its `fingerprint` becomes the empty string and the key it held moves to `REPLACED_KEY`; everything else stays. The next green written there replaces the mark with it. A missing, malformed or already marked record is left as it is."""
    record = read_green_record(path)
    if record is None or REPLACED_KEY in record:
        return
    _write_record(path, {**record, "fingerprint": "", REPLACED_KEY: record["fingerprint"]})


def restore_artifacts(path: Path) -> None:
    """Take the mark back from the record at `path` (`mark_artifacts_replaced`), for a caller that knows the files it wrote are the ones the record vouches for. A record with no mark is left as it is."""
    record = read_green_record(path)
    if record is None or REPLACED_KEY not in record:
        return
    fingerprint = record.pop(REPLACED_KEY)
    _write_record(path, {**record, "fingerprint": fingerprint})


def artifacts_replaced(record: dict | None) -> bool:
    """Return whether the artifacts on disk are not known to be the ones `record`'s run passed: the record is marked (`mark_artifacts_replaced`), or a font it holds the digest of has other bytes. A record with no digests, one of another stage's, is judged by the mark alone."""
    if record is None:
        return False
    fonts = record.get(FONTS_KEY)
    return REPLACED_KEY in record or (
        isinstance(fonts, dict) and any(_sha256_path(ROOT / name) != digest for name, digest in fonts.items())
    )


def settle_build_red(path: Path, fingerprint: str, recompute: Callable[[], str | None]) -> None:
    """Settle a red run_build against the green record at `path`: delete it as `clear_contradicted_green` does, but only while `recompute` still gives `fingerprint`, the key the run took before it read its inputs. Once an input has moved, what the run failed on may be the edit, or the move itself, so its red says nothing against the content the record names. The record can stand then, because a run that replaced that content's files has marked it, and a marked record is what a kern-only rebuild puts the green build's font back from."""
    record = read_green_record(path)
    if record is None or fingerprint != record.get(REPLACED_KEY, record["fingerprint"]):
        return
    if recompute() == fingerprint:
        clear_contradicted_green(path, fingerprint)


def clear_contradicted_green(path: Path, fingerprint: str | None) -> None:
    """Delete the green record at `path` when `fingerprint`, the key of content a run just failed on, is the one it was written under, so no later cycle skips on it or, when it is marked (`mark_artifacts_replaced`), stands a rerun on it."""
    record = read_green_record(path)
    if fingerprint is None or record is None:
        return
    if fingerprint == record.get(REPLACED_KEY, record["fingerprint"]):
        path.unlink(missing_ok=True)


def settle_green(
    path: Path,
    fingerprint: str | None,
    ok: bool,
    recompute: Callable[[], str | None],
    *,
    files_of: Callable[[], dict[str, str] | None] | None = None,
    fonts: Sequence[Path] = (),
) -> bool:
    """Finalize one invocation's green record: a red clears only a record for the same content, and a green is written only while its input fingerprint still matches. A `fingerprint` of None is content no key could be computed for: a green over it is never written, and a red deletes the record whatever its key, since the content may be the one that record names. Return whether a green was written. The caller owns publication for its invocation and reports input drift itself."""
    if not ok:
        if fingerprint is None:
            path.unlink(missing_ok=True)
        clear_contradicted_green(path, fingerprint)
        return False
    if fingerprint is None or recompute() != fingerprint:
        return False
    record_green(path, fingerprint, files=files_of() if files_of is not None else None, fonts=fonts)
    return True


def _sha256_path(path: Path) -> str:
    """Return a file's SHA-256, or "absent" when it cannot be read. It streams the file because Senior-Regular.otf and the build's other outputs are large and are hashed into keys more than once per pass. It duplicates `fingerprint.file_sha256` because this module imports nothing from engine.pipeline."""
    try:
        with open(path, "rb") as handle:
            return hashlib.file_digest(handle, "sha256").hexdigest()
    except OSError:
        return "absent"


def _digest_lines(lines: list[str]) -> str:
    digest = hashlib.sha256()
    for line in lines:
        digest.update(line.encode() + b"\n")
    return digest.hexdigest()
