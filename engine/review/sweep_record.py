"""The record of the accept's sweep (`engine/review/accept_sweep.py`), which carries what the sweep finds to the corpus build.

The sweep binary writes it, as the module doc of `engine/sweep-rs/src/accept_sweep.rs` specifies, at `var/review/accept-sweep.json` (`RECORD_RELATIVE`, gitignored like the rest of `var/`): an `ams-review-accept-sweep/2` document holding the key it was swept for (`SweepKey`: the accepted snapshot's digest, the new build's tables' stamp, the new font's sha256, the corpus build's context, the sweep's method, `METHOD`, and whether both sides held the table for every combination of the stylistic sets), when it ran and what it cost, its peaks among them (`peak_diff_bytes` and `peak_scan_bytes`, the sweep process's whole peak footprint once its window diffs and once its scan had run), `configs`, every settled configuration's texts found, each as its code points the way a unit's `codepoints` writes them (an empty list where nothing was found), `changes`, what each text shows under its configuration, and `unwitnessed`, each cell change the window diff found that no witness and no corpus-build candidate shows, with the window that makes it; and `unchecked`, the line that says the combinations of the stylistic sets were not compared and what mends it, or null.

A record applies to a build whose inputs give its key (`applicable`). The corpus build hands an applicable record's texts to the finder as candidates beside the certificates (`build.build_table_diff`), and the table-diff inputs fingerprint's `accept_sweep` component is the record's digest (`component`), or `NO_FINDS` when no record applies or the one that applies found nothing, since such a record adds no candidate. So the manifest says which record a corpus was built with, and a record with finds moves the component for the freshness check and `artifact_cycle.corpus_build_skippable` alike.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from pathlib import Path

from engine.pipeline import fingerprint, table
from engine.review import snapshot

RECORD_FORMAT = "ams-review-accept-sweep/2"
RECORD_RELATIVE = Path("var") / "review" / "accept-sweep.json"
# The `accept_sweep` component of a corpus built with no record, or with one that found nothing: the digest of a fixed text, so the component is a hash like the others.
NO_FINDS = hashlib.sha256(b"ams-review-accept-sweep: no finds").hexdigest()
# How the sweep looks past the corpus build's context: the window diff's witnesses (`engine/sweep-rs/src/window_diff.rs`), beside the corpus build's own candidates. A change to what the diff or its witnesses find, or to which candidates count as showing a change already, bumps it, so no record of the old method answers for the new.
METHOD = "window-diff/3"
# Letters of context around a changed letter that the corpus build's candidate scan puts in its texts, at most three letters with the letter itself, so every cycle pass builds the corpus in seconds: the context the corpus build asks the sweep binary for (`review_corpus.request_document`) and a record's key carries (`SweepKey.ordinary_context`). The accept's sweep shapes the window diff's witnesses beside these candidates, which reach whatever context a change needs.
SWEEP_CONTEXT = 2


@dataclass(frozen=True)
class SweepKey:
    """The inputs a sweep's finds hold for: the accepted snapshot's digest, the new build's tables' stamp (`snapshot.tables_stamp`), the sha256 of its Senior-Regular.otf, the letters of context the corpus build's sweep puts around a changed letter (`ordinary_context`), whose candidates decide which finds the corpus shows already, how the accept's sweep looks past them (`method`, `METHOD`), and whether the snapshot and the build both hold the table for every combination of the stylistic sets (`combinations`), without which no combination is swept."""

    snapshot: str
    tables: str
    font: str
    ordinary_context: int
    method: str
    combinations: bool

    def record(self) -> dict:
        return asdict(self)


def key_for(
    snapshot_digest: str | None,
    tables: str | None,
    font_sha256: str | None,
    ordinary_context: int,
    method: str = METHOD,
    *,
    combinations: bool,
) -> SweepKey | None:
    """The key of a build's inputs, or None when one of them is missing: no snapshot, tables whose heads give no one stamp, or no font."""
    if not snapshot_digest or not tables or not font_sha256:
        return None
    return SweepKey(snapshot_digest, tables, font_sha256, ordinary_context, method, combinations)


_CODEPOINT = re.compile(r"[0-9A-Fa-f]{1,6}")


def decode(codepoints: str) -> str:
    return "".join(chr(int(value, 16)) for value in codepoints.split(":") if value)


def _spells_a_text(codepoints: object) -> bool:
    """Whether a `configs` entry spells a text a corpus build can take as a candidate: colon-separated hexadecimal code points, as a unit's `codepoints` writes them, at least one, none a surrogate, which no scan request can carry, or past Unicode."""
    if not isinstance(codepoints, str):
        return False
    values = codepoints.split(":")
    return all(_CODEPOINT.fullmatch(value) for value in values) and all(
        not 0xD800 <= int(value, 16) <= 0xDFFF and int(value, 16) <= 0x10FFFF for value in values
    )


def read(path: Path) -> dict | None:
    """The record at `path`, or None when there is no file there, it does not read, or it is not an `ams-review-accept-sweep/2` document, which includes one whose `configs` lists anything but colon-separated hexadecimal code points, none empty and none holding a surrogate (`_spells_a_text`). The file's existence is asked first, so no file is opened when there is none."""
    path = Path(path)
    if not path.is_file():
        return None
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
    except OSError, ValueError:
        return None
    if not isinstance(record, dict) or record.get("format") != RECORD_FORMAT:
        return None
    if not isinstance(record.get("key"), dict) or not isinstance(record.get("configs"), dict):
        return None
    if not all(
        isinstance(values, list) and all(_spells_a_text(value) for value in values)
        for values in record["configs"].values()
    ):
        return None
    return record


def applicable(path: Path | None, key: SweepKey | None) -> dict | None:
    """The record at `path` when its key is `key`, else None."""
    if path is None or key is None:
        return None
    record = read(path)
    return record if record is not None and record["key"] == key.record() else None


def texts(record: Mapping | None) -> dict[str, list[str]]:
    """The record's texts by configuration, decoded, each configuration's in the record's order; none for no record. `read` has refused a record whose `configs` holds anything else."""
    if record is None:
        return {}
    return {str(config): [decode(value) for value in values] for config, values in record["configs"].items()}


def has_finds(record: Mapping | None) -> bool:
    return any(texts(record).values())


def unwitnessed(record: Mapping | None) -> list[dict]:
    """The cell changes the record says no text shows, as it lists them; none for no record."""
    found = (record or {}).get("unwitnessed")
    return [dict(entry) for entry in found or () if isinstance(entry, dict)]


def changes(record: Mapping | None) -> list[str]:
    """The distinct changes the record names, in its order: what the refusal counts."""
    if record is None:
        return []
    found = record.get("changes")
    return list(
        dict.fromkeys(
            entry["change"]
            for entry in found or ()
            if isinstance(entry, dict) and isinstance(entry.get("change"), str)
        )
    )


def component(record: Mapping | None) -> str:
    """The `accept_sweep` component of a corpus built with `record`: `NO_FINDS` for no record or one that found nothing, else the sha256 of its key and texts as canonical JSON, leaving out when it ran and what it cost, so sweeping the same inputs again gives the same value."""
    if not has_finds(record):
        return NO_FINDS
    assert record is not None
    canonical = {"key": record["key"], "configs": record["configs"]}
    return hashlib.sha256(json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _snapshot_record(path: Path | None) -> dict:
    """A snapshot's `snapshot.json`, read without checking its files (`snapshot.load` checks them), or an empty one when there is none that reads."""
    if path is None or not Path(path).is_file():
        return {}
    try:
        record = json.loads(Path(path).read_text(encoding="utf-8"))
    except OSError, ValueError:
        return {}
    return record if isinstance(record, dict) else {}


def snapshot_digest(snapshot_record: Path | None) -> str | None:
    """The digest a snapshot's `snapshot.json` records, or None when there is none that reads."""
    digest = _snapshot_record(snapshot_record).get("digest")
    return digest if isinstance(digest, str) else None


def component_for(
    path: Path,
    snapshot_record: Path | None,
    tables: str | None,
    font: Path,
    ordinary_context: int,
    method: str = METHOD,
) -> str:
    """The `accept_sweep` component a corpus build over these inputs records: the record at `path` that applies to the snapshot whose `snapshot.json` is `snapshot_record`, the tables' stamp `tables` and the build whose font is at `font`, beside its tables (`component`). With no record file it is `NO_FINDS` and nothing is opened or hashed."""
    if not Path(path).is_file():
        return NO_FINDS
    try:
        font_sha = fingerprint.file_sha256(Path(font))
    except OSError:
        font_sha = None
    held = _snapshot_record(snapshot_record).get("configs")
    combinations = (
        isinstance(held, list)
        and snapshot.EVERY_SET in held
        and table.windows_head_path(Path(font).parent, snapshot.EVERY_SET).is_file()
    )
    key = key_for(
        snapshot_digest(snapshot_record),
        tables,
        font_sha,
        ordinary_context,
        method,
        combinations=combinations,
    )
    return component(applicable(path, key))
