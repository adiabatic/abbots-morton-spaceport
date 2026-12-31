"""The review server's kerning routes, which the app's kerning view (`#view=kern`, `static/kern-view.js`) reads and writes through:

- `GET /kern/inventory` answers with `engine/out/build/kern-inventory.json` as the build wrote it (`engine/pipeline/kern_inventory.py`), or a 404 whose body says to run the build.
- `GET /kern` answers with the values the view applies to the inventory's pixels, as one JSON document (`values_payload`, format `VALUES_FORMAT`, checked by `check_values_payload`):
  - `live`: every facing pair a `kern:` record decides, resolved now from the rune files on disk over the table under `engine/out/build` (`kern.resolve`), each with its value and its deciding records, or the error the stage raises over them, in which case the view shows the built values.
  - `built`: every facing pair whose value in the built font is not 0, from the `kern-classes.json` beside `Senior-Regular.otf`, which read-back vouches for, so the view marks a value the built font does not have yet.
  - `runes`: each rune file's `kern:` block, the raw text from its `kern:` line to the end of the file, that text's sha256 (an edit's `base`), why the editor cannot write it back (`refusal`, `kern_writer.parse_block`) or null, and its records with their key paths, values, flow form (`kern.describe`), `why`, the line the file holds them on (null when the block is not one record per line), the two side names whose scope the record is (`kern_writer.record_sides`, null for a record with a class, a family list or an `except`), and whether a key narrows it below the two letters (`narrow`).
    A kern glyph's `kern:` list (`kern_writer.locate_glyph`) is under `runes` too, by the glyph's name: `file` is the glyph file, `text` the list in the form of a rune's block, with the entry's indent taken off (`kern_writer.locate_glyph`), and `refusal` also says when the editor cannot find the glyph's entry.
  - `groups`: each kern group's `kern:` list (`kern_writer.locate_group`) by the group's name, in the glyph file's order, as a block of `runes` with `members`, the group's kern glyphs in the registry's order. A record's leading side name in `sides` is the group's name.
  - `apart` (`apart`): the facing pairs the author has marked as kerned apart from their relatives on purpose, from `var/kern/apart.json`, as `lead|follow` keys; the marked keys that name no facing pair of the current build (`stale`); and why the marks cannot be read, when they cannot. The view finds a facing pair's relatives itself, from the inventory's drawings (`static/kern-alike.js`), and leaves a marked pair out of every comparison with them.
  - `decided` (`Decisions`): the value each scope was last set to by hand, folded from the journal: `facing`, by the facing pair's `lead|follow` side names, and `letters`, by the two runes' names. A set of an `applied` event counts unless an `undo` names that event, after which the value set before it counts again; a set whose `by` is null, which drops the scope's record, leaves the scope with none. A set of a kern group's record counts for every facing pair it decided when it was written (the event's `reaches`), and so does every set of an answer (`POST /kern/answer`), all listed under `facing` as values set on the pairs themselves, until a later set of the pair's own scope, of its two letters or of another record that reaches it. When both sides of a facing pair are whole runes, its scope and the letters scope are one record, so the last set of either is the only one listed, under the scope it named. A 0 here was set by hand, where a 0 among the values says nothing of whether anyone chose it. A change made to a rune file outside the editor is not in the journal, so it is not here.
  - `tried`: the other values set by hand on each scope, keyed as `decided` is: for each, the distinct values other than the one `decided` gives, by when each was first set. A value whose set was undone is among them, since the author looked at it and turned it down; a null is not.
  - `holds`: the `lead|follow` keys of the facing pairs that a record keeps at their value only because an answer moved others (a set with `hold`), or that an edit left behind because it would have made their joined letter bump (`_holds`, an event's `held`). A hold is no value the author chose, so it is in neither `decided` nor `tried`, and a pair that was set to the held value by hand is not listed.
  - `feed` (`feed`): the answers of the kerning feed that keep a facing pair at a value other than the one its similar pairs suggest, from `var/kern/feed.json`: `kept`, each with its `lead` and `follow` sides, the value kept (`by`), the value suggested when it was (`suggested`), and the server's `time`; the `lead|follow` keys that name no facing pair of the current build (`stale`); and why the answers cannot be read, when they cannot (`error`).
  - `accepted` (`accepted`): the accepted build's values, from its snapshot (`engine/review/kern_changes.py`), against which the view's kerning changes are the facing pairs whose `live` value is another: whether this machine has one (`present`), when it was taken (`taken_at`), each facing pair whose value there is not 0 as `[leading side, following side, by]`, and why they cannot be read, when they cannot (`error`). A facing pair it does not list was at 0, or was not a pair of that build.
  - `approved` (`approved`): the changes the author has approved, from `var/kern/approved.json`: `pairs`, each with its `lead` and `follow` sides, the value approved (`by`), the accepted build's (`was`) and the server's `time`; the keys that name no facing pair of the current build (`stale`); and why they cannot be read, when they cannot (`error`). An approval holds only while the two values are the pair's, which the view checks.
  - `journal` (`kern_writer.Journal.summary`): the journal file's `id`, which changes when the file is deleted or replaced and its `seq`s start over, its last `seq`, how many requests wait for a running pass to end (`pending`), and the newest requests dropped when one ended, with why.
  - The staleness the view reports: `tables` (the tables' stamp and whether it is the one the sources on disk give, `run_build.tables_inputs`, recomputed at most every `TABLES_TTL_S` seconds), `inventory` (whether the file is there, its stamp, and whether that stamp names these tables, `tables_current`, and the Manual pages and the glyph-name map on disk, `manual_current`, after the stamp's `manual` key, which holds the digest of both, `kern_inventory.sources_digest`), and `pass` (the pid holding the cycle's pass lock, while a pass runs; the server's own short holds are not one).
- `live_font` gives the corpus's After font with its rune kern lookups recompiled from the `live` values in the build binary (`with_live_kern`), which `serve.py` serves to the app's preview box, so a kern edit shows there before a cycle pass builds it. While the live values do not resolve or cannot go into the font, it gives the After font as it is, with why.
- `POST /kern` takes a delta, `{"sets": [...]}`, every set naming one record of one rune file by its scope (`parse_delta`): `{"scope": "letters", "lead": <leading rune>, "follow": <following rune>}`, the record that names only the two families, or `{"scope": "facing", "lead": <leading side>, "follow": <following side>}`, the record whose own-side and `right` keys are exactly the two sides' keys (`kern_writer.facing_scope`), or `{"scope": "group", "lead": <kern group>, "follow": <following side>}`, the record of the group's list whose `right` keys are exactly the following side's (`kern_writer.group_scope`), a whole rune's or a mark's name among them, with `by`, the value, from -`BY_LIMIT` to `BY_LIMIT` pixels as the schema bounds it, or null to drop the record, `base`, the sha256 of the block the client last saw, and an optional `why`, the author's typed note, stored verbatim (an empty one removes the record's note; none leaves it). An edit whose only fault is that a shape kerned by itself (`kern_writer.kerned_by_itself`) would carry its joined letter into the one across the break is written with a second record that keeps that shape at the nearest value with room (`_holds`); the reply lists it among `changes` with `hold`. The record lives in the leading rune's file, a ligature's own included, or, when a kern glyph or a kern group leads, in its entry of the glyph file; a set names a kern glyph, on either side, as it names a rune, and a pair of two kern glyphs is refused. Every rune a set names, leading or following, must be one the loaded spec holds under exactly that name, and the leading rune's file must be named exactly after it (`_check_runes`, `_block`), whatever the set's value, since a case-insensitive file system would otherwise open another rune's file under a misspelled name.
- `POST /kern/apart` (`post_apart`) takes `{"pairs": [{"lead": <leading side>, "follow": <following side>}, ...], "apart": bool}` and marks each facing pair as kerned apart from its relatives on purpose, or takes the marks off, in `var/kern/apart.json`, refusing a pair the current build does not have, and marks it cannot read. A mark changes no rune file and is not journaled.
- `POST /kern/feed` (`post_feed`) takes `{"pairs": [{"lead": <leading side>, "follow": <following side>, "by": <value>, "suggested": <value>}, ...], "kept": bool}` and records that the author means each facing pair's value `by` where the feed suggests `suggested`, with the server's time, in place of any answer the pair has, or takes the answers off, for which a pair needs only its sides, in `var/kern/feed.json`. It refuses what `POST /kern/apart` refuses, and an answer changes no rune file and is not journaled.
- `POST /kern/approve` (`post_approve`) takes `{"pairs": [{"lead": <leading side>, "follow": <following side>, "by": <value>, "was": <value>}, ...], "approved": bool}` and records that the author approves each facing pair's change from the accepted build's value `was` to `by`, in place of any approval the pair has, or takes the approvals off, for which a pair needs only its sides, in `var/kern/approved.json`. It refuses what `POST /kern/apart` refuses, and a pair whose accepted value is not its `was` (409). Each write drops the approvals over another accepted value, which can never hold again. An approval changes no rune file and is not journaled.
- `POST /kern/answer` (`post_answer`) takes one answer of the kerning feed whole: `{"id": <a name the client makes>, "pairs": [{"lead": <leading side>, "follow": <following side>, "from": <the value the card showed>, "to": <value>}, ...], "sets": [...], "keep": [...]}`. The sets are those of `POST /kern` with no `base`, of any number of owners, and one with `"hold": true` and a value only keeps a pair where it is; `keep` holds answers as `POST /kern/feed` takes them. See **An answer** below.
- `POST /kern/undo` takes `{"undoes": seq}`, the journal `seq` a write's reply gave for the change to undo (`post_undo`). A pending request's `seq` cancels it while it waits, journaled as `cancelled`, and reverts nothing written. Otherwise the change, or the `applied` event a pending request became, must be the newest applied change no undo has reverted (`kern_writer.JournalState.undo_target`), and its block must still be what it wrote; an older change, one never written, or one already undone is refused and changes nothing.

**An edit** (`_edit`). A set whose `base` is neither the block on disk nor the block this write began from (`starts`, so a client's change queued behind its own earlier one still applies) changes nothing and is a conflict (409) carrying the block as it stands. Otherwise each set gives or replaces its scope's record, or drops it; a record never touches one that carries a class, a family list or an `except`, beside which it stands as a narrower one. A record equal to what it would inherit is dropped: the spec with the record and without it are resolved in memory (`_values_with`), and when every facing pair takes the same value both ways the record goes, its `why` with it; a set that brings a note to a record that goes is refused, since a note needs a record. The new block (`kern_writer.render_block` in `kern_writer.canonical` order) replaces the old after the file's last byte before it (`kern_writer.splice`). A file is read and written as its bytes hold it, and a block's lines end the way the file's first line does (`kern_writer.line_ending`), so a CRLF file keeps every byte outside its block. Before anything is replaced, `_validate` writes the new file into a temporary copy of the runes directory and runs the spec loader, `kern.resolve` and the check that the kern lookup moves no join (`kern.KernResolution.check_joins`) over the copy, and the defect gate's contact check at the kerned offset (`defects.check_kerned_breaks`, under `engine/contact-allow.yaml`), which the build binary makes as a build's gates do, over every member break whose value the edit moves. A refusal (422) carries the build's own messages, with the copy's paths read as the runes directory's, and changes nothing. The file is then replaced atomically, through a staging file beside the journal renamed over it (`_replace`), and the change is appended to the journal (`kern_writer.Journal`, `var/kern/journal.ndjson`) before the reply; an append that fails puts the file back. The reply (200) names the change and carries the values the edit resolved to, which the routes keep, so the next `GET /kern` answers from them.

**A group's edit.** A set of scope `group` writes the group's list alone, and the kern stage gives the record to each mark of the group under its own records and a narrower group's (`engine/kernel-blood/kern_records.blood`, **Tiers.**), so a mark that has a record of its own for the letter keeps it. The reply to one that was applied or changed nothing carries `reaches`, the `lead|follow` keys of the facing pairs the sets decide, and `exceptions` (`_group_reach`), each facing pair the sets name that another record decides over theirs, with its `lead`, `follow` and value (`by`) and that record's holder (`owner`, a mark or a kern group, and `kind`, `mark` or `group`). The marks a group holds change only by hand.

**An answer** (`_answer`) is written whole or not at all. The sets are applied together in memory and resolved once, and the answer is refused unless every pair of `pairs` has its `from` as its live value, every one has its `to` after the sets, no other facing pair of the build moves, and every pair of `keep` ends at its `by`. The refusal names the pairs that are why, in `pairs`: `{"lead", "follow", "reason", "want", "value"}`, where `reason` is `unknown` (no facing pair of the build), `changed` (409: its value is `value`, not the `want` the answer was made on), `missed` (422: the sets give it `value`, not the `to` it wants) `moved` (422: a pair the answer does not name would go from `want` to `value`) or `contact` (422: at `want` its ink would touch, overlap or pass, and `value` is its value as it stands). A record a set gives that is no different from what the pairs would inherit goes, as an edit's does (`_pruned`), and the files that result are checked once, as an edit's are. The files, `feed.json` and the journal's one event are then written together; when any of those writes fails, everything is put back (`_commit`). See **A write cut short** for a server that dies among them. The reply (200, `applied`) has the event's `seq`, the `id`, the `changes` (each set's scope, file, line before and after, and whether it is a hold), the `files` changed and the pairs `kept`. An answer that changes no record is journaled too, so every answer has a `seq` and its undo. The undo of that `seq` (`_undo_answer`) puts back every block and every kept answer the answer found, or is refused whole when one of them is not what the answer wrote.

An `id` the journal holds is answered with what came of the first request and writes nothing (`_repeated`), with `repeated` true: the first reply's fields for an answer written, and `undone`; 202 while it waits for a pass; and 409 with the status `dropped`, the reason and the pairs for one dropped when the pass ended. A refused answer wrote nothing and is not in the journal, so the same `id` is taken afresh. An `id` sent with another answer is refused (400).

**A write cut short.** Before the first file of an answer or of its undo is written, `var/kern/unfinished.json` (`UNFINISHED_NAME`) records on the disk each file with its whole text before and after, `feed.json` among them, and the journal event to come; it goes once the event is in the journal. A server that finds the record, when it starts, before any `POST`, and once a pass ends, settles it under the pass lock (`_settle_unfinished`): The event is the last thing written, so when the journal has it, every file was written, and only the record goes, whatever the files hold by then. When the journal lacks it, every file goes back to its text before, but only when each holds exactly one of its two texts. When any file holds something else, nothing is changed, the record stays, and every `POST` is refused (409) with the file's name and how to clear it, until the file holds one of the two again or the record is deleted. A record that cannot be read refuses every `POST` the same way, and so does an unsettled one while a pass runs; the server starts either way. The cycle pass refuses to start while the record is there (`artifact_cycle.unfinished_kern_refusal`).

**A running pass.** Every write holds the cycle's pass lock (`var/cycle/pass.lock`) without waiting, as the table-diff accept takes it, writing the server's pid into it. While a pass holds it, a delta, an answer or an undo is appended to the journal as pending and answered with 202. Pending requests are applied in order once the lock frees: a timer tries every `DRAIN_INTERVAL_MS` (`drain`), and every write drains them first. Each is checked again against the file as it then stands, and one that no longer applies, or whose application raises anything, is journaled as dropped with its reason and, for an answer, the pairs that are why, its kept answers with it, which `GET /kern` reports; only the journal's own lock being busy leaves a request for the next try, `JOURNAL_BUSY_TRIES` times at most. A write that finds requests still pending queues behind them. A failure the routes do not foresee is answered as the JSON error reply (500, or 503 while the journal's lock is busy).

**Undo** (`_undo`) puts back the block the change found, when the block on disk is still the one it wrote, and otherwise is a conflict; it is checked as an edit is, and journaled as an `undo` event. An undo always names its change, so a queued undo whose delta was dropped, or a press that changed nothing, never reverts an older change in its place.

Anything that goes wrong while `GET /kern` is computed comes back as the same document with `live.error` naming it (`failure_payload`), never as a server error, and a spec or a table that does not load is not read again until one of its files moves. Neither read route writes. The glyphs are drawn, and the breaks an edit moves checked, by the build binary a build left (`minting.draw` with `build` false), a route that resolves the kern blocks (`kern.resolve`) runs the kernel binary a build left, which collects the breaks and resolves the records in one `resolve-kern` process (`kernel_exec.resolve_kern` with `build` false), the live font recompiles the After font's rune kern lookups through the build binary a build left (`with_live_kern`), and nothing the routes run builds a program or settles a text, so no route runs a compiler or settlement: a missing binary is the error the answer carries, in `live.error` for a read, as the JSON error reply for a write, and as the reason the live font holds the built values. The tables are read with `table.read_windows_head(cells_only=True)` and `table.read_join_tsv`, and kept, with the spec, the minted glyphs and the last answer, until a file they came from moves (`file_signature`). The reads run in the server's executor, and concurrent requests share one computation; the writes run one at a time on a thread of their own.

It is server-only: the corpus build never imports it or `kern_writer` (`fingerprint.REVIEW_NON_BUILD_MODULES`), `serve.main` imports it when the server starts, so no tool that imports `serve.py` reaches it, and the server's code digest covers both (`landing.SERVED_MODULES`). The routes take the runes directory (`runes_dir`), so a test server writes into a copy.
"""

from __future__ import annotations

import functools
import hashlib
import json
import os
import re
import shutil
import tempfile
import threading
import time
import warnings
from collections.abc import Callable, Iterator, Mapping
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, suppress
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from engine.pipeline import (
    build_exec,
    compile_exec,
    defects,
    glyph_chain_exec,
    kern,
    kern_inventory,
    kernel_exec,
    minting,
    output_sink,
    spec_load,
)
from engine.pipeline import table as table_module
from engine.pipeline.table import DecisionTable, JoinTable
from engine.pipeline.model import CellId, GlyphRecord, KernRecord, Provenance, ResolvedSpec
from engine.review import kern_changes, kern_writer, snapshot, store_lock

VALUES_FORMAT = "ams-kern-values/1"
APART_FORMAT = "ams-kern-apart/1"
APART_NAME = "apart.json"
FEED_FORMAT = "ams-kern-feed/1"
FEED_NAME = "feed.json"
UNFINISHED_FORMAT = "ams-kern-unfinished/1"
UNFINISHED_NAME = "unfinished.json"
PAIRS_LIMIT = (
    4096  # the most facing pairs one `POST /kern/apart`, `POST /kern/feed` or `POST /kern/approve` names
)
TABLES_TTL_S = 10.0
DRAIN_INTERVAL_MS = 1000
JOURNAL_BUSY_TRIES = (
    5  # how many drains a pending request waits out the journal's own lock before it is dropped
)
RUNE_NAME = re.compile(r"^[A-Za-z0-9_]+(?:\.[A-Za-z0-9]+)*$")  # a rune's name or a kern glyph's
GROUP_NAME = re.compile(
    r"^[a-z][a-z0-9]*(?:-[a-z0-9]+)*$"
)  # a kern group's name, `glyphKernGroups` in `engine/schema/rune.schema.json`
BY_LIMIT = 64  # the largest |by| a kern record takes, `engine/schema/rune.schema.json`'s bound on `by`; the font's value record overflows int16 at 655 pixels
ANSWER_ID = re.compile(r"^[!-~]{1,128}$")
SHA256 = re.compile(r"^[0-9a-f]{64}$")

# What the routes' reads of the glyphs and the kern values raise when a program a build left fails, whatever the rune files hold.
PROGRAM_FAILURES = (build_exec.RunError, glyph_chain_exec.GlyphChainAnswerError, kernel_exec.KernelRunError)

Signature = tuple[int, int, int] | None


def file_signature(path: Path) -> Signature:
    """Return the file's inode, modification time and size, or None when it is missing."""
    try:
        stat = Path(path).stat()
    except OSError:
        return None
    return (stat.st_ino, stat.st_mtime_ns, stat.st_size)


def is_pixels(value: object) -> bool:
    """Return whether `value` is a kern value: a whole number of pixels from -`BY_LIMIT` to `BY_LIMIT`."""
    return isinstance(value, int) and not isinstance(value, bool) and abs(value) <= BY_LIMIT


def kern_block_text(text: str) -> str:
    """Return a rune file's `kern:` block as written: the text from the line that opens with `kern:` to the end of the file, `kern` being the file's last key (`KERN_LAST_RULE` in `engine/spec-blood/lint.blood`), or the empty string when the file has none."""
    return kern_writer.split_file(text)[1]


def file_label(path: Path) -> str:
    """Return the name the spec loader gives a rune file in a record's provenance: its path under the repository, or the whole path for a file outside it."""
    try:
        return str(Path(path).relative_to(spec_load.REPO_ROOT))
    except ValueError:
        return str(path)


@functools.lru_cache(maxsize=256)
def block_refusal(block: str, file: str, newline: str = "\n") -> str | None:
    """Return why the editor cannot write `block` back exactly (`kern_writer.parse_block`), or None when it can. Only that verdict is kept: any other exception propagates, and `lru_cache` keeps no exception."""
    try:
        kern_writer.parse_block(block, file, newline)
    except kern_writer.BlockRefused as refusal:
        return str(refusal)
    return None


def _record_lines(block: str, count: int) -> list[str | None]:
    lines = block.splitlines()
    if len(lines) == count + 1 and all(line.startswith("- {") for line in lines[1:]):
        return list(lines[1:])
    return [None] * count


def _written_records(block: str, count: int) -> list[dict | None]:
    """Return the block's records as written, read with the spec loader's YAML reader (`spec_load.yaml_value`), or Nones when they do not read as `count` records."""
    try:
        data = spec_load.yaml_value(block) if block else None
    except spec_load.YamlRefused:
        data = None
    records = data.get("kern") if isinstance(data, dict) else None
    if not isinstance(records, list) or len(records) != count:
        return [None] * count
    return [record if isinstance(record, dict) else None for record in records]


def _block_payload(owner: str, file: str, text: str, refusal: str | None, records: tuple) -> dict:
    """Return one kern block as `GET /kern` reports it: `text` is the block in the unindented form, and `records` the loaded spec's records of it."""
    lines = _record_lines(text, len(records))
    written = _written_records(text, len(records))
    return {
        "file": file,
        "sha256": hashlib.sha256(text.encode()).hexdigest(),
        "text": text,
        "refusal": refusal,
        "records": [
            {
                "path": record.provenance.path if record.provenance is not None else "",
                "by": record.by,
                "text": kern.describe(record),
                "why": record.why,
                "line": line,
                "sides": None if data is None else kern_writer.record_sides(owner, data),
                "narrow": kern_writer.record_narrow(record),
            }
            for record, line, data in zip(records, lines, written)
        ],
    }


def rune_blocks(
    spec: ResolvedSpec | None, runes_dir: Path, repo_root: Path, glyphs_path: Path | None = None
) -> dict[str, dict]:
    """Return each rune file's `kern:` block by the rune's name, and each kern glyph's `kern:` list in the glyph file at `glyphs_path` by the glyph's name, as the module docstring lays it out. The records come from the loaded spec, so a spec that did not load gives none, and no kern glyph. The rune files' blocks are read with the loader's YAML reader in one process (`spec_load.read_yaml`) before any is checked, so the checks read none again."""
    blocks: dict[str, dict] = {}
    texts: dict[Path, tuple[str, str]] = {}
    for path in sorted(Path(runes_dir).glob("*.yaml")):
        try:
            whole = kern_writer.read_text(path)
            texts[path] = (whole, kern_block_text(whole))
        except OSError:
            continue
    spec_load.read_yaml([text for _whole, text in texts.values() if text])
    for path, (whole, text) in texts.items():
        rune = spec.runes.get(path.stem) if spec is not None else None
        try:
            file = str(path.relative_to(repo_root))
        except ValueError:
            file = str(path)
        blocks[path.stem] = _block_payload(
            path.stem,
            file,
            text,
            block_refusal(text, file, kern_writer.line_ending(whole)) if text else None,
            rune.kern.records if rune is not None else (),
        )
    if spec is None or glyphs_path is None or not spec.kern_glyphs:
        return blocks
    try:
        whole = kern_writer.read_text(glyphs_path)
    except OSError, UnicodeDecodeError:
        return blocks
    try:
        file = str(Path(glyphs_path).relative_to(repo_root))
    except ValueError:
        file = str(glyphs_path)
    for name, glyph in spec.kern_glyphs.items():
        text, refusal = _listed_block(kern_writer.locate_glyph, whole, name, file)
        blocks[name] = _block_payload(name, file, text, refusal, glyph.kern.records)
    return blocks


def _listed_block(
    locate: Callable[[str, str, str], kern_writer.Located], whole: str, name: str, file: str
) -> tuple[str, str | None]:
    """Return the block `locate` finds for `name` in the glyph file's text `whole`, and why the editor cannot write it back, or the empty block and why it cannot find it."""
    try:
        text = locate(whole, name, file).block
        return text, block_refusal(text, file, kern_writer.line_ending(whole)) if text else None
    except kern_writer.BlockRefused as refused:
        return "", str(refused)


def group_blocks(spec: ResolvedSpec | None, repo_root: Path, glyphs_path: Path) -> dict[str, dict]:
    """Return each kern group's `kern:` list in the glyph file at `glyphs_path` by the group's name, with the group's `members`, as the module docstring lays it out; none for a spec that did not load."""
    if spec is None or not spec.kern_groups:
        return {}
    try:
        whole = kern_writer.read_text(glyphs_path)
    except OSError, UnicodeDecodeError:
        return {}
    try:
        file = str(Path(glyphs_path).relative_to(repo_root))
    except ValueError:
        file = str(glyphs_path)
    blocks = {}
    for name, group in spec.kern_groups.items():
        text, refusal = _listed_block(kern_writer.locate_group, whole, name, file)
        blocks[name] = {
            **_block_payload(name, file, text, refusal, group.kern.records),
            "members": list(group.glyphs),
        }
    return blocks


def live_values(resolution: kern.KernResolution) -> list[dict]:
    """Return every facing pair a record decides, with its value and its deciders, in `kern.tsv` order. A pair no record decides has the value 0 and is left out."""
    return [
        {
            "lead": pair.leading.name,
            "follow": pair.following.name,
            "by": pair.by,
            "deciders": [
                {
                    "file": decider.record.provenance.file if decider.record.provenance is not None else "",
                    "path": decider.record.provenance.path if decider.record.provenance is not None else "",
                    "inherited": decider.inherited,
                }
                for decider in pair.deciders
            ],
        }
        for pair in resolution.pairs
        if pair.deciders or pair.by
    ]


def built_values(build_out: Path) -> dict:
    """Return the built font's values from the `kern-classes.json` beside it: `present`, and each facing pair whose value is not 0 as `[leading side, following side, by]`."""
    try:
        document = json.loads((Path(build_out) / kern.KERN_CLASSES_JSON).read_text(encoding="utf-8"))
    except OSError, ValueError:
        return {"present": False, "values": []}
    if not isinstance(document, dict) or document.get("format") != kern.KERN_CLASSES_FORMAT:
        return {"present": False, "values": []}
    return {
        "present": True,
        "values": [
            list(row)
            for row in document.get("values", [])
            if isinstance(row, list) and len(row) == 3 and row[2]
        ],
    }


def failure_payload(message: str) -> dict:
    """Return `GET /kern`'s answer when it cannot be computed: no inventory, tables or values known, and `live.error` carrying `message`."""
    return {
        "format": VALUES_FORMAT,
        "inventory": {"present": False, "stamp": None, "tables_current": None, "manual_current": None},
        "tables": {"inputs": None, "current": None},
        "pass": None,
        "live": {"values": [], "error": {"message": message, "issues": []}},
        "built": {"present": False, "values": []},
        "runes": {},
        "groups": {},
        "journal": {"id": None, "seq": 0, "pending": 0, "dropped": []},
        "apart": {"pairs": [], "stale": [], "error": None},
        "decided": {"facing": {}, "letters": {}},
        "tried": {"facing": {}, "letters": {}},
        "holds": [],
        "feed": {"kept": [], "stale": [], "error": None},
        "accepted": {"present": False, "taken_at": None, "values": [], "error": None},
        "approved": {"pairs": [], "stale": [], "error": None},
    }


def _block_errors(where: str, block: object) -> list[str]:
    """Return every way `block`, the kern block an answer holds at `where`, breaks its shape (`check_values_payload`)."""
    if not (
        isinstance(block, dict)
        and isinstance(block.get("file"), str)
        and isinstance(block.get("text"), str)
        and block.get("sha256") == hashlib.sha256(block["text"].encode()).hexdigest()
        and (block.get("refusal") is None or isinstance(block.get("refusal"), str))
        and isinstance(block.get("records"), list)
    ):
        return [
            f"{where} must hold its file, its block's text and that text's sha256, its refusal or null, and its records"
        ]
    errors: list[str] = []
    for number, record in enumerate(block["records"]):
        sides = record.get("sides") if isinstance(record, dict) else None
        if not (
            isinstance(record, dict)
            and isinstance(record.get("path"), str)
            and isinstance(record.get("by"), int)
            and isinstance(record.get("text"), str)
            and (record.get("why") is None or isinstance(record.get("why"), str))
            and (record.get("line") is None or isinstance(record.get("line"), str))
            and (sides is None or (isinstance(sides, list) and len(sides) == 2))
            and isinstance(record.get("narrow"), bool)
        ):
            errors.append(
                f"{where}.records[{number}] must hold its path, value, text, why, line, sides and narrow"
            )
    return errors


def check_values_payload(payload: object) -> list[str]:
    """Return every way `payload` breaks `GET /kern`'s shape, the module docstring's; an empty list means it holds. The app's node tests read a fixture this checks (`engine/review/fixtures/kern-values.json`)."""
    errors: list[str] = []
    if not isinstance(payload, dict):
        return ["the payload is not a JSON object"]
    if payload.get("format") != VALUES_FORMAT:
        errors.append(f"format is {payload.get('format')!r}, not {VALUES_FORMAT!r}")
    inventory = payload.get("inventory")
    if not isinstance(inventory, dict) or not isinstance(inventory.get("present"), bool):
        errors.append("inventory must say whether the file is there")
    elif inventory["present"] and not isinstance(inventory.get("stamp"), dict):
        errors.append("a present inventory must carry its stamp")
    tables = payload.get("tables")
    if not isinstance(tables, dict) or tables.get("current") not in (True, False, None):
        errors.append("tables must say whether they are current, or null when unknown")
    pass_holder = payload.get("pass")
    if pass_holder is not None and not isinstance(pass_holder, dict):
        errors.append("pass must be null or name the pass's pid")
    live = payload.get("live")
    if not isinstance(live, dict) or not isinstance(live.get("values"), list):
        errors.append("live must hold its values")
    else:
        for number, value in enumerate(live["values"]):
            if not (
                isinstance(value, dict)
                and isinstance(value.get("lead"), str)
                and isinstance(value.get("follow"), str)
                and isinstance(value.get("by"), int)
                and isinstance(value.get("deciders"), list)
            ):
                errors.append(f"live.values[{number}] must name two sides, a value and its deciders")
        error = live.get("error")
        if error is not None and (not isinstance(error, dict) or not isinstance(error.get("message"), str)):
            errors.append("live.error must be null or carry a message")
    built = payload.get("built")
    if (
        not isinstance(built, dict)
        or not isinstance(built.get("present"), bool)
        or not isinstance(built.get("values"), list)
    ):
        errors.append("built must say whether kern-classes.json is there and hold its values")
    runes = payload.get("runes")
    if not isinstance(runes, dict):
        errors.append("runes must map each rune to its kern block")
    else:
        for name, block in runes.items():
            errors += _block_errors(f"runes.{name}", block)
    groups = payload.get("groups")
    if not isinstance(groups, dict):
        errors.append("groups must map each kern group to its kern block")
    else:
        for name, block in groups.items():
            errors += _block_errors(f"groups.{name}", block)
            members = block.get("members") if isinstance(block, dict) else None
            if not isinstance(members, list) or not all(isinstance(member, str) for member in members):
                errors.append(f"groups.{name} must list its members")
    journal = payload.get("journal")
    if (
        not isinstance(journal, dict)
        or not (journal.get("id") is None or isinstance(journal.get("id"), str))
        or not isinstance(journal.get("seq"), int)
        or not isinstance(journal.get("pending"), int)
        or not isinstance(journal.get("dropped"), list)
    ):
        errors.append("journal must give its id, its last seq, its pending count and its dropped requests")
    apart = payload.get("apart")
    if (
        not isinstance(apart, dict)
        or not isinstance(apart.get("pairs"), list)
        or not all(isinstance(key, str) for key in apart["pairs"])
        or not isinstance(apart.get("stale"), list)
        or not (apart.get("error") is None or isinstance(apart.get("error"), str))
    ):
        errors.append(
            "apart must list the facing pairs marked apart, the stale ones, and why the marks cannot be read or null"
        )
    decided = payload.get("decided")
    if not isinstance(decided, dict) or not all(
        isinstance(decided.get(kind), dict)
        and all(isinstance(key, str) and is_pixels(by) for key, by in decided[kind].items())
        for kind in (kern_writer.FACING, kern_writer.LETTERS)
    ):
        errors.append("decided must map the facing pairs and the letters set by hand to their values")
    tried = payload.get("tried")
    if not isinstance(tried, dict) or not all(
        isinstance(tried.get(kind), dict)
        and all(
            isinstance(key, str) and isinstance(tries, list) and all(is_pixels(by) for by in tries)
            for key, tries in tried[kind].items()
        )
        for kind in (kern_writer.FACING, kern_writer.LETTERS)
    ):
        errors.append(
            "tried must map the facing pairs and the letters to the other values set on them by hand"
        )
    holds = payload.get("holds")
    if not isinstance(holds, list) or not all(isinstance(key, str) for key in holds):
        errors.append("holds must list the facing pairs a record only keeps where they are")
    feed = payload.get("feed")
    if (
        not isinstance(feed, dict)
        or not isinstance(feed.get("kept"), list)
        or not all(is_kept_answer(entry) for entry in feed["kept"])
        or not isinstance(feed.get("stale"), list)
        or not all(isinstance(key, str) for key in feed["stale"])
        or not (feed.get("error") is None or isinstance(feed.get("error"), str))
    ):
        errors.append(
            "feed must list the kept answers, each with its two sides, its value, the suggested one and its time, the stale ones, and why the answers cannot be read or null"
        )
    accepted = payload.get("accepted")
    if (
        not isinstance(accepted, dict)
        or not isinstance(accepted.get("present"), bool)
        or not (accepted.get("taken_at") is None or isinstance(accepted.get("taken_at"), str))
        or not isinstance(accepted.get("values"), list)
        or not all(
            isinstance(row, list)
            and len(row) == 3
            and isinstance(row[0], str)
            and isinstance(row[1], str)
            and is_pixels(row[2])
            for row in accepted["values"]
        )
        or not (accepted.get("error") is None or isinstance(accepted.get("error"), str))
    ):
        errors.append(
            "accepted must say whether the accepted build is there, when it was taken, its values as two sides and a value each, and why they cannot be read or null"
        )
    approved = payload.get("approved")
    if (
        not isinstance(approved, dict)
        or not isinstance(approved.get("pairs"), list)
        or not all(kern_changes.is_approval(entry) for entry in approved["pairs"])
        or not isinstance(approved.get("stale"), list)
        or not all(isinstance(key, str) for key in approved["stale"])
        or not (approved.get("error") is None or isinstance(approved.get("error"), str))
    ):
        errors.append(
            "approved must list the approved changes, each with its two sides, its value, the accepted one and its time, the stale ones, and why they cannot be read or null"
        )
    return errors


def names_pair(pair: object) -> bool:
    """Return whether `pair` names a leading and a following side."""
    return (
        isinstance(pair, dict) and isinstance(pair.get("lead"), str) and isinstance(pair.get("follow"), str)
    )


def is_answer(pair: object) -> bool:
    """Return whether `pair` names two sides, the value kept and the value suggested, as `POST /kern/feed` takes an answer to keep."""
    return (
        isinstance(pair, dict)
        and names_pair(pair)
        and is_pixels(pair.get("by"))
        and is_pixels(pair.get("suggested"))
    )


def is_change(pair: object) -> bool:
    """Return whether `pair` names two sides, a value and the accepted build's, as `POST /kern/approve` takes a change to approve."""
    return (
        isinstance(pair, dict)
        and names_pair(pair)
        and is_pixels(pair.get("by"))
        and is_pixels(pair.get("was"))
    )


def is_kept_answer(entry: object) -> bool:
    """Return whether `entry` is an answer as `feed.json` and `GET /kern` hold it: one `is_answer` takes, with its time."""
    return isinstance(entry, dict) and is_answer(entry) and isinstance(entry.get("time"), str)


def _marks_text(document: dict) -> str:
    """Return a marks file's text."""
    return json.dumps(document, indent=1, ensure_ascii=False) + "\n"


def _text_or_none(path: Path) -> str | None:
    """Return a file's text as its bytes hold it, or None when there is no such file. Bytes that are no UTF-8 read as a text no record holds."""
    try:
        return path.read_bytes().decode("utf-8", errors="surrogateescape")
    except FileNotFoundError:
        return None


def pair_key(pair: Mapping[str, str]) -> str:
    """Return the `lead|follow` key of a facing pair given by its two sides."""
    return f"{pair['lead']}|{pair['follow']}"


class MarksUnreadable(Exception):
    """A marks file under `var/kern` (`apart.json`, `feed.json` or `approved.json`) is there but cannot be read; nothing replaces it until it is fixed or removed."""


class DeltaInvalid(ValueError):
    """A `POST /kern` body that is not a delta, or a `POST /kern/answer` body that is not an answer; answered with 400."""


class Refused(Exception):
    """A write that changes nothing: `status` is `refused` (422, the build would refuse the result or the writer cannot write it), `conflict` (409, the block is not the one the request was made against), `nothing` (200, nothing to undo), or `error` (500, a file could not be written). `issues` holds the build's messages as `[code, text]` pairs, `block` the block as it stands for a conflict, and `pairs` the facing pairs that keep an answer from being written."""

    def __init__(
        self, status: str, message: str, issues=(), block: dict | None = None, pairs: list[dict] | None = None
    ):
        super().__init__(message)
        self.status = status
        self.message = message
        self.issues = [list(issue) for issue in issues]
        self.block = block
        self.pairs = pairs

    @property
    def code(self) -> int:
        return {"refused": 422, "conflict": 409, "nothing": 200, "error": 500}.get(self.status, 422)


@dataclass(frozen=True)
class EditSet:
    """One set of a delta: the record it names (`scope`), the value or None to drop it, the block's sha256 it was made against (empty in an answer), the note to store, None to leave the record's as it is, and whether the record only keeps a pair where it is, which only an answer's can."""

    scope: kern_writer.Scope
    by: int | None
    base: str
    why: str | None
    hold: bool = False

    @property
    def record(self) -> tuple:
        """The record the set names, as its owner and its keys: a facing pair of two whole runes and their letters name one."""
        return (self.scope.rune, self.scope.own, self.scope.right)


def _parse_set(raw: object, where: str, *, based: bool) -> EditSet:
    """Return the set `raw`, which the error names as `where`: one of a delta, which has a `base`, or one of an answer, which has none and may be a hold."""
    if not isinstance(raw, dict):
        raise DeltaInvalid(f"{where} is not an object")
    lead, follow = raw.get("lead"), raw.get("follow")
    if not isinstance(lead, str) or not isinstance(follow, str):
        raise DeltaInvalid(f"{where} must name its lead and its follow")
    if raw.get("scope") == kern_writer.LETTERS:
        if not (RUNE_NAME.match(lead) and RUNE_NAME.match(follow)):
            raise DeltaInvalid(f"{where}: a letters scope names two runes, not {lead!r} and {follow!r}")
        scope = kern_writer.letters_scope(lead, follow)
    elif raw.get("scope") == kern_writer.FACING:
        try:
            scope = kern_writer.facing_scope(lead, follow)
        except ValueError as error:
            raise DeltaInvalid(f"{where}: {error}") from None
    elif raw.get("scope") == kern_writer.GROUP:
        if not GROUP_NAME.match(lead):
            raise DeltaInvalid(f"{where}: a group scope's lead is a kern group's name, not {lead!r}")
        try:
            scope = kern_writer.group_scope(lead, follow)
        except ValueError as error:
            raise DeltaInvalid(f"{where}: {error}") from None
    else:
        raise DeltaInvalid(f"{where}: scope is letters, facing or group, not {raw.get('scope')!r}")
    by = raw.get("by", ...)
    if not (by is None or is_pixels(by)):
        raise DeltaInvalid(
            f"{where}: by is a whole number of pixels from -{BY_LIMIT} to {BY_LIMIT}, or null to drop the record"
        )
    base = raw.get("base") if based else ""
    if not isinstance(base, str) or (based and not SHA256.match(base)):
        raise DeltaInvalid(f"{where}: base is the sha256 of the kern block the change was made against")
    why = raw.get("why")
    if why is not None and (not isinstance(why, str) or "\n" in why or "\r" in why):
        raise DeltaInvalid(f"{where}: why is one line of text")
    if by is None and why:
        raise DeltaInvalid(f"{where}: a record that is dropped keeps no note")
    hold = False if based else raw.get("hold", False)
    if not isinstance(hold, bool) or (hold and by is None):
        raise DeltaInvalid(f"{where}: hold is true or false, and a record that is dropped holds no pair")
    return EditSet(scope, by, base, why, hold)


def parse_delta(body: object) -> list[EditSet]:
    """Return a `POST /kern` body's sets, or raise `DeltaInvalid` naming what is wrong with it. Every set of one delta edits one rune file."""
    if not isinstance(body, dict) or not isinstance(body.get("sets"), list) or not body["sets"]:
        raise DeltaInvalid('a kern delta is {"sets": [...]} with at least one set')
    sets = [_parse_set(raw, f"sets[{number}]", based=True) for number, raw in enumerate(body["sets"])]
    if len({one.scope.rune for one in sets}) > 1:
        raise DeltaInvalid(
            "every set of one delta edits the same rune file, or the same mark's or group's list"
        )
    return sets


@dataclass(frozen=True)
class Answer:
    """One answer of the kerning feed: its `id`, the values its facing pairs had and are to have (`pairs`, by the names of their two sides), its sets, the answers to keep, and the body as the route took it."""

    id: str
    pairs: dict[tuple[str, str], tuple[int, int]]
    sets: list[EditSet]
    keep: list[dict]
    body: dict


def parse_answer(body: object) -> Answer:
    """Return a `POST /kern/answer` body's answer, or raise `DeltaInvalid` naming what is wrong with it."""
    if not isinstance(body, dict) or not isinstance(body.get("id"), str) or not ANSWER_ID.match(body["id"]):
        raise DeltaInvalid(
            'an answer is {"id", "pairs": [...], "sets": [...], "keep": [...]}, its id 1 to 128 printable ASCII characters with no space'
        )
    raw_pairs, raw_sets, keep = (body.get(part, []) for part in ("pairs", "sets", "keep"))
    if not all(isinstance(part, list) and len(part) <= PAIRS_LIMIT for part in (raw_pairs, raw_sets, keep)):
        raise DeltaInvalid(f"pairs, sets and keep are lists of at most {PAIRS_LIMIT}")
    if not raw_sets and not keep:
        raise DeltaInvalid("an answer has at least one set or one value to keep")
    pairs: dict[tuple[str, str], tuple[int, int]] = {}
    for number, pair in enumerate(raw_pairs):
        if not names_pair(pair) or not is_pixels(pair.get("from")) or not is_pixels(pair.get("to")):
            raise DeltaInvalid(
                f"pairs[{number}] must name its lead and its follow, and whole numbers of pixels from -{BY_LIMIT} to {BY_LIMIT} for from and to"
            )
        if (pair["lead"], pair["follow"]) in pairs:
            raise DeltaInvalid(f"pairs[{number}] names a pair the answer names already")
        pairs[(pair["lead"], pair["follow"])] = (pair["from"], pair["to"])
    sets = [_parse_set(raw, f"sets[{number}]", based=False) for number, raw in enumerate(raw_sets)]
    if len({one.record for one in sets}) < len(sets):
        raise DeltaInvalid("two sets of the answer name one record")
    if not all(is_answer(pair) for pair in keep) or len({pair_key(pair) for pair in keep}) < len(keep):
        raise DeltaInvalid("keep holds each pair once, with its lead, follow, by and suggested")
    return Answer(body["id"], pairs, sets, keep, body)


@dataclass(frozen=True)
class _Choice:
    """One set as the journal holds it: its event's `seq`, the set, and, for a kern group's and for an answer's, the value it gave each facing pair it reached (`spread`), None for a set that stands for its own scope alone."""

    seq: int
    one: EditSet
    spread: dict[str, int] | None


class Decisions:
    """What the author set by hand (`GET /kern`'s `decided`, `tried` and `holds`), folded from the journal at `path`. The file is read when its signature moves (`file_signature`), and then only from where the last read ended, or from its start when it was replaced or did not grow, so an answer costs one `stat` whatever the journal's size. A line that is not a whole event the fold knows is passed over, and a last line with no newline yet waits for the next read, as in `kern_writer.JournalState`. The caller holds the routes' lock."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._signature: Signature = None
        self._start_over()

    def _start_over(self) -> None:
        self._read_to = 0
        self._sets: dict[tuple, list[_Choice]] = {}
        self._records: dict[int, set[tuple]] = {}
        self._tries: dict[str, dict[str, list[int]]] = {kern_writer.FACING: {}, kern_writer.LETTERS: {}}
        self._decided: dict[str, dict[str, int]] = {kern_writer.FACING: {}, kern_writer.LETTERS: {}}
        self._tried: dict[str, dict[str, list[int]]] = {kern_writer.FACING: {}, kern_writer.LETTERS: {}}
        self._holds: list[str] = []

    def payload(self) -> dict[str, dict[str, int]]:
        """Return `decided`."""
        self._refresh()
        return self._decided

    def tried(self) -> dict[str, dict[str, list[int]]]:
        self._refresh()
        return self._tried

    def holds(self) -> list[str]:
        self._refresh()
        return self._holds

    def _refresh(self) -> None:
        signature = file_signature(self.path)
        if signature == self._signature:
            return
        if (
            signature is None
            or self._signature is None
            or signature[0] != self._signature[0]
            or signature[2] <= self._read_to
        ):
            self._start_over()
        if signature is not None:
            with self.path.open("rb") as handle:
                handle.seek(self._read_to)
                for line in handle:
                    if not line.endswith(b"\n"):
                        break
                    try:
                        event = json.loads(line)
                    except ValueError:
                        event = None
                    if isinstance(event, dict):
                        self._fold(event)
                    self._read_to += len(line)
            self._settle()
        self._signature = signature

    def _fold(self, event: dict) -> None:
        """Take one event: an `applied` event's sets go on top of the ones their records have, and an `undo` takes the sets of the event it names off again, wherever they lie, and leaves their values among the ones tried. No other event changes a file."""
        seq = event.get("seq")
        if not isinstance(seq, int):
            return
        if event.get("event") == "applied":
            try:
                choices = self._choices(seq, event)
            except DeltaInvalid:
                return
            for choice in choices:
                self._sets.setdefault(choice.one.record, []).append(choice)
                self._records.setdefault(seq, set()).add(choice.one.record)
                if choice.one.hold:
                    continue
                scope, by = choice.one.scope, choice.one.by
                if choice.spread is not None:
                    for key, value in choice.spread.items():
                        self._try(kern_writer.FACING, key, value)
                elif by is not None:
                    self._try(scope.kind, _scope_key(scope), by)
        elif event.get("event") == "undo" and isinstance(event.get("undoes"), int):
            for record in self._records.pop(event["undoes"], ()):
                self._sets[record] = [entry for entry in self._sets[record] if entry.seq != event["undoes"]]

    def _try(self, kind: str, key: str, by: int) -> None:
        tries = self._tries[kind].setdefault(key, [])
        if by not in tries:
            tries.append(by)

    def _choices(self, seq: int, event: dict) -> list[_Choice]:
        """Return an `applied` event's sets, a kern group's and an answer's with the value each gave the facing pairs the event says it reached: its own, or, for an answer's set that drops a record, the one the answer gives the pair. Raises `DeltaInvalid` for an event whose sets do not read."""
        given: dict[str, int] = {}
        spreads = "answer" in event
        if spreads:
            answer = parse_answer(event["answer"])
            sets = answer.sets
            given = {"|".join(pair): to for pair, (was, to) in answer.pairs.items() if was != to}
        else:
            sets = parse_delta(event.get("delta"))
        reaches = event.get("reaches")
        if not isinstance(reaches, list) or len(reaches) != len(sets):
            reaches = [[]] * len(sets)
        choices = []
        for one, keys in zip(sets, reaches):
            spread = None
            if spreads or one.scope.group is not None:
                reached = [key for key in keys if isinstance(key, str)] if isinstance(keys, list) else []
                if one.by is None:
                    spread = {key: given[key] for key in reached if key in given}
                else:
                    spread = dict.fromkeys(reached, one.by)
            choices.append(_Choice(seq, one, spread))
        held = event.get("held")
        for one in held if isinstance(held, list) else ():
            if not isinstance(one, dict):
                raise DeltaInvalid("held lists objects")
            kept = _parse_set({"scope": kern_writer.FACING, "hold": True, **one}, "held", based=False)
            assert kept.by is not None
            choices.append(_Choice(seq, kept, {_scope_key(kept.scope): kept.by}))
        return choices

    def _settle(self) -> None:
        """Work out `decided`, `tried` and `holds` from the sets that stand. A record's newest set that is no hold speaks for its scope, or for the pairs it reached; an older one speaks for the pairs it reached and the newer ones did not, back to a set that dropped the record. A pair takes the newest of what speaks for it. A hold at another value than the pair's or its record's last one set by hand takes that one's place."""
        facing: dict[str, tuple[int, int]] = {}
        letters: dict[str, tuple[int, int]] = {}
        spread: dict[str, tuple[int, int]] = {}
        held: dict[str, tuple[int, int]] = {}
        for choices in self._sets.values():
            if choices and choices[-1].one.hold:
                for key, by in (choices[-1].spread or {}).items():
                    held[key] = max(held.get(key, (0, 0)), (choices[-1].seq, by))
            seen: set[str] = set()
            for choice in reversed(choices):
                scope, by = choice.one.scope, choice.one.by
                if choice.one.hold:
                    continue
                if choice.spread is None:
                    if by is not None:
                        own = facing if scope.kind == kern_writer.FACING else letters
                        own[_scope_key(scope)] = (choice.seq, by)
                    break
                for key, value in choice.spread.items():
                    if key not in seen:
                        seen.add(key)
                        spread[key] = max(spread.get(key, (0, 0)), (choice.seq, value))
                if by is None:
                    break
        for key, (seq, by) in spread.items():
            if seq > max(facing.get(key, (0, 0))[0], letters.get(_letters_key(key), (0, 0))[0]):
                facing[key] = (seq, by)
                letters.pop(key, None)
        holds = []
        for key, (seq, by) in held.items():
            own = facing if key in facing else letters
            chosen = own.get(key if own is facing else _letters_key(key))
            if chosen is not None and (chosen[1] == by or (own is facing and chosen[0] > seq)):
                continue
            facing.pop(key, None)
            letters.pop(key, None)
            holds.append(key)
        self._decided = {
            kern_writer.FACING: {key: by for key, (_seq, by) in facing.items()},
            kern_writer.LETTERS: {key: by for key, (_seq, by) in letters.items()},
        }
        self._tried = {
            kind: {
                key: others
                for key, tries in scopes.items()
                if (others := [by for by in tries if by != self._decided[kind].get(key)])
            }
            for kind, scopes in self._tries.items()
        }
        self._holds = sorted(holds)


def _scope_key(scope: kern_writer.Scope) -> str:
    """Return the `lead|follow` key of a scope's two names."""
    return scope.label.replace(" | ", "|")


def _letters_key(key: str) -> str:
    """Return the key of the two runes of a facing pair's `lead|follow` key."""
    return "|".join(side.partition("[")[0] for side in key.split("|"))


@dataclass(frozen=True)
class _Context:
    """What an edit is checked against: the spec on disk, the table, the minted glyphs, the overlay's source cells with the glyphs drawn for those no settlement reaches (`kern.overlay_sources`), the resolution of the blocks on disk (None when they do not resolve), and the signature of the table and of the rune files all of it came from."""

    spec: ResolvedSpec
    table: tuple[DecisionTable, JoinTable]
    glyphs: dict[CellId, GlyphRecord]
    overlay: tuple[dict[str, CellId], dict[CellId, GlyphRecord]]
    before: kern.KernResolution | None
    table_key: tuple | None = None
    spec_key: tuple | None = None


def _glyph_where(glyph) -> str:
    """Return the key path of a kern glyph's entry in its glyph file, `glyphs.<key>`, as the spec loader records it on the glyph's drawing (`load_kern_glyphs` in `engine/spec-blood/kern.blood`)."""
    return glyph.record.provenance.partition(":")[2] or f"glyphs.{glyph.name}"


def _glyph_file_where(owner: str, spec: ResolvedSpec) -> str | None:
    """Return the key path of the glyph file's entry whose `kern:` list `owner` names, a kern glyph's or a kern group's of `spec` (`kern_writer.group_owner`), or None for a rune, and for a name `spec` does not hold."""
    group = kern_writer.owner_group(owner)
    if group is not None:
        return f"{spec_load.KERN_GROUPS_KEY}.{group}" if group in spec.kern_groups else None
    return _glyph_where(spec.kern_glyphs[owner]) if owner in spec.kern_glyphs else None


def _relabeled(block, labels: Mapping[str, str]):
    """Return a kern block with each record's provenance file read through `labels`, so a record loaded from a temporary copy names the file it will be written to."""
    return replace(
        block,
        records=tuple(
            (
                replace(
                    record,
                    provenance=Provenance(
                        labels.get(record.provenance.file, record.provenance.file), record.provenance.path
                    ),
                )
                if record.provenance is not None
                else record
            )
            for record in block.records
        ),
    )


def _reached(resolution: kern.KernResolution, named: Mapping[str, object]) -> dict[tuple, list[str]]:
    """Return the `lead|follow` keys of the facing pairs each record that names one follower decides in `resolution`, by the record (`EditSet.record` of a set bound to the spec's kern glyphs). A pair a ligature takes from its trailing component's record is among them only when `named` holds its key, since nobody who set the component's value saw it otherwise."""
    records: dict[int, tuple | None] = {}
    found: dict[tuple, list[str]] = {}
    for pair in resolution.pairs:
        key = f"{pair.leading.name}|{pair.following.name}"
        for decider in pair.deciders:
            one = decider.record
            if id(one) not in records:
                records[id(one)] = _record_key(one)
            record = records[id(one)]
            if record is not None and (not decider.inherited or key in named):
                found.setdefault(record, []).append(key)
    return found


def _record_key(record: KernRecord) -> tuple | None:
    """Return a loaded record's owner and keys as `EditSet.record` gives a set's, or None for one that is no scope's."""
    right = record.right
    names = right.family or right.glyph
    if len(names) != 1 or right.klass is not None or right.except_:
        return None
    path = record.provenance.path if record.provenance is not None else ""
    in_group = path.startswith(f"{spec_load.KERN_GROUPS_KEY}.")
    own = (("stance", record.stance), ("entry", record.entry), ("bitmap", record.bitmap))
    keys = (
        ("family" if right.family else "glyph", names[0]),
        ("stance", right.stance),
        ("exit", right.exit),
        ("bitmap", right.bitmap),
    )
    return (
        kern_writer.group_owner(record.rune) if in_group else record.rune,
        tuple((key, value) for key, value in own if value is not None),
        tuple((key, value) for key, value in keys if value is not None),
    )


def _wider(one: EditSet, other: EditSet, spec: ResolvedSpec) -> bool:
    """Return whether a pair that `other`'s record decides could take `one`'s without it: `one` names no key `other` does not, and is in the same list, in the list of the letter `other`'s ligature ends in, or in the list of a group that holds `other`'s mark or its group's marks."""
    wide, narrow = one.scope, other.scope
    if one.record == other.record or not set(wide.right) <= set(narrow.right):
        return False
    if wide.rune == narrow.rune:
        return set(wide.own) <= set(narrow.own)
    if wide.group is None:
        return narrow.rune.endswith(f"_{wide.rune}")
    marks = spec.kern_groups[narrow.group].glyphs if narrow.group is not None else (narrow.rune,)
    return set(marks) < set(spec.kern_groups[wide.group].glyphs) or (
        narrow.group is None and narrow.rune in spec.kern_groups[wide.group].glyphs
    )


def _why_pairs(reason: str, pairs: Iterator[tuple[tuple[str, str], int | None, int | None]]) -> list[dict]:
    """Return the `pairs` of an answer's refusal for one reason: each pair's sides, the value the answer wants for it and the one it has or would have."""
    return [
        {"lead": lead, "follow": follow, "reason": reason, "want": want, "value": value}
        for (lead, follow), want, value in pairs
    ]


def _pair_list(pairs: list[dict]) -> str:
    """Return the first pairs of a refusal, for its message."""
    named = ", ".join(f"{one['lead']} | {one['follow']}" for one in pairs[:3])
    return named if len(pairs) <= 3 else f"{named} and {len(pairs) - 3} more"


def _pair_values(resolution: kern.KernResolution) -> dict[tuple[str, str], int]:
    return {(pair.leading.name, pair.following.name): pair.by for pair in resolution.pairs}


def _member_values(resolution: kern.KernResolution | None) -> dict[tuple[CellId, CellId], int]:
    if resolution is None:
        return {}
    return {member: pair.by for pair in resolution.pairs for member in pair.members}


@dataclass(frozen=True)
class _Held:
    """One owner's kern block as an answer finds it: its file, the file's label and text, the block where the text holds it, and its records."""

    path: Path
    file: str
    text: str
    located: kern_writer.Located
    records: list


def _block_change(owner: str, file: str, before: str, after: str) -> dict:
    """Return a changed block as an answer's journal event holds it."""
    return {
        "rune": owner,
        "file": file,
        "before": before,
        "after": after,
        "before_sha256": kern_writer.block_sha(before),
        "after_sha256": kern_writer.block_sha(after),
    }


@dataclass(frozen=True)
class LiveFont:
    """The After font as the app's preview box draws it (`KernRoutes.live_font`): its bytes, an ETag over them, whose kern values it carries (`"live"`, or `"built"` when the live values could not go into it), and why not, when they could not."""

    etag: str
    body: bytes
    values: str
    reason: str | None = None


def with_live_kern(
    source: bytes, resolution: kern.KernResolution, glyphs: Mapping[CellId, GlyphRecord]
) -> bytes:
    """Return the font `source` with its rune kern lookups recompiled from `resolution` as the build writes them, every other table as it stands, through the build binary's kern request (`compile_exec.with_kern`, `engine/build-blood/kern_compile.blood`), which plans the lookup from the resolution, and which runs the binary a build left and builds none. Raises `compile_exec.FontCompileError` for a font or a resolution the binary refuses, and `build_exec.RunError` for a binary that is missing or gives no answer."""
    return compile_exec.with_kern(source, kern.lookup_document(resolution, glyphs))


def _settled(post: Callable[[KernRoutes, object], tuple[int, dict]]) -> Callable:
    """Wrap a `POST`'s method so that a change that was cut short is settled before it runs, or refuses it (`KernRoutes._unsettled_reply`)."""

    @functools.wraps(post)
    def settled(self: KernRoutes, body: object) -> tuple[int, dict]:
        return self._unsettled_reply() or post(self, body)

    return settled


class KernRoutes:
    """The state behind the routes: where to read and write, the cached table, spec, glyphs, resolution, answer and preview font, the time the tables' currency was last computed, the journal, and the thread the writes run on. `tables_inputs` gives the stamp the sources on disk would give the tables (`run_build.tables_inputs` by default)."""

    def __init__(
        self,
        repo_root: Path,
        build_out: Path,
        tables_inputs: Callable[[], str] | None = None,
        *,
        runes_dir: Path | None = None,
        glyphs_path: Path | None = None,
    ) -> None:
        self.repo_root = Path(repo_root)
        self.build_out = Path(build_out)
        self.runes_dir = Path(runes_dir) if runes_dir is not None else self.repo_root / "glyph_data" / "runes"
        self.glyphs_path = (
            Path(glyphs_path)
            if glyphs_path is not None
            else self.repo_root / spec_load.DEFAULT_KERN_GLYPHS_PATH.relative_to(spec_load.REPO_ROOT)
        )
        self.registry = self.repo_root / "glyph_data" / "script.yaml"
        self.schema_dir = self.repo_root / "engine" / "schema"
        self.pass_lock = self.repo_root / "var" / "cycle" / "pass.lock"
        self.allow_path = self.repo_root / "engine" / "contact-allow.yaml"
        self.journal = kern_writer.Journal(self.repo_root / "var" / "kern")
        self.apart_path = self.repo_root / "var" / "kern" / APART_NAME
        self.feed_path = self.repo_root / "var" / "kern" / FEED_NAME
        self.approved_path = self.repo_root / kern_changes.APPROVED_RELATIVE
        self.snapshot_home = self.repo_root / kern_changes.SNAPSHOT_HOME
        self._accepted: tuple[tuple, kern_changes.Accepted] | None = None
        self.unfinished_path = self.repo_root / "var" / "kern" / UNFINISHED_NAME
        self._unsettled: Signature = None
        self._decisions = Decisions(self.journal.path)
        self._pair_keys: tuple[kern.KernResolution, frozenset[str]] | None = None
        self._tables_inputs = tables_inputs
        self._lock = threading.Lock()
        self._table_key: tuple | None = None
        self._table: tuple[DecisionTable, JoinTable] | None = None
        self._table_stamp: str | None = None
        self._table_error: str | None = None
        self._spec_key: tuple | None = None
        self._spec: ResolvedSpec | None = None
        self._spec_error: str | None = None
        self._live_key: tuple | None = None
        self._live: dict | None = None
        self._resolved: tuple[dict, tuple[dict, dict], kern.KernResolution | None] | None = None
        self._current: tuple[float, str | None, bool | None] | None = None
        self._inventory: tuple[Signature, bytes | None, dict | None] | None = None
        self._future = None
        self._writes = ThreadPoolExecutor(max_workers=1, thread_name_prefix="kern-write")
        self._draining = None
        self._busy: dict[int, int] = {}
        self._font_lock = threading.Lock()
        self._font: tuple[tuple, LiveFont] | None = None

    def _source_inputs(self) -> str:
        if self._tables_inputs is not None:
            return self._tables_inputs()
        from engine.pipeline import run_build

        return run_build.tables_inputs()

    def _table_paths(self) -> list[Path]:
        # A table build deletes the head file before its kernel writes a join table, and puts a new one in place just before the head that records it.
        return [
            table_module.windows_head_path(self.build_out),
            table_module.windows_head_file(self.build_out),
            table_module.joins_path(self.build_out),
        ]

    def table(self) -> tuple[tuple[DecisionTable, JoinTable] | None, str | None, str | None]:
        """Return the table as the build's kern stage reads it, `every-set` (`table.TABLE`): its windows head's cells and beside lists with their masks paired with its join table and the join rows' masks; its stamp; and the reason it cannot be read, reading it again only when one of its files moved."""
        key = tuple(file_signature(path) for path in self._table_paths())
        if key != self._table_key:
            self._table = None
            self._table_stamp = None
            self._table_error = None
            try:
                stamp, decision = table_module.read_windows_head(self.build_out, cells_only=True)
                joins = table_module.read_join_tsv(table_module.joins_path(self.build_out))
                self._table = (decision, joins)
                self._table_stamp = stamp
            except Exception as error:
                self._table_error = f"the table {table_module.TABLE} under {self.build_out} cannot be read ({type(error).__name__}: {error}); run the build"
            self._table_key = key
        return self._table, self._table_stamp, self._table_error

    def _spec_paths(self) -> list[Path]:
        return [
            *sorted(self.runes_dir.glob("*.yaml")),
            self.registry,
            self.glyphs_path,
            *sorted(self.schema_dir.glob("*.json")),
        ]

    def _spec_signature(self) -> tuple:
        return tuple((str(path), file_signature(path)) for path in self._spec_paths())

    def _load(self, runes_dir: Path, glyphs_path: Path | None = None) -> ResolvedSpec:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", spec_load.SpecWarning)
            spec = spec_load.load_spec(
                runes_dir, self.registry, self.schema_dir, glyphs_path or self.glyphs_path
            )
            runes = spec_load.switch_runes()
            return spec if runes is None else spec_load.narrowed(spec, runes)

    def spec(self) -> tuple[ResolvedSpec | None, tuple, str | None]:
        """Return the spec the rune files on disk load to, the signature of the files it was loaded from, and the loader's refusal, loading again only when one of those files moved."""
        key = self._spec_signature()
        if key != self._spec_key:
            self._spec = None
            self._spec_error = None
            try:
                self._spec = self._load(self.runes_dir)
            except Exception as error:
                self._spec_error = f"the rune files do not load ({type(error).__name__}: {error})"
            self._spec_key = key
        return self._spec, key, self._spec_error

    def live(self) -> dict:
        """Return the `live` part of the answer: the values the rune files on disk resolve to over the table on disk, or the reason they do not. It is kept until a rune file or the table moves, but for a program's failure (`PROGRAM_FAILURES`: missing, not the one its sources build, killed, no answer in time), which the next call tries again."""
        table, _stamp, table_error = self.table()
        spec, spec_key, spec_error = self.spec()
        key = (self._table_key, spec_key)
        if key == self._live_key and self._live is not None:
            return self._live
        self._resolved = None
        keep = True
        if table is None or spec is None:
            live = {"values": [], "error": {"message": table_error or spec_error or "", "issues": []}}
        else:

            try:
                drawn = minting.draw(spec, minting.reachable_cells(spec, table[0]), build=False)
                glyphs = drawn.glyphs["cells"]
                overlay = (drawn.ss10_sources, drawn.glyphs["realized"])
                self._resolved = (glyphs, overlay, None)
                resolution = kern.resolve(spec, table, glyphs, build=False, overlay=overlay)
                self._resolved = (glyphs, overlay, resolution)
                live = {"values": live_values(resolution), "error": None}
            except kern.KernError as error:
                live = {
                    "values": [],
                    "error": {
                        "message": "the kern blocks on disk do not resolve over the table on disk",
                        "issues": [list(issue) for issue in error.issues],
                    },
                }
            except PROGRAM_FAILURES as error:
                keep = False
                live = {
                    "values": [],
                    "error": {
                        "message": f"a program that draws the glyphs or resolves the kern blocks did not answer ({type(error).__name__}: {error})",
                        "issues": [],
                    },
                }
            except Exception as error:
                live = {
                    "values": [],
                    "error": {
                        "message": f"the rune files on disk do not resolve over the table on disk, which the next build replaces ({type(error).__name__}: {error})",
                        "issues": [],
                    },
                }
        self._live_key = key if keep else None
        self._live = live
        return live

    def live_font(self, source: Path, prepare: Callable[[bytes], bytes] = lambda body: body) -> LiveFont:
        """Return the font at `source`, the corpus's After font, as the preview box draws it: with its rune kern lookup rebuilt from the live values (`with_live_kern`), or as it is, with why, when the live values do not resolve or cannot go into it; either way passed through `prepare` (the server's namer-dot stand-in). An answer that follows from the inputs, a preview that compiled or one the inputs refuse (the kern code does not compile, the binary refuses the font's shape), is kept until `source`'s inode, mtime or size or the live values' key moves, so it is rebuilt once a kern edit or a land; one the binary or its run failed (`build_exec.RunError`: missing, not the one its sources build, relinking, killed, no answer within `compile_exec.KERN_TIMEOUT_S`) is answered and not kept, so the next request tries again. A request made while the font is built waits for it, at most the kern request's bound."""
        with self._font_lock:
            stat = source.stat()
            with self._lock:
                live = self.live()
                resolved = self._resolved
                key = (stat.st_ino, stat.st_mtime_ns, stat.st_size, self._live_key)
            if self._font is not None and self._font[0] == key:
                return self._font[1]
            body = source.read_bytes()
            reason = None
            keep = True
            glyphs, _ss10, resolution = resolved if resolved is not None else ({}, {}, None)
            if live.get("error"):
                reason = f"the live kern values do not resolve: {live['error']['message']}"
                keep = key[3] is not None
            elif resolution is None:
                reason = "the live kern values were not computed"
            else:
                try:
                    body = with_live_kern(body, resolution, glyphs)
                except build_exec.RunError as error:
                    reason = f"the build binary could not recompile the kern lookups ({type(error).__name__}: {error})"
                    keep = False
                except Exception as error:
                    reason = f"the live kern values cannot go into the After font ({type(error).__name__}: {error})"
            body = prepare(body)
            font = LiveFont(
                hashlib.sha256(body).hexdigest()[:32], body, "built" if reason else "live", reason
            )
            self._font = (key, font) if keep else None
            return font

    def tables_current(self, stamp: str | None, recheck: bool = True) -> bool | None:
        """Return whether `stamp`, the tables' stamp, is the one the sources on disk give, recomputing that at most every `TABLES_TTL_S` seconds, or only when it was never computed for `stamp` when `recheck` is false, or None when there are no tables."""
        if stamp is None:
            return None
        now = time.monotonic()
        stale = recheck and self._current is not None and now - self._current[0] >= TABLES_TTL_S
        if self._current is None or self._current[1] != stamp or stale:
            try:
                current: bool | None = self._source_inputs() == stamp
            except Exception:
                current = None
            self._current = (now, stamp, current)
        return self._current[2]

    def inventory_bytes(self) -> bytes | None:
        """Return the inventory's bytes as the build wrote them, or None when there is none, reading the file again only when it moved."""
        return self._read_inventory()[1]

    def _read_inventory(self) -> tuple[Signature, bytes | None, dict | None]:
        path = self.build_out / kern_inventory.KERN_INVENTORY_JSON
        signature = file_signature(path)
        if self._inventory is None or self._inventory[0] != signature:
            try:
                body = path.read_bytes()
            except OSError:
                body = None
            stamp = None
            if body is not None:
                try:
                    document = json.loads(body)
                    stamp = document.get("stamp") if isinstance(document, dict) else None
                except ValueError:
                    stamp = None
            self._inventory = (signature, body, stamp if isinstance(stamp, dict) else None)
        return self._inventory

    def pass_holder(self) -> str | None:
        """Return the pid of the pass holding the pass lock, or None while it is free or held by this server's own write."""
        holder = store_lock.holder(self.pass_lock)
        return None if holder == str(os.getpid()) else holder

    def values_payload(self, recheck: bool = True) -> dict:
        """Return `GET /kern`'s answer, as the module docstring lays it out. An exception while it is computed comes back as the same document with `live.error` naming it (`failure_payload`), never as a server error, so the view shows what went wrong and keeps polling. A write's reply passes `recheck` false, so it does not wait for the tables' currency, which `GET /kern` keeps current (`tables_current`)."""
        with self._lock:
            try:
                return self._values_payload(recheck)
            except Exception as error:
                return failure_payload(
                    f"the server could not compute the kern values ({type(error).__name__}: {error})"
                )

    def _values_payload(self, recheck: bool = True) -> dict:
        live = self.live()
        _table, stamp, _error = self.table()
        _signature, body, inventory_stamp = self._read_inventory()
        pages = kern_inventory.read_manual_pages(self.repo_root)
        glyph_names = kern_inventory.read_glyph_name_map(
            Path(self.repo_root) / kern_inventory.GLYPH_NAMES_LABEL
        )
        holder = self.pass_holder()
        return {
            "format": VALUES_FORMAT,
            "inventory": {
                "present": body is not None,
                "stamp": inventory_stamp,
                "tables_current": (
                    None
                    if inventory_stamp is None or stamp is None
                    else inventory_stamp.get("tables") == stamp
                ),
                "manual_current": (
                    None
                    if inventory_stamp is None
                    else inventory_stamp.get("manual") == kern_inventory.sources_digest(pages, glyph_names)
                ),
            },
            "tables": {"inputs": stamp, "current": self.tables_current(stamp, recheck)},
            "pass": None if holder is None else {"pid": holder},
            "live": live,
            "built": built_values(self.build_out),
            "runes": rune_blocks(self._spec, self.runes_dir, self.repo_root, self.glyphs_path),
            "groups": group_blocks(self._spec, self.repo_root, self.glyphs_path),
            "journal": self.journal.summary(),
            "apart": self.apart(),
            "decided": self._decisions.payload(),
            "tried": self._decisions.tried(),
            "holds": self._decisions.holds(),
            "feed": self.feed(),
            "accepted": self.accepted(),
            "approved": self.approved(),
        }

    def values_bytes(self) -> bytes:
        return json.dumps(self.values_payload(), ensure_ascii=False).encode()

    def values_future(self):
        """Return the computation of `GET /kern`'s answer in the server's executor, shared by every request made while it runs."""
        from tornado.ioloop import IOLoop

        if self._future is None:
            future = IOLoop.current().run_in_executor(None, self.values_bytes)

            def done(_finished) -> None:
                self._future = None

            future.add_done_callback(done)
            self._future = future
        return self._future

    # The apart marks, the feed's kept answers and the approved changes.

    def _marks(
        self, path: Path, document_format: str, field: str, what: str, is_mark: Callable[[object], bool]
    ) -> list[Any]:
        """Return the marks a marks file lists under `field`, each of which `is_mark` must take, none when the file is missing. A file that is there but cannot be read raises `MarksUnreadable`, so no write replaces it."""
        try:
            text = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return []
        except OSError as error:
            raise MarksUnreadable(f"{path} cannot be read ({error}); fix it or remove it") from None
        except UnicodeDecodeError as error:
            raise MarksUnreadable(f"{path} is not UTF-8 ({error}); fix it or remove it") from None
        try:
            document = json.loads(text)
        except ValueError as error:
            raise MarksUnreadable(f"{path} is not JSON ({error}); fix it or remove it") from None
        marks = document.get(field) if isinstance(document, dict) else None
        if (
            not isinstance(document, dict)
            or document.get("format") != document_format
            or not isinstance(marks, list)
            or not all(is_mark(mark) for mark in marks)
        ):
            raise MarksUnreadable(f"{path} is not a list of {what}; fix it or remove it")
        return marks

    def _apart(self) -> set[str]:
        """Return the apart marks (`_marks` over `apart.json`)."""
        return set(
            self._marks(
                self.apart_path, APART_FORMAT, "apart", "apart marks", lambda mark: isinstance(mark, str)
            )
        )

    def _kept(self) -> dict[str, dict]:
        """Return the feed's kept answers by their `lead|follow` keys (`_marks` over `feed.json`)."""
        entries = self._marks(self.feed_path, FEED_FORMAT, "kept", "kept answers", is_kept_answer)
        return {
            pair_key(entry): {name: entry[name] for name in ("lead", "follow", "by", "suggested", "time")}
            for entry in entries
        }

    def _pair_keys_held(self) -> frozenset[str] | None:
        """Return the `lead|follow` key of every facing pair of the current build, for a caller that holds the routes' lock, or None while the rune files do not resolve. The keys are kept until the resolution is another."""
        self.live()
        resolution = self._resolved[2] if self._resolved is not None else None
        if resolution is None:
            return None
        if self._pair_keys is None or self._pair_keys[0] is not resolution:
            self._pair_keys = (
                resolution,
                frozenset(f"{pair.leading.name}|{pair.following.name}" for pair in resolution.pairs),
            )
        return self._pair_keys[1]

    def _stale(self, keys: set[str]) -> list[str]:
        """Return the `keys` that name no facing pair of the current build, none while the rune files do not resolve, for a caller that holds the routes' lock."""
        known = self._pair_keys_held()
        return [] if known is None else sorted(keys - known)

    def apart(self) -> dict:
        """Return `GET /kern`'s `apart` part, for a caller that holds the routes' lock: the facing pairs marked as kerned apart from their relatives on purpose, as `lead|follow` keys; the marked keys that name no facing pair of the current build (`stale`), since a later build can split or rename a side; and why the marks cannot be read, if they cannot."""
        error = None
        try:
            marked = self._apart()
        except MarksUnreadable as unreadable:
            marked, error = set(), str(unreadable)
        return {"pairs": sorted(marked), "stale": self._stale(marked), "error": error}

    def feed(self) -> dict:
        """Return `GET /kern`'s `feed` part, for a caller that holds the routes' lock: the kept answers, by the order of their `lead|follow` keys; the keys that name no facing pair of the current build (`stale`), as in `apart`; and why the answers cannot be read, if they cannot."""
        error = None
        try:
            kept = self._kept()
        except MarksUnreadable as unreadable:
            kept, error = {}, str(unreadable)
        return {"kept": [kept[key] for key in sorted(kept)], "stale": self._stale(set(kept)), "error": error}

    def _accepted_values(self) -> kern_changes.Accepted:
        """Return the accepted build's values, reading its snapshot again only when `current` or the home it is in moves, since a snapshot's files are never written in place."""
        key = (
            file_signature(self.snapshot_home / snapshot.CURRENT_NAME),
            file_signature(self.snapshot_home),
        )
        if self._accepted is None or self._accepted[0] != key or self._accepted[1].error is not None:
            self._accepted = (key, kern_changes.accepted(self.snapshot_home))
        return self._accepted[1]

    def accepted(self) -> dict:
        """Return `GET /kern`'s `accepted` part, as the module docstring says."""
        found = self._accepted_values()
        return {
            "present": found.present,
            "taken_at": found.taken_at,
            "values": [[*key.split("|"), by] for key, by in found.values.items() if by],
            "error": found.error,
        }

    def _approvals(self) -> dict[str, dict]:
        """Return the approved changes by their `lead|follow` keys (`_marks` over `approved.json`)."""
        entries = self._marks(
            self.approved_path,
            kern_changes.APPROVED_FORMAT,
            "approved",
            "approved changes",
            kern_changes.is_approval,
        )
        return {
            pair_key(entry): {name: entry[name] for name in ("lead", "follow", "by", "was", "time")}
            for entry in entries
        }

    def approved(self) -> dict:
        """Return `GET /kern`'s `approved` part, for a caller that holds the routes' lock: the approved changes, by the order of their `lead|follow` keys, with `stale` and `error` as in `feed`."""
        error = None
        try:
            held = self._approvals()
        except MarksUnreadable as unreadable:
            held, error = {}, str(unreadable)
        return {"pairs": [held[key] for key in sorted(held)], "stale": self._stale(set(held)), "error": error}

    def _unknown_pairs(self, keys: set[str]) -> tuple[int, dict] | None:
        """Return the reply that refuses a request whose `keys` are not all facing pairs of the current build, or None when they are."""
        with self._lock:
            known = self._pair_keys_held()
        if known is None:
            return self._reply(
                422,
                {
                    "status": "refused",
                    "message": "the rune files do not resolve, so the build's facing pairs are not known",
                },
            )
        unknown = sorted(keys - known)
        if unknown:
            return self._reply(
                422,
                {
                    "status": "refused",
                    "message": f"{unknown[0].replace('|', ' | ')} is no facing pair of the current build (side names are case-sensitive)",
                },
            )
        return None

    def _write_marks(self, path: Path, document: dict) -> None:
        output_sink.replace_output(path, _marks_text(document))

    @_settled
    def post_apart(self, body: object) -> tuple[int, dict]:
        """Answer `POST /kern/apart`: mark each facing pair of `{"pairs": [{"lead": <side>, "follow": <side>}, ...], "apart": bool}` as kerned apart from its relatives on purpose, or take the marks off. Every pair must be a facing pair of the current build; one that is not refuses the whole request, and so does a change to marks that cannot be read."""
        pairs = body.get("pairs") if isinstance(body, dict) else None
        if (
            not isinstance(body, dict)
            or not isinstance(body.get("apart"), bool)
            or not isinstance(pairs, list)
            or not 0 < len(pairs) <= PAIRS_LIMIT
            or not all(names_pair(pair) for pair in pairs)
        ):
            return self._reply(
                400,
                {
                    "status": "invalid",
                    "message": f'an apart mark is {{"pairs": [{{"lead", "follow"}}, ...], "apart": true or false}}, naming 1 to {PAIRS_LIMIT} facing pairs',
                },
            )
        keys = {pair_key(pair) for pair in pairs}
        refusal = self._unknown_pairs(keys)
        if refusal is not None:
            return refusal
        try:
            marks = self._apart()
            changed = marks | keys if body["apart"] else marks - keys
            if changed != marks:
                self._write_marks(self.apart_path, {"format": APART_FORMAT, "apart": sorted(changed)})
        except MarksUnreadable as unreadable:
            return self._reply(
                409, {"status": "refused", "message": f"the marks were not changed: {unreadable}"}
            )
        except OSError as error:
            return self._reply(500, {"status": "error", "message": f"the marks were not written ({error})"})
        return self._reply(200, {"status": "apart" if body["apart"] else "together", "pairs": sorted(keys)})

    @_settled
    def post_feed(self, body: object) -> tuple[int, dict]:
        """Answer `POST /kern/feed`: record that the author means the value of each facing pair of `{"pairs": [{"lead": <side>, "follow": <side>, "by": <value>, "suggested": <value>}, ...], "kept": bool}`, in place of any answer the pair has, or take the answers off, for which a pair needs only its sides. Every pair must be a facing pair of the current build, as `post_apart` asks, and answers that cannot be read are never replaced. A pair the request names twice takes the last."""
        pairs = body.get("pairs") if isinstance(body, dict) else None
        if (
            not isinstance(body, dict)
            or not isinstance(body.get("kept"), bool)
            or not isinstance(pairs, list)
            or not 0 < len(pairs) <= PAIRS_LIMIT
            or not all(is_answer(pair) if body["kept"] else names_pair(pair) for pair in pairs)
        ):
            return self._reply(
                400,
                {
                    "status": "invalid",
                    "message": f'a kept answer is {{"pairs": [{{"lead", "follow", "by", "suggested"}}, ...], "kept": true or false}}, naming 1 to {PAIRS_LIMIT} facing pairs, with by and suggested whole numbers of pixels from -{BY_LIMIT} to {BY_LIMIT}',
                },
            )
        keys = {pair_key(pair) for pair in pairs}
        refusal = self._unknown_pairs(keys)
        if refusal is not None:
            return refusal
        try:
            answers = self._kept()
            changed = {key: entry for key, entry in answers.items() if key not in keys}
            if body["kept"]:
                now = kern_writer.now_stamp()
                for pair in pairs:
                    changed[pair_key(pair)] = {
                        **{name: pair[name] for name in ("lead", "follow", "by", "suggested")},
                        "time": now,
                    }
            if changed != answers:
                self._write_marks(
                    self.feed_path,
                    {"format": FEED_FORMAT, "kept": [changed[key] for key in sorted(changed)]},
                )
        except MarksUnreadable as unreadable:
            return self._reply(
                409, {"status": "refused", "message": f"the answers were not changed: {unreadable}"}
            )
        except OSError as error:
            return self._reply(500, {"status": "error", "message": f"the answers were not written ({error})"})
        return self._reply(200, {"status": "kept" if body["kept"] else "removed", "pairs": sorted(keys)})

    @_settled
    def post_approve(self, body: object) -> tuple[int, dict]:
        """Answer `POST /kern/approve`: record that the author approves the change of each facing pair of `{"pairs": [{"lead": <side>, "follow": <side>, "by": <value>, "was": <value>}, ...], "approved": bool}`, in place of any approval the pair has, or take the approvals off, for which a pair needs only its sides. Every pair must be a facing pair of the current build, as `post_apart` asks, and one to approve must have `was` as its value in the accepted build, so a page that shows an older one approves nothing."""
        pairs = body.get("pairs") if isinstance(body, dict) else None
        if (
            not isinstance(body, dict)
            or not isinstance(body.get("approved"), bool)
            or not isinstance(pairs, list)
            or not 0 < len(pairs) <= PAIRS_LIMIT
            or not all(is_change(pair) if body["approved"] else names_pair(pair) for pair in pairs)
        ):
            return self._reply(
                400,
                {
                    "status": "invalid",
                    "message": f'an approval is {{"pairs": [{{"lead", "follow", "by", "was"}}, ...], "approved": true or false}}, naming 1 to {PAIRS_LIMIT} facing pairs, with by and was whole numbers of pixels from -{BY_LIMIT} to {BY_LIMIT}',
                },
            )
        keys = {pair_key(pair) for pair in pairs}
        refusal = self._unknown_pairs(keys)
        if refusal is not None:
            return refusal
        with self._lock:
            found = self._accepted_values()
        if not found.present:
            return self._reply(
                409,
                {
                    "status": "refused",
                    "message": found.error
                    or "this machine has no snapshot of the accepted build, so there is no change to approve",
                },
            )
        if body["approved"]:
            moved = next((pair for pair in pairs if found.values.get(pair_key(pair), 0) != pair["was"]), None)
            if moved is not None:
                return self._reply(
                    409,
                    {
                        "status": "conflict",
                        "message": f"the accepted build has {moved['lead']} | {moved['follow']} at {found.values.get(pair_key(moved), 0)}, not {moved['was']}, so nothing was approved",
                    },
                )
        try:
            held = self._approvals()
            changed = {
                key: entry
                for key, entry in held.items()
                if key not in keys and found.values.get(key, 0) == entry["was"]
            }
            if body["approved"]:
                now = kern_writer.now_stamp()
                for pair in pairs:
                    changed[pair_key(pair)] = {
                        **{name: pair[name] for name in ("lead", "follow", "by", "was")},
                        "time": now,
                    }
            if changed != held:
                self._write_marks(
                    self.approved_path,
                    {
                        "format": kern_changes.APPROVED_FORMAT,
                        "approved": [changed[key] for key in sorted(changed)],
                    },
                )
        except MarksUnreadable as unreadable:
            return self._reply(
                409, {"status": "refused", "message": f"the approvals were not changed: {unreadable}"}
            )
        except OSError as error:
            return self._reply(
                500, {"status": "error", "message": f"the approvals were not written ({error})"}
            )
        return self._reply(
            200, {"status": "approved" if body["approved"] else "removed", "pairs": sorted(keys)}
        )

    # The write side.

    def context(self) -> _Context:
        """Return what an edit is checked against, from the caches `GET /kern` keeps, or raise `Refused` when the table or the spec on disk does not load."""
        with self._lock:
            table, _stamp, table_error = self.table()
            spec, _key, spec_error = self.spec()
            if table is None or spec is None:
                raise Refused(
                    "refused",
                    f"the editor cannot check a change: {table_error or spec_error or 'nothing loaded'}",
                )
            self.live()
            if self._resolved is None:
                live_error = (self._live or {}).get("error") or {}
                raise Refused(
                    "refused",
                    f"the editor cannot check a change: {live_error.get('message', 'the glyphs were not minted')}",
                    live_error.get("issues", ()),
                )
            glyphs, overlay, before = self._resolved
            return _Context(spec, table, glyphs, overlay, before, self._table_key, self._spec_key)

    def _order_key(self, spec: ResolvedSpec) -> Callable[[str], tuple[int, ...]]:
        return lambda rune: kern.rune_order_key(spec, rune)

    def resolve_with(self, context: _Context, blocks: Mapping[str, list]) -> kern.KernResolution:
        """Return the resolution with each owner of `blocks`, a rune, a kern glyph or a kern group, holding the records given for it, in canonical order with the provenance the file would give them, resolved in memory over the context's spec, table and glyphs. Raises `kern.KernError` as the stage does."""
        runes = dict(context.spec.runes)
        glyphs = dict(context.spec.kern_glyphs)
        groups = dict(context.spec.kern_groups)
        order = self._order_key(context.spec)
        for rune, records in blocks.items():
            entry = _glyph_file_where(rune, context.spec)
            group = kern_writer.owner_group(rune)
            if entry is not None:
                label, where = file_label(self.glyphs_path), f"{entry}.kern"
            elif rune in runes:
                label, where = file_label(self.runes_dir / f"{rune}.yaml"), "kern"
            else:
                raise Refused("refused", f"{rune} is not a rune of the alphabet the server loads")
            built = tuple(
                kern_writer.kern_record(group or rune, record, Provenance(label, f"{where}[{index}]"))
                for index, record in enumerate(kern_writer.canonical(records, order))
            )
            if group is not None:
                groups[group] = replace(groups[group], kern=replace(groups[group].kern, records=built))
            elif rune in glyphs:
                glyphs[rune] = replace(glyphs[rune], kern=replace(glyphs[rune].kern, records=built))
            else:
                runes[rune] = replace(runes[rune], kern=replace(runes[rune].kern, records=built))
        return kern.resolve(
            replace(context.spec, runes=runes, kern_glyphs=glyphs, kern_groups=groups),
            context.table,
            context.glyphs,
            build=False,
            overlay=context.overlay,
        )

    def _values_with(self, context: _Context, rune: str, records: list) -> dict[tuple[str, str], int]:
        """Return every facing pair's value with `rune`'s block holding `records` (`resolve_with`)."""
        return _pair_values(self.resolve_with(context, {rune: records}))

    def _apply_set(self, records: list, one: EditSet, file: str) -> list:
        """Return `records` with the set applied: its scope's record given `one.by` and its note, added when the block has none, or dropped for None."""
        index = kern_writer.scope_index(records, one.scope, file)
        if one.by is None:
            return [record for number, record in enumerate(records) if number != index]
        if index is None:
            return [*records, one.scope.record(one.by, one.why)]
        return [
            kern_writer.with_value(record, one.by, one.why) if number == index else record
            for number, record in enumerate(records)
        ]

    def _validate(
        self, context: _Context, rune: str, new_text: str
    ) -> tuple[ResolvedSpec, kern.KernResolution]:
        return self.check(context, {rune: new_text})

    def check(self, context: _Context, texts: Mapping[str, str]) -> tuple[ResolvedSpec, kern.KernResolution]:
        """Check the sources with each file of `texts` replaced by the text given for it, as the next build would: the spec loader over a temporary copy, `kern.resolve`, the check that the kern lookup moves no join (`kern.KernResolution.check_joins`), and the contact check at the kerned offset over every member break whose value moves. `texts` names a rune file by its rune, and the glyph file by a kern glyph it draws or a kern group it holds, whose text is then the whole glyph file's. A copy in which a file of `texts` was not replaced is refused, so the check is always of the files to be written. Raises `Refused` with the build's messages. The editor checks one file this way."""
        real_prefix = file_label(self.runes_dir)
        glyph_texts = {owner: text for owner, text in texts.items() if _glyph_file_where(owner, context.spec)}
        rune_texts = {owner: text for owner, text in texts.items() if owner not in glyph_texts}
        if len(set(glyph_texts.values())) > 1:
            raise Refused("refused", "one check takes one text for the kern glyphs' file")
        with tempfile.TemporaryDirectory(prefix="kern-edit-") as scratch:
            copy_dir = Path(scratch) / self.runes_dir.name
            copy_dir.mkdir()
            replaced: set[str] = set()
            for path in sorted(self.runes_dir.glob("*.yaml")):
                if path.stem in rune_texts:
                    (copy_dir / path.name).write_bytes(rune_texts[path.stem].encode("utf-8"))
                    replaced.add(path.stem)
                else:
                    shutil.copyfile(path, copy_dir / path.name)
            for rune in sorted(set(rune_texts) - replaced):
                raise Refused("refused", f"the runes directory holds no file named exactly {rune}.yaml")
            glyphs_copy = None
            if glyph_texts:
                glyphs_copy = Path(scratch) / self.glyphs_path.name
                glyphs_copy.write_bytes(next(iter(glyph_texts.values())).encode("utf-8"))

            def home(text: str) -> str:
                text = text.replace(f"{copy_dir}{os.sep}", f"{real_prefix}/")
                return (
                    text
                    if glyphs_copy is None
                    else text.replace(str(glyphs_copy), file_label(self.glyphs_path))
                )

            try:
                spec = self._load(copy_dir, glyphs_copy)
            except spec_load.SpecError as error:
                raise Refused(
                    "refused",
                    "the spec loader refuses the result",
                    [("spec", home(str(issue))) for issue in error.issues],
                ) from None
            except Exception as error:
                raise Refused(
                    "refused",
                    f"the spec loader refuses the result ({type(error).__name__}: {home(str(error))})",
                ) from None
            labels = {
                file_label(copy_dir / path.name): file_label(self.runes_dir / path.name)
                for path in self.runes_dir.glob("*.yaml")
            }
            if glyphs_copy is not None:
                labels[file_label(glyphs_copy)] = file_label(self.glyphs_path)
        spec = replace(
            spec,
            runes={name: replace(one, kern=_relabeled(one.kern, labels)) for name, one in spec.runes.items()},
            kern_glyphs={
                name: replace(one, kern=_relabeled(one.kern, labels))
                for name, one in spec.kern_glyphs.items()
            },
            kern_groups={
                name: replace(one, kern=_relabeled(one.kern, labels))
                for name, one in spec.kern_groups.items()
            },
        )
        try:
            resolution = kern.resolve(
                spec, context.table, context.glyphs, build=False, overlay=context.overlay
            )
        except kern.KernError as error:
            raise Refused("refused", "the kern stage refuses the result", error.issues) from None
        try:
            resolution.check_joins(context.glyphs)
        except kern.KernPlanError as error:
            raise Refused(
                "refused", "the kern lookup refuses the result", [("KernPlanError", str(error))]
            ) from None
        before = _member_values(context.before)
        moved = {
            member: value
            for member, value in _member_values(resolution).items()
            if before.get(member, 0) != value
        }
        near = [pair for pair in resolution.pairs if any(member in moved for member in pair.members)]
        reports = (
            defects.check_kerned_breaks(
                spec,
                self._allow(),
                context.glyphs,
                [
                    moved,
                    *({member: moved[member] for member in pair.members if member in moved} for pair in near),
                ],
                context.table[1],
                build=False,
            )
            if moved
            else [defects.DefectReport()]
        )
        if reports[0].errors:
            stood = {} if context.before is None else _pair_values(context.before)
            raise Refused(
                "refused",
                "the defect gate refuses the result: kerned ink would touch, overlap or pass",
                [(defect.code, f"[{defect.signature}]: {defect.message}") for defect in reports[0].errors],
                pairs=_why_pairs(
                    "contact",
                    (
                        (names, pair.by, stood.get(names))
                        for pair, report in zip(near, reports[1:])
                        if report.errors and (names := (pair.leading.name, pair.following.name))
                    ),
                ),
            )
        return spec, resolution

    def _allow(self) -> frozenset[str]:
        """The signatures `engine/contact-allow.yaml` blesses, none while there is no such file."""
        return defects.read_allow(self.allow_path) if self.allow_path.is_file() else frozenset()

    @contextmanager
    def hold_pass_lock(self) -> Iterator[None]:
        """Hold the cycle's pass lock without waiting, writing the server's pid into it as the accept does; raise `store_lock.LockBusy` while a pass holds it."""
        with store_lock.hold_flock(self.pass_lock, blocking=False) as fd:
            os.ftruncate(fd, 0)
            os.pwrite(fd, f"{os.getpid()}\n".encode(), 0)
            yield

    def _replace(self, path: Path, text: str) -> None:
        """Put `text` in place of `path` atomically, staged beside the journal (`kern_writer.replace_text`)."""
        kern_writer.replace_text(path, text, self.journal.path.parent)

    def _block(self, rune: str, spec: ResolvedSpec) -> tuple[Path, str, str, kern_writer.Located]:
        """Return the file that holds the kern block of `rune`, a rune, a kern glyph or a kern group of `spec`, its label, its text as its bytes hold it, and the block where the file holds it. A rune's file must be named exactly after it, which a case-insensitive file system would not check on its own; a kern glyph's or a kern group's block is its entry's list in the glyph file."""
        if _glyph_file_where(rune, spec) is not None:
            path = self.glyphs_path
            file = file_label(path)
        else:
            path = self.runes_dir / f"{rune}.yaml"
            file = file_label(path)
            try:
                names = set(os.listdir(self.runes_dir))
            except OSError:
                names = set()
            if path.name not in names:
                raise Refused(
                    "refused",
                    f"there is no rune file named exactly {path.name} in {file_label(self.runes_dir)}",
                )
        try:
            text = kern_writer.read_text(path)
        except (OSError, UnicodeDecodeError) as error:
            raise Refused("refused", f"{file} cannot be read ({type(error).__name__}: {error})") from None
        return path, file, text, self._locate(rune, spec, text, file)

    def _locate(self, rune: str, spec: ResolvedSpec, text: str, file: str) -> kern_writer.Located:
        """Return the kern block of `rune` where `text`, its file's, holds it, or raise `Refused` when the editor cannot find a kern glyph's or a kern group's entry."""
        group = kern_writer.owner_group(rune)
        if group is None and rune not in spec.kern_glyphs:
            return kern_writer.locate_rune(text)
        try:
            if group is not None:
                return kern_writer.locate_group(text, group, file)
            return kern_writer.locate_glyph(text, rune, file)
        except kern_writer.BlockRefused as refusal:
            raise Refused("refused", str(refusal)) from None

    def _check_runes(self, sets: list[EditSet], spec: ResolvedSpec) -> None:
        """Refuse a delta that names a rune, a kern glyph or a kern group the loaded spec does not hold, by its exact name, as the leading or the following side of any set, whatever the set's value."""
        for one in sets:
            group = one.scope.group
            if group is not None and group not in spec.kern_groups:
                raise Refused(
                    "refused",
                    f"{group} is no kern group of {file_label(self.glyphs_path)} (names are case-sensitive)",
                )
            for rune in (
                (one.scope.follow_rune,) if group is not None else (one.scope.rune, one.scope.follow_rune)
            ):
                if rune not in spec.runes and rune not in spec.kern_glyphs:
                    raise Refused(
                        "refused",
                        f"{rune} is no rune of the alphabet the server loads, and no kern glyph of the registry (names are case-sensitive)",
                    )

    def _conflict(self, file: str, block: str, message: str) -> Refused:
        return Refused(
            "conflict",
            message,
            block={"file": file, "sha256": kern_writer.block_sha(block), "text": block},
        )

    def _write(
        self,
        path: Path,
        text: str,
        new_text: str,
        event: dict,
        context: _Context,
        checked: tuple[ResolvedSpec, kern.KernResolution],
    ) -> dict:
        """Replace the file that holds the block, journal the change, and keep the checked spec and resolution as the answer's, returning the journal event. A file that changed while the change was checked is a conflict, and an append that fails puts the file back. Every write moves the cache's key: the checked answer is kept under the new files' signatures only while the file holds exactly what was checked, and otherwise the next answer is computed from the disk."""
        now = kern_writer.read_text(path)
        if now != text:
            raise self._conflict(
                file_label(path),
                self._locate(event["rune"], context.spec, now, file_label(path)).block,
                f"{file_label(path)} changed while the change was checked; try again",
            )
        self._replace(path, new_text)
        try:
            written = self.journal.append(event)
        except BaseException:
            self._replace(path, text)
            raise
        spec, resolution = checked
        with self._lock:
            self.table()
            key = self._spec_signature()
            if kern_writer.read_text(path) == new_text:
                self._spec_key, self._spec, self._spec_error = key, spec, None
                self._resolved = (context.glyphs, context.overlay, resolution)
                self._live_key = (self._table_key, key)
                self._live = {"values": live_values(resolution), "error": None}
            else:
                self._spec_key = self._live_key = None
        return written

    def _edit(
        self, sets: list[EditSet], delta: dict, starts: dict[str, str], pending: int | None = None
    ) -> dict:
        """Apply one delta's sets to their rune file, as the module docstring says, and return the reply's fields. Runs under the pass lock.

        A record a set gives a value is checked against what it would inherit: the values with every other record of the new block are resolved in memory before the new file is checked (`_values_with`), and when they are the checked file's values the record goes, and the file without it is checked in its place. The check runs too for a set that gives a record the value it already has, so a record set to what it would inherit goes either way. When several such records go at once and the values move, every one of them stays.
        """
        rune = sets[0].scope.rune
        context = self.context()
        self._check_runes(sets, context.spec)
        sets = [replace(one, scope=one.scope.bound(context.spec.kern_glyphs)) for one in sets]
        path, file, text, located = self._block(rune, context.spec)
        block = located.block
        sha = kern_writer.block_sha(block)
        starts.setdefault(rune, sha)
        for one in sets:
            if one.base not in (sha, starts[rune]):
                raise self._conflict(
                    file,
                    block,
                    f"the kern block of {file} is not the one this change was made against; the view now shows the block as it stands",
                )
        order = self._order_key(context.spec)
        newline = kern_writer.line_ending(text)
        try:
            records = kern_writer.parse_block(block, file, newline)
            changed = list(records)
            for one in sets:
                changed = self._apply_set(changed, one, file)
            plain_before = [kern_writer.plain(record) for record in records]
            same = [kern_writer.plain(record) for record in changed] == plain_before
            inherited: list[tuple[EditSet, dict | None]] = []
            holds: list[EditSet] = []
            for one in sets:
                index = kern_writer.scope_index(changed, one.scope, file)
                if one.by is None or index is None:
                    continue
                without = [record for number, record in enumerate(changed) if number != index]
                try:
                    inherited.append((one, self._values_with(context, rune, without)))
                except kern.KernError:
                    inherited.append((one, None))
            if same and (not inherited or context.before is None):
                return {
                    "status": "unchanged",
                    "file": file,
                    "changes": [],
                    **self._reach_fields(context.spec, context.before, sets),
                }
            new_block, new_text, checked = block, text, None
            if same:
                assert context.before is not None
                values = _pair_values(context.before)
            else:
                new_block = kern_writer.render_block(kern_writer.canonical(changed, order), newline)
                new_text = located.with_block(new_block, file)
                try:
                    checked = self._validate(context, rune, new_text)
                except Refused as refusal:
                    holds = self._holds(context, rune, sets, refusal)
                    if not holds:
                        raise
                    for one in holds:
                        changed = self._apply_set(changed, one, file)
                    new_block = kern_writer.render_block(kern_writer.canonical(changed, order), newline)
                    new_text = located.with_block(new_block, file)
                    checked = self._validate(context, rune, new_text)
                values = _pair_values(checked[1])
            redundant = [one for one, without in inherited if without == values]
            if redundant:
                noted = [one for one in redundant if one.why]
                if noted:
                    raise Refused(
                        "refused",
                        f"{noted[0].scope.label} at {noted[0].by} is the value it takes without a record of its own, so there is no record to hold the note; give it another value first",
                    )
                dropped = [
                    record for record in changed if not any(one.scope.matches(record) for one in redundant)
                ]
                if [kern_writer.plain(record) for record in dropped] != plain_before:
                    dropped_block = kern_writer.render_block(kern_writer.canonical(dropped, order), newline)
                    dropped_text = located.with_block(dropped_block, file)
                    dropped_checked = self._validate(context, rune, dropped_text)
                    if _pair_values(dropped_checked[1]) == values:
                        changed, new_block, new_text, checked = (
                            dropped,
                            dropped_block,
                            dropped_text,
                            dropped_checked,
                        )
                elif not same:
                    return {
                        "status": "unchanged",
                        "file": file,
                        "changes": [],
                        **self._reach_fields(context.spec, context.before, sets),
                    }
            if checked is None or new_block == block:
                return {
                    "status": "unchanged",
                    "file": file,
                    "changes": [],
                    **self._reach_fields(context.spec, context.before, sets),
                }
        except kern_writer.BlockRefused as refusal:
            raise Refused("refused", str(refusal)) from None
        changes = []
        for one in [*sets, *holds]:
            before_index = kern_writer.scope_index(records, one.scope, file)
            after_index = kern_writer.scope_index(changed, one.scope, file)
            changes.append(
                {
                    "scope": one.scope.label,
                    "before": (
                        None if before_index is None else kern_writer.record_line(records[before_index])
                    ),
                    "after": None if after_index is None else kern_writer.record_line(changed[after_index]),
                    **({"hold": True} if one.hold else {}),
                }
            )
        held = [
            {
                **dict(zip(("lead", "follow"), one.scope.label.split(" | "))),
                "by": one.by,
            }
            for one in holds
        ]
        event = {
            "event": "applied",
            "rune": rune,
            "file": file,
            "before": block,
            "after": new_block,
            "before_sha256": sha,
            "after_sha256": kern_writer.block_sha(new_block),
            "delta": delta,
            **({"held": held} if holds else {}),
            **({} if pending is None else {"pending": pending}),
        }
        if sets[0].scope.group is not None:
            event["reaches"] = [self._group_reach(context.spec, checked[1], one.scope)[0] for one in sets]
        written = self._write(path, text, new_text, event, context, checked)
        return {
            "status": "applied",
            "seq": written["seq"],
            "file": file,
            "changes": changes,
            **self._reach_fields(context.spec, checked[1], sets),
        }

    def _holds(self, context: _Context, rune: str, sets: list[EditSet], refusal: Refused) -> list[EditSet]:
        """Return the sets that let an edit stand which the contact check refuses only for shapes that are kerned by themselves (`kern_writer.kerned_by_itself`), such as half ·Tea over a joined ·Roe: one record of its own for each such facing pair of `rune` that the edit moves without naming it, at the value nearest the edit's that the check takes, and the pair's present value at the farthest. Returns none when the refusal is for anything else, or for a pair the edit names, which is then the author's to settle."""
        named = {(one.scope.own, one.scope.right) for one in sets}
        found = [one for one in refusal.pairs or () if one["reason"] == "contact"]
        if not found or context.before is None:
            return []
        members = {(pair.leading.name, pair.following.name): pair for pair in context.before.pairs}
        tried: list[tuple[kern_writer.Scope, int, list[int]]] = []
        for one in found:
            pair = members.get((one["lead"], one["follow"]))
            if pair is None or pair.leading.rune != rune or not kern_writer.kerned_by_itself(pair):
                return []
            scope = kern_writer.facing_scope(one["lead"], one["follow"])
            if (scope.own, scope.right) in named:
                return []
            wanted, stood = one["want"], pair.by
            step = 1 if stood > wanted else -1
            tried.append((scope, stood, list(range(wanted + step, stood, step))))
        checks = [
            dict.fromkeys(members[(one["lead"], one["follow"])].members, value)
            for one, (_scope, _stood, values) in zip(found, tried)
            for value in values
        ]
        reports = iter(
            defects.check_kerned_breaks(
                context.spec, self._allow(), context.glyphs, checks, context.table[1], build=False
            )
        )
        holds: list[EditSet] = []
        for scope, stood, values in tried:
            passed = [value for value in values if not next(reports).errors]
            holds.append(EditSet(scope, passed[0] if passed else stood, sets[0].base, None, hold=True))
        return holds

    def _group_reach(
        self, spec: ResolvedSpec, resolution: kern.KernResolution, scope: kern_writer.Scope
    ) -> tuple[list[str], list[dict]]:
        """Return what `resolution` gives the facing pairs a kern group's scope names, each mark of the group before each following side with a cell the scope fits: the `lead|follow` keys of the ones the scope's own value decides, and the ones it does not, since a record of the mark's own, of a narrower group (one with fewer marks, two groups that share a mark being nested), or of the same group with more keys decides them, each with its value and that record's holder."""
        assert scope.group is not None
        group = spec.kern_groups[scope.group]
        narrowness = len(scope.right) - 1
        reached: list[str] = []
        exceptions: list[dict] = []
        for pair in resolution.pairs:
            if pair.leading.rune not in group.glyphs or not any(
                scope.fits(cell) for _lead, cell in pair.members
            ):
                continue
            lead, follow = pair.leading.name, pair.following.name
            holder = None
            for decider in pair.deciders:
                record = decider.record
                path = record.provenance.path if record.provenance is not None else ""
                if not path.startswith(f"{spec_load.KERN_GROUPS_KEY}."):
                    holder = {"owner": record.rune, "kind": "mark"}
                elif len(spec.kern_groups[record.rune].glyphs) < len(group.glyphs) or (
                    record.rune == group.name and kern_writer.follower_narrowness(record.right) > narrowness
                ):
                    holder = {"owner": record.rune, "kind": "group"}
            if holder is None:
                reached.append(f"{lead}|{follow}")
            else:
                exceptions.append({"lead": lead, "follow": follow, "by": pair.by, **holder})
        return reached, exceptions

    def _reach_fields(
        self, spec: ResolvedSpec, resolution: kern.KernResolution | None, sets: list[EditSet]
    ) -> dict:
        """Return the reply's `reaches` and `exceptions` for the sets of a kern group's list over `resolution` (`_group_reach`), or no field for any other delta, and for one with no resolution to read."""
        if resolution is None or sets[0].scope.group is None:
            return {}
        found = [self._group_reach(spec, resolution, one.scope) for one in sets]
        exceptions = {(one["lead"], one["follow"]): one for _reached, others in found for one in others}
        reaches = sorted({key for reached, _others in found for key in reached})
        return {
            "reaches": reaches,
            "exceptions": [one for key, one in exceptions.items() if "|".join(key) not in reaches],
        }

    def _answer(self, answer: Answer, starts: dict[str, str], pending: int | None = None) -> dict:
        """Write one answer whole, as the module docstring says, and return the reply's fields, or raise `Refused` having changed nothing. Runs under the pass lock."""
        first = self.journal.answer(answer.id)
        if first is not None and first[0]["seq"] != pending:
            raise Refused("nothing", f"the journal holds the answer {answer.id} already")
        context = self.context()
        if context.before is None:
            error = (self._live or {}).get("error") or {}
            raise Refused(
                "refused",
                f"an answer cannot be checked: {error.get('message', 'the values did not resolve')}",
                error.get("issues", ()),
            )
        before = after = _pair_values(context.before)
        wants = {(one["lead"], one["follow"]): one["by"] for one in answer.keep}
        unknown = _why_pairs(
            "unknown",
            ((pair, None, None) for pair in dict.fromkeys([*answer.pairs, *wants]) if pair not in before),
        )
        if unknown:
            raise Refused(
                "refused",
                f"no facing pair of the current build: {_pair_list(unknown)} (side names are case-sensitive)",
                pairs=unknown,
            )
        changed = _why_pairs(
            "changed",
            ((pair, was, before[pair]) for pair, (was, _to) in answer.pairs.items() if before[pair] != was),
        )
        if changed:
            raise self._outdated(changed)
        files: list[tuple[Path, str, str]] = []
        blocks: list[dict] = []
        changes: list[dict] = []
        reaches: list[list[str]] = []
        checked = None
        if answer.sets:
            self._check_runes(answer.sets, context.spec)
            sets = [replace(one, scope=one.scope.bound(context.spec.kern_glyphs)) for one in answer.sets]
            try:
                held = {
                    owner: self._owner_block(owner, context.spec)
                    for owner in {one.scope.rune: 0 for one in sets}
                }
                for owner, block in held.items():
                    starts.setdefault(owner, kern_writer.block_sha(block.located.block))
                records = {owner: block.records for owner, block in held.items()}
                for one in sets:
                    owner = one.scope.rune
                    records[owner] = self._apply_set(records[owner], one, held[owner].file)
                try:
                    resolution = self.resolve_with(context, records)
                except kern.KernError as error:
                    raise Refused("refused", "the kern stage refuses the result", error.issues) from None
                after = _pair_values(resolution)
                self._check_answer(answer, before, after)
                named = {"|".join(pair): None for pair in answer.pairs}
                gives, gave = _reached(resolution, named), _reached(context.before, named)
                reaches = [(gave if one.by is None else gives).get(one.record, []) for one in sets]
                records = self._pruned(context, records, sets, resolution)
                files, blocks = self._answer_files(context, held, records)
                for one in sets:
                    file = held[one.scope.rune].file
                    lines = []
                    for listed in (held[one.scope.rune].records, records[one.scope.rune]):
                        index = kern_writer.scope_index(listed, one.scope, file)
                        lines.append(None if index is None else kern_writer.record_line(listed[index]))
                    changes.append(
                        {
                            "scope": one.scope.label,
                            "file": file,
                            "before": lines[0],
                            "after": lines[1],
                            "hold": one.hold,
                        }
                    )
            except kern_writer.BlockRefused as refusal:
                raise Refused("refused", str(refusal)) from None
            if files:
                texts = {path: new_text for path, _text, new_text in files}
                checked = self.check(context, {one["rune"]: texts[held[one["rune"]].path] for one in blocks})
                if _pair_values(checked[1]) != after:
                    raise Refused(
                        "refused", "the files as written would give other values than the answer's records do"
                    )
        else:
            self._check_answer(answer, before, after)
        kept = self._kept_change(answer.keep)
        event = {
            "event": "applied",
            "id": answer.id,
            "answer": answer.body,
            "blocks": blocks,
            "reaches": reaches,
            "kept": kept,
            "changes": changes,
            **({} if pending is None else {"pending": pending}),
        }
        return self._answer_fields(self._commit(files, kept, event, context, checked))

    def _answer_fields(self, event: dict) -> dict:
        """Return the reply's fields for an answer's `applied` event."""
        return {
            "status": "applied",
            "seq": event["seq"],
            "id": event["id"],
            "changes": event["changes"],
            "files": list(dict.fromkeys(block["file"] for block in event["blocks"])),
            "kept": sorted(event["kept"]["after"]),
        }

    def _outdated(self, pairs: list[dict]) -> Refused:
        return Refused(
            "conflict",
            f"the answer was made on other values than the ones that stand, so nothing was changed: {_pair_list(pairs)}",
            pairs=pairs,
        )

    def _check_answer(
        self, answer: Answer, before: Mapping[tuple[str, str], int], after: Mapping[tuple[str, str], int]
    ) -> None:
        """Raise `Refused` unless `after`, every facing pair's value with the answer's sets, is `before` but for the answer's pairs, each at its `to`, and every pair to keep is at its value."""
        missed = _why_pairs(
            "missed",
            ((pair, to, after[pair]) for pair, (_was, to) in answer.pairs.items() if after[pair] != to),
        )
        moved = _why_pairs(
            "moved",
            (
                (pair, by, after[pair])
                for pair, by in before.items()
                if after[pair] != by and pair not in answer.pairs
            ),
        )
        if missed or moved:
            why = [f"{_pair_list(missed)} would not take the value"] if missed else []
            why += [f"{_pair_list(moved)} would move too"] if moved else []
            raise Refused("refused", f"nothing was changed: {', and '.join(why)}", pairs=[*missed, *moved])
        kept = _why_pairs(
            "changed",
            (
                (pair, one["by"], after[pair])
                for one in answer.keep
                if after[pair := (one["lead"], one["follow"])] != one["by"]
            ),
        )
        if kept:
            raise self._outdated(kept)

    def _pruned(
        self,
        context: _Context,
        records: dict[str, list],
        sets: list[EditSet],
        resolution: kern.KernResolution,
    ) -> dict[str, list]:
        """Return `records`, each owner's with the answer's sets applied, which resolve to `resolution`, without the ones a set gives that no facing pair would miss. They are taken out together, and the ones whose pairs move for it are put back until none does, the wider ones first, since a pair may take from one of those what its own record gives it; when the stage refuses the records without them, every one stays. Raises `Refused` for a set whose note would go with its record."""
        values = _pair_values(resolution)
        everywhere = {f"{lead}|{follow}": None for lead, follow in values}
        decides = {record: set(keys) for record, keys in _reached(resolution, everywhere).items()}
        gone = [one for one in sets if one.by is not None]
        while gone:
            without = {
                owner: [
                    record
                    for record in listed
                    if not any(one.scope.rune == owner and one.scope.matches(record) for one in gone)
                ]
                for owner, listed in records.items()
            }
            try:
                found = _pair_values(self.resolve_with(context, without))
            except kern.KernError:
                return records
            moved = {
                f"{lead}|{follow}" for (lead, follow), by in values.items() if found[(lead, follow)] != by
            }
            if not moved:
                noted = next((one for one in gone if one.why), None)
                if noted is not None:
                    raise Refused(
                        "refused",
                        f"{noted.scope.label} at {noted.by} is the value it takes without a record of its own, so there is no record to hold the note; give it another value first",
                    )
                return without
            missed = [one for one in gone if decides.get(one.record, set()) & moved]
            if not missed:
                return records
            back = [one for one in missed if not any(_wider(other, one, context.spec) for other in missed)]
            gone = [one for one in gone if one not in back]
        return records

    def _owner_block(self, owner: str, spec: ResolvedSpec) -> _Held:
        """Return the kern block of `owner` where its file holds it (`_block`), with its records. Raises `BlockRefused` for one the writer cannot write back."""
        path, file, text, located = self._block(owner, spec)
        newline = kern_writer.line_ending(text)
        return _Held(path, file, text, located, kern_writer.parse_block(located.block, file, newline))

    def _answer_files(
        self, context: _Context, held: Mapping[str, _Held], records: Mapping[str, list]
    ) -> tuple[list[tuple[Path, str, str]], list[dict]]:
        """Return each file an answer changes with its text and its new one, and each block it changes as the journal holds it. Blocks of one file, two marks' or a mark's and a group's, go into its text one after another."""
        order = self._order_key(context.spec)
        texts: dict[Path, str] = {}
        blocks: list[dict] = []
        for owner, block in held.items():
            if [kern_writer.plain(one) for one in records[owner]] == [
                kern_writer.plain(one) for one in block.records
            ]:
                continue
            newline = kern_writer.line_ending(block.text)
            new_block = kern_writer.render_block(kern_writer.canonical(records[owner], order), newline)
            text = texts.get(block.path, block.text)
            located = self._locate(owner, context.spec, text, block.file)
            texts[block.path] = located.with_block(new_block, block.file)
            blocks.append(_block_change(owner, block.file, block.located.block, new_block))
        first = {block.path: block.text for block in held.values()}
        return [(path, first[path], new_text) for path, new_text in texts.items()], blocks

    def _kept_change(self, keep: list[dict]) -> dict:
        """Return what keeping the answers `keep` replaces in `feed.json` and what it puts there, by facing pair, as the journal holds it. Raises `Refused` when the kept answers cannot be read."""
        if not keep:
            return {"before": {}, "after": {}}
        kept = self._kept_or_refused()
        now = kern_writer.now_stamp()
        after = {
            pair_key(one): {
                **{name: one[name] for name in ("lead", "follow", "by", "suggested")},
                "time": now,
            }
            for one in keep
        }
        return {"before": {key: kept.get(key) for key in after}, "after": after}

    def _kept_or_refused(self) -> dict[str, dict]:
        try:
            return self._kept()
        except MarksUnreadable as unreadable:
            raise Refused("conflict", f"nothing was changed: {unreadable}") from None

    def _undo_answer(self, target: int, change: dict, starts: dict[str, str], pending: int | None) -> dict:
        """Put back every block and every kept answer the answer `change`, the journal's event `target`, found, or raise `Refused` having changed nothing when one of them is not what the answer wrote. Runs under the pass lock."""
        blocks, kept = change.get("blocks"), change.get("kept")
        if not (
            isinstance(blocks, list)
            and all(
                isinstance(one, dict)
                and all(isinstance(one.get(key), str) for key in ("rune", "before", "after"))
                for one in blocks
            )
            and isinstance(kept, dict)
            and isinstance(kept.get("before"), dict)
            and isinstance(kept.get("after"), dict)
        ):
            raise Refused("refused", f"the journal's change {target} does not say what it wrote")
        context = self.context()
        first: dict[Path, str] = {}
        texts: dict[Path, str] = {}
        paths: dict[str, Path] = {}
        undone: list[dict] = []
        for one in blocks:
            owner = one["rune"]
            if owner not in context.spec.runes and _glyph_file_where(owner, context.spec) is None:
                raise Refused(
                    "refused",
                    f"the journal's change {target} names {owner}, which the server no longer loads",
                )
            path, file, text, located = self._block(owner, context.spec)
            starts.setdefault(owner, kern_writer.block_sha(located.block))
            if located.block != one["after"]:
                raise self._conflict(
                    file,
                    located.block,
                    f"the kern block of {file} changed since change {target}, so undo cannot put back what the answer found, and nothing was changed; fix it by hand",
                )
            first.setdefault(path, text)
            paths[owner] = path
            try:
                texts[path] = self._locate(owner, context.spec, texts.get(path, text), file).with_block(
                    one["before"], file
                )
            except kern_writer.BlockRefused as refusal:
                raise Refused("refused", str(refusal)) from None
            undone.append(_block_change(owner, file, one["after"], one["before"]))
        if kept["after"]:
            now = self._kept_or_refused()
            for key, entry in kept["after"].items():
                if now.get(key) != entry:
                    raise Refused(
                        "conflict",
                        f"the kept answer for {key.replace('|', ' | ')} changed since change {target}, so undo cannot put back what the answer found, and nothing was changed",
                    )
        checked = None
        if texts:
            checked = self.check(context, {owner: texts[path] for owner, path in paths.items()})
        event = {
            "event": "undo",
            "undoes": target,
            "blocks": undone,
            "kept": {"before": kept["after"], "after": kept["before"]},
            **({} if pending is None else {"pending": pending}),
        }
        files = [(path, first[path], new_text) for path, new_text in texts.items()]
        written = self._commit(files, event["kept"], event, context, checked)
        return {
            "status": "undone",
            "seq": written["seq"],
            "undoes": target,
            "id": change.get("id"),
            "files": list(dict.fromkeys(one["file"] for one in undone)),
            "kept": sorted(kept["after"]),
            "answer": change["answer"],
        }

    def _commit(
        self,
        files: list[tuple[Path, str, str]],
        kept: dict,
        event: dict,
        context: _Context,
        checked: tuple[ResolvedSpec, kern.KernResolution] | None,
    ) -> dict:
        """Write each of `files`, a path with its text and its new one, the kept answers of `kept`, and `event`, together, and return the event as the journal holds it. When a rune file moved since `context` was read, nothing is written. The files are recorded first (`_record_unfinished`), so that when any write fails, or the server dies among them, whatever was written is put back from the record (`_settle_unfinished`). The checked spec and resolution become the answer's as `_write` keeps them, only while the files hold exactly what was checked."""
        if files and self._spec_signature() != context.spec_key:
            raise Refused(
                "conflict",
                "a rune file changed while the change was checked, so nothing was changed; try again",
            )
        writes: list[tuple[Path, str | None, str]] = list(files)
        marks = None
        if kept["after"]:
            answers = {**self._kept_or_refused(), **kept["after"]}
            marks = {"format": FEED_FORMAT, "kept": [answers[key] for key in sorted(answers) if answers[key]]}
            writes.append((self.feed_path, _text_or_none(self.feed_path), _marks_text(marks)))
        self._record_unfinished(writes, event)
        try:
            for path, _text, new_text in files:
                self._replace(path, new_text)
            if marks is not None:
                self._write_marks(self.feed_path, marks)
                kern_writer.sync(self.feed_path)
            for directory in {path.parent for path, _text, _new_text in writes}:
                kern_writer.sync(directory)
            written = self.journal.append(event)
        except BaseException as error:
            said = f"{type(error).__name__}: {error}"
            try:
                finished = self._settle_unfinished()
            except Refused as stuck:
                raise Refused("error", f"a write failed ({said}), and {stuck.message}") from error
            if finished:
                raise Refused(
                    "error", f"a write failed ({said}) after the change was written, so the change stands"
                ) from error
            if isinstance(error, kern_writer.JournalBusy) or not isinstance(error, Exception):
                raise
            raise Refused(
                "error", f"a write failed ({said}), and everything was put back as it was"
            ) from error
        with suppress(
            OSError
        ):  # the event is in the journal, so a record that stays is only taken away later
            self.unfinished_path.unlink()
        if checked is None:
            return written
        spec, resolution = checked
        with self._lock:
            self.table()
            key = self._spec_signature()
            ours = {str(path) for path, _text, _new_text in files}
            others = [(path, signature) for path, signature in key if path not in ours]
            if (
                self._table_key == context.table_key
                and others == [entry for entry in context.spec_key or () if entry[0] not in ours]
                and all(kern_writer.read_text(path) == new_text for path, _text, new_text in files)
            ):
                self._spec_key, self._spec, self._spec_error = key, spec, None
                self._resolved = (context.glyphs, context.overlay, resolution)
                self._live_key = (self._table_key, key)
                self._live = {"values": live_values(resolution), "error": None}
            else:
                self._spec_key = self._live_key = None
        return written

    def _record_unfinished(self, writes: list[tuple[Path, str | None, str]], event: dict) -> None:
        """Put on the disk what `_commit` is about to write: each file with its text before, None for one that is not there, and its text after, and what `event` will be known by in the journal, an answer's `id` or the `seq` an undo undoes. Raises `Refused`, nothing having been written, when it cannot, or when a record is there already."""
        if self.unfinished_path.exists():
            raise Refused(
                "conflict", f"{file_label(self.unfinished_path)} records another change that was cut short"
            )
        document = {
            "format": UNFINISHED_FORMAT,
            "event": event["event"],
            "of": event["undoes"] if event["event"] == "undo" else event["id"],
            "files": [
                {"path": str(path), "before": text, "after": new_text} for path, text, new_text in writes
            ],
        }
        try:
            kern_writer.replace_text(self.unfinished_path, _marks_text(document), self.unfinished_path.parent)
            kern_writer.sync(self.unfinished_path.parent)
        except OSError as error:
            with suppress(OSError):
                self.unfinished_path.unlink()
            raise Refused(
                "error", f"nothing was changed, since the change could not be recorded first ({error})"
            ) from error

    def _unfinished(self) -> tuple[str, object, list[tuple[Path, str | None, str]]] | None:
        """Return what `unfinished.json` records, the kind of its journal event, what that is known by, and each file with its text before and after, or None when there is no record. Raises `Refused` for one that cannot be read or is no record of this server's."""
        try:
            text = _text_or_none(self.unfinished_path)
            if text is None:
                return None
            document = json.loads(text)
            if document["format"] != UNFINISHED_FORMAT:
                raise ValueError("another format")
            event, of = document["event"], document["of"]
            if not (event == "applied" and isinstance(of, str) or event == "undo" and type(of) is int):
                raise ValueError("no event of an answer's")
            files = [(one["path"], one["before"], one["after"]) for one in document["files"]]
            for path, before, after in files:
                if not (
                    isinstance(path, str)
                    and (before is None or isinstance(before, str))
                    and isinstance(after, str)
                ):
                    raise ValueError("a file without its path or its text")
        except (OSError, ValueError, KeyError, TypeError, RecursionError) as error:
            raise self._unreadable_record(f"{type(error).__name__}: {error}") from None
        return event, of, [(Path(path), before, after) for path, before, after in files]

    def _unreadable_record(self, why: str) -> Refused:
        record = file_label(self.unfinished_path)
        return Refused(
            "conflict",
            f"{record}, which records a change the server was writing when it stopped, cannot be read ({why}), so no kerning change is taken; check the rune files with git diff, then delete {record}",
        )

    def _settle_unfinished(self) -> bool:
        """Put back the change `unfinished.json` records, or find it finished, as the module docstring says under **A write cut short**, and take the record away, and return whether it was finished; do nothing when there is no record. Raises `Refused`, the record still there, when the record cannot be read, and, for a change to be put back, when a file holds neither of its two texts or cannot be written. Runs under the pass lock."""
        self._unsettled = file_signature(self.unfinished_path)
        unfinished = self._unfinished()
        if unfinished is None:
            return False
        _event, of, files = unfinished
        record = file_label(self.unfinished_path)
        try:
            self.journal.close_line()
            written = self.journal.undone(of) if isinstance(of, int) else self._answered(str(of))
        except (OSError, ValueError, kern_writer.JournalBusy) as error:
            raise Refused(
                "error",
                f"{record} could not be settled, since the journal could not be read ({error}); try again",
            ) from error
        if not written:
            self._restore(files)
        try:
            self.unfinished_path.unlink()
        except OSError as error:
            raise Refused("error", f"{record} could not be taken away ({error})") from error
        self._unsettled = None
        return written

    def _restore(self, files: list[tuple[Path, str | None, str]]) -> None:
        """Give each of `files`, a path with its text before and after, its text before again, or take it away when it had none, and delete what a write of it left staged. Raises `Refused`, having changed nothing, when one holds neither text."""
        record = file_label(self.unfinished_path)
        found = {}
        for path, _before, _after in files:
            try:
                found[path] = _text_or_none(path)
            except (OSError, ValueError) as error:
                raise self._unreadable_record(f"it names {str(path)!r}: {error}") from None
        strange = [file_label(path) for path, before, after in files if found[path] not in (before, after)]
        if strange:
            one = len(strange) == 1
            raise Refused(
                "conflict",
                f"the server stopped while it wrote an answer or its undo, and {', '.join(strange)} {'was' if one else 'were'} changed since, so nothing was put back and no kerning change is taken. To keep every file as it stands, delete {record}. To have the change put back instead, give {'that file' if one else 'each of those files'} the `before` or the `after` text {record} holds for it",
            )
        for path, before, _after in files:
            if found[path] == before:
                continue
            try:
                if before is None:
                    path.unlink()
                else:
                    self._replace(path, before)
                kern_writer.sync(path.parent)
            except (OSError, ValueError) as error:
                raise Refused(
                    "error",
                    f"{file_label(path)} could not be put back as it was ({error}); the server tries again before it takes another kerning change",
                ) from error
        with suppress(OSError, ValueError):
            for path, _before, _after in files:
                for staging in self.unfinished_path.parent.glob(f"{path.name}.*partial"):
                    staging.unlink()

    def _answered(self, name: str) -> bool:
        """Return whether the journal holds the answer `name` as written."""
        found = self.journal.answer(name)
        return found is not None and found[1]["event"] == "applied"

    def _unsettled_why(self) -> tuple[int, str] | None:
        """Settle a change that was cut short, and return the status and the message that refuse every `POST` while it cannot be settled, or None. No state of the record raises, so the server starts whatever `unfinished.json` is."""
        if not os.path.lexists(self.unfinished_path):
            return None
        record = file_label(self.unfinished_path)
        try:
            with self.hold_pass_lock():
                self._settle_unfinished()
        except store_lock.LockBusy:
            return (
                409,
                f"the server stopped while it wrote an answer or its undo, and {record} is settled once the cycle pass (pid {self.pass_holder() or 'unknown'}) ends; try again then",
            )
        except Refused as refusal:
            return refusal.code, refusal.message
        except Exception as error:
            return (
                500,
                f"{record} could not be settled ({type(error).__name__}: {error}), so no kerning change is taken",
            )
        return None

    def _unsettled_reply(self) -> tuple[int, dict] | None:
        """Settle a change that was cut short, before a `POST` is taken, and return the reply that refuses the `POST` when it cannot be settled (`_unsettled_why`), or None."""
        why = self._unsettled_why()
        return None if why is None else self._reply(why[0], {"status": "refused", "message": why[1]})

    def _undo(self, seq: int, starts: dict[str, str], pending: int | None = None) -> dict:
        """Revert the change the undo names, `seq`: an `applied` event, or a pending request since written, whose `applied` event it then names. It must be the newest applied change no undo has reverted, and its block must still be what it wrote; otherwise the undo is refused or a conflict, and changes nothing. Returns the reply's fields. Runs under the pass lock."""
        target = seq
        if self.journal.applied(seq) is None:
            settled = self.journal.settled(seq)
            if settled is None:
                raise Refused("nothing", f"the journal holds no change {seq} to undo")
            if settled["event"] != "applied":
                why = f": {settled['reason']}" if settled.get("reason") else ""
                raise Refused(
                    "nothing",
                    f"change {seq} was never written ({settled['event']}{why}), so there is nothing to undo",
                )
            target = settled["seq"]
        change = self.journal.applied(target)
        if change is None:
            raise Refused("nothing", f"the journal holds no change {target} to undo")
        if change.get("undone"):
            raise Refused("nothing", f"change {target} is already undone")
        newest = self.journal.undo_target()
        if newest != target:
            raise Refused(
                "conflict",
                f"change {target} is not the newest change the editor wrote (change {newest} is), so undoing it would revert an older change under a newer one; undo that one first, or set the value by hand",
            )
        if "answer" in change:
            return self._undo_answer(target, change, starts, pending)
        rune, before, after = change.get("rune"), change.get("before"), change.get("after")
        if not (isinstance(rune, str) and isinstance(before, str) and isinstance(after, str)):
            raise Refused("refused", f"the journal's change {target} does not say which block it wrote")
        context = self.context()
        if rune not in context.spec.runes and _glyph_file_where(rune, context.spec) is None:
            raise Refused(
                "refused", f"the journal's change {target} names {rune}, which the server no longer loads"
            )
        path, file, text, located = self._block(rune, context.spec)
        block = located.block
        starts.setdefault(rune, kern_writer.block_sha(block))
        if block != after:
            raise self._conflict(
                file,
                block,
                f"the kern block of {file} changed since change {target}, so undo cannot put back what it found; fix it by hand",
            )
        try:
            new_text = located.with_block(before, file)
        except kern_writer.BlockRefused as refusal:
            raise Refused("refused", str(refusal)) from None
        checked = self._validate(context, rune, new_text)
        event = {
            "event": "undo",
            "undoes": target,
            "rune": rune,
            "file": file,
            "before": block,
            "after": before,
            "before_sha256": kern_writer.block_sha(block),
            "after_sha256": kern_writer.block_sha(before),
            **({} if pending is None else {"pending": pending}),
        }
        written = self._write(path, text, new_text, event, context, checked)
        return {
            "status": "undone",
            "seq": written["seq"],
            "undoes": target,
            "file": file,
            "delta": change.get("delta"),
        }

    def _drain_locked(self, starts: dict[str, str]) -> bool:
        """Apply every pending request in order, journaling each as applied, unchanged or dropped, and return whether none is left. A request whose application raises is dropped with the exception as its reason, so no request is retried for good; only the journal's own lock being busy (`kern_writer.JournalBusy`) leaves it, and the ones after it, for the next try, at most `JOURNAL_BUSY_TRIES` times before it is dropped too. Runs under the pass lock."""
        for seq, event in self.journal.pending_items():
            request = event.get("request")
            if not isinstance(request, dict):
                request = {}
            try:
                try:
                    if request.get("kind") == "undo":
                        undoes = request.get("undoes")
                        if not isinstance(undoes, int) or isinstance(undoes, bool):
                            raise DeltaInvalid("the queued undo does not name the change it undoes")
                        self._undo(undoes, starts, pending=seq)
                    elif request.get("kind") == "answer":
                        self._answer(parse_answer(request.get("answer")), starts, pending=seq)
                    else:
                        delta = request.get("delta")
                        outcome = self._edit(
                            parse_delta(delta), delta if isinstance(delta, dict) else {}, starts, pending=seq
                        )
                        if outcome["status"] == "unchanged":
                            self.journal.append({"event": "unchanged", "pending": seq})
                    self._busy.pop(seq, None)
                except kern_writer.JournalBusy:
                    tries = self._busy[seq] = self._busy.get(seq, 0) + 1
                    if tries < JOURNAL_BUSY_TRIES:
                        return False
                    self._drop(seq, request, f"the journal's lock stayed busy through {tries} tries")
                except Refused as refusal:
                    if refusal.status == "nothing":
                        self.journal.append({"event": "unchanged", "pending": seq})
                    else:
                        issues = "; ".join(f"{code}: {text}" for code, text in refusal.issues)
                        self._drop(
                            seq, request, refusal.message + (f" ({issues})" if issues else ""), refusal.pairs
                        )
                except Exception as error:
                    self._drop(seq, request, f"{type(error).__name__}: {error}")
            except kern_writer.JournalBusy:
                return False
        return True

    def _drop(self, seq: int, request: dict, reason: str, pairs: list[dict] | None = None) -> None:
        self._busy.pop(seq, None)
        self.journal.append(
            {
                "event": "dropped",
                "pending": seq,
                "reason": reason,
                "request": request,
                **({"pairs": pairs} if pairs else {}),
            }
        )

    def _reply(self, status: int, fields: dict) -> tuple[int, dict]:
        return status, {**fields, "values": self.values_payload(recheck=False)}

    def _queue(self, request: dict, rune: str | None, message: str) -> tuple[int, dict]:
        """Journal `request` as pending and answer 202, or 503 when the journal's lock stays busy."""
        try:
            event = self.journal.append(
                {"event": "pending", "request": request, **({"rune": rune} if rune else {})}
            )
        except kern_writer.JournalBusy as busy:
            return self._reply(
                503,
                {"status": "error", "message": f"the change was not written or queued: {busy}; try again"},
            )
        return self._reply(202, {"status": "pending", "seq": event["seq"], "message": message})

    def _locked_write(
        self, request: dict, rune: str | None, run: Callable[[dict[str, str]], dict]
    ) -> tuple[int, dict]:
        try:
            with self.hold_pass_lock():
                self._settle_unfinished()
                starts: dict[str, str] = {}
                if self._drain_locked(starts):
                    fields = run(starts)
                else:
                    fields = None
        except store_lock.LockBusy:
            return self._queue(
                request,
                rune,
                f"a cycle pass (pid {self.pass_holder() or 'unknown'}) is reading the runes; the change is written when it ends",
            )
        except Refused as refusal:
            return self._reply(
                refusal.code,
                {
                    "status": refusal.status,
                    "message": refusal.message,
                    "issues": refusal.issues,
                    **({"block": refusal.block} if refusal.block is not None else {}),
                    **({"pairs": refusal.pairs} if refusal.pairs is not None else {}),
                },
            )
        except kern_writer.JournalBusy as busy:
            return self._reply(
                503, {"status": "error", "message": f"the change was not written: {busy}; try again"}
            )
        except Exception as error:
            return self._reply(
                500, {"status": "error", "message": f"the write failed ({type(error).__name__}: {error})"}
            )
        if fields is None:
            return self._queue(
                request, rune, "earlier changes wait for the journal's lock; this one is written after them"
            )
        return self._reply(200, fields)

    @_settled
    def post_delta(self, body: object) -> tuple[int, dict]:
        """Answer `POST /kern`: the HTTP status and the reply, which always carries `GET /kern`'s answer as `values`."""
        try:
            sets = parse_delta(body)
        except DeltaInvalid as invalid:
            return self._reply(400, {"status": "invalid", "message": str(invalid)})
        assert isinstance(body, dict)
        return self._locked_write(
            {"kind": "delta", "delta": body},
            sets[0].scope.rune,
            lambda starts: self._edit(sets, body, starts),
        )

    @_settled
    def post_answer(self, body: object) -> tuple[int, dict]:
        """Answer `POST /kern/answer`, as the module docstring says: the HTTP status and the reply, which carries `GET /kern`'s answer as `values`."""
        try:
            answer = parse_answer(body)
        except DeltaInvalid as invalid:
            return self._reply(400, {"status": "invalid", "message": str(invalid)})
        repeated = self._repeated(answer)
        if repeated is not None:
            return repeated
        status, reply = self._locked_write(
            {"kind": "answer", "answer": answer.body}, None, lambda starts: self._answer(answer, starts)
        )
        # Another server on the tree may have written the answer since the journal was asked.
        return (self._repeated(answer) if reply["status"] == "nothing" else None) or (status, reply)

    def _repeated(self, answer: Answer) -> tuple[int, dict] | None:
        """Return the reply to an answer whose `id` the journal holds, from what came of it there, or None for a new `id`."""
        found = self.journal.answer(answer.id)
        if found is None:
            return None
        first, last = found
        body = first.get("answer") or (first.get("request") or {}).get("answer")
        if body != answer.body:
            return self._reply(
                400,
                {
                    "status": "invalid",
                    "message": f"the id {answer.id} is another answer's; give this one its own",
                },
            )
        kind = last["event"]
        if kind == "applied":
            return self._reply(200, {**self._answer_fields(last), "repeated": True, "undone": last["undone"]})
        fields = {"seq": first["seq"], "id": answer.id, "repeated": True}
        if kind == "pending":
            message = "the answer waits for a cycle pass to end"
            return self._reply(202, {"status": "pending", **fields, "message": message})
        if kind == "dropped":
            return self._reply(
                409,
                {
                    "status": "dropped",
                    **fields,
                    "message": last.get("reason", ""),
                    "pairs": last.get("pairs", []),
                },
            )
        return self._reply(200, {"status": "cancelled" if kind == "cancelled" else "nothing", **fields})

    @_settled
    def post_undo(self, body: object) -> tuple[int, dict]:
        """Answer `POST /kern/undo`, whose body names the journal `seq` of the change to undo (`{"undoes": seq}`), the `seq` a write's reply gave: a pending request's `seq` cancels it while it is still pending, journaled as `cancelled`, and reverts nothing; otherwise the change is undone as `_undo` says, or queued while a pass holds the lock."""
        undoes = body.get("undoes") if isinstance(body, dict) else None
        if not isinstance(undoes, int) or isinstance(undoes, bool):
            return self._reply(
                400, {"status": "invalid", "message": 'an undo names the change it undoes: {"undoes": <seq>}'}
            )
        if self.journal.is_pending(undoes):
            try:
                event = self.journal.append({"event": "cancelled", "pending": undoes})
            except kern_writer.JournalBusy as busy:
                return self._reply(
                    503, {"status": "error", "message": f"the undo was not recorded: {busy}; try again"}
                )
            return self._reply(200, {"status": "cancelled", "seq": event["seq"], "cancels": undoes})
        return self._locked_write(
            {"kind": "undo", "undoes": undoes}, None, lambda starts: self._undo(undoes, starts)
        )

    def drain(self) -> None:
        """Settle a change that was cut short, and then apply the pending requests, when the pass lock is free, leaving both for the next try while it is held, and the requests while the change cannot be settled."""
        if not self.journal.pending_count() and not self.unfinished_path.exists():
            return
        try:
            with self.hold_pass_lock():
                self._settle_unfinished()
                self._drain_locked({})
        except store_lock.LockBusy, Refused:
            return

    def _tick(self) -> None:
        unfinished = file_signature(self.unfinished_path)
        waits = self.journal.pending_count() or (unfinished is not None and unfinished != self._unsettled)
        if self._draining is not None or not waits or self.pass_holder() is not None:
            return
        future = self._writes.submit(self.drain)
        self._draining = future

        def done(finished) -> None:
            self._draining = None
            error = finished.exception()
            if error is not None:
                print(
                    f"kern: applying the pending changes failed: {type(error).__name__}: {error}", flush=True
                )

        future.add_done_callback(done)

    def handlers(self) -> list[tuple]:
        """Return the routes' Tornado handlers, for `serve.main` to put before the static files, having settled a change that was cut short, or printed why it cannot be, and start the timer that applies pending requests once a pass ends."""
        from tornado.ioloop import IOLoop, PeriodicCallback
        from tornado.web import RequestHandler

        routes = self
        why = self._unsettled_why()
        if why is not None:
            print(f"kern: {why[1]}", flush=True)
        PeriodicCallback(self._tick, DRAIN_INTERVAL_MS).start()

        def answer(handler: RequestHandler, status: int, reply: dict) -> None:
            handler.set_status(status)
            handler.set_header("Content-Type", "application/json; charset=utf-8")
            handler.finish(json.dumps(reply, ensure_ascii=False))

        async def written(post: Callable[[object], tuple[int, dict]], body: object) -> tuple[int, dict]:
            """Run a write on the writes' thread, and answer anything it raises as the JSON error reply, never as Tornado's HTML page."""
            try:
                return await IOLoop.current().run_in_executor(routes._writes, post, body)
            except Exception as error:
                return 500, {
                    "status": "error",
                    "message": f"the write failed ({type(error).__name__}: {error})",
                }

        def body_of(handler: RequestHandler) -> object:
            try:
                return json.loads(handler.request.body or b"null")
            except ValueError:
                return None

        class ValuesHandler(RequestHandler):
            def set_default_headers(self) -> None:
                self.set_header("Cache-Control", "no-store")

            async def get(self) -> None:
                try:
                    body = await routes.values_future()
                except Exception as error:
                    self.set_status(500)
                    self.set_header("Content-Type", "application/json")
                    self.finish(json.dumps({"error": f"{type(error).__name__}: {error}"}))
                    return
                self.set_header("Content-Type", "application/json; charset=utf-8")
                self.finish(body)

            async def post(self) -> None:
                status, reply = await written(routes.post_delta, body_of(self))
                answer(self, status, reply)

        class AnswerHandler(RequestHandler):
            def set_default_headers(self) -> None:
                self.set_header("Cache-Control", "no-store")

            async def post(self) -> None:
                status, reply = await written(routes.post_answer, body_of(self))
                answer(self, status, reply)

        class UndoHandler(RequestHandler):
            def set_default_headers(self) -> None:
                self.set_header("Cache-Control", "no-store")

            async def post(self) -> None:
                status, reply = await written(routes.post_undo, body_of(self))
                answer(self, status, reply)

        class ApartHandler(RequestHandler):
            def set_default_headers(self) -> None:
                self.set_header("Cache-Control", "no-store")

            async def post(self) -> None:
                status, reply = await written(routes.post_apart, body_of(self))
                answer(self, status, reply)

        class FeedHandler(RequestHandler):
            def set_default_headers(self) -> None:
                self.set_header("Cache-Control", "no-store")

            async def post(self) -> None:
                status, reply = await written(routes.post_feed, body_of(self))
                answer(self, status, reply)

        class ApproveHandler(RequestHandler):
            def set_default_headers(self) -> None:
                self.set_header("Cache-Control", "no-store")

            async def post(self) -> None:
                status, reply = await written(routes.post_approve, body_of(self))
                answer(self, status, reply)

        class InventoryHandler(RequestHandler):
            def set_default_headers(self) -> None:
                self.set_header("Cache-Control", "no-store")

            async def get(self) -> None:
                body = await IOLoop.current().run_in_executor(None, routes.inventory_bytes)
                if body is None:
                    self.set_status(404)
                    self.set_header("Content-Type", "application/json")
                    self.finish(
                        json.dumps(
                            {
                                "error": f"no {kern_inventory.KERN_INVENTORY_JSON} under {routes.build_out}; the build writes it (make artifact-cycle)"
                            }
                        )
                    )
                    return
                self.set_header("Content-Type", "application/json; charset=utf-8")
                self.finish(body)

        return [
            (r"/kern", ValuesHandler),
            (r"/kern/answer", AnswerHandler),
            (r"/kern/undo", UndoHandler),
            (r"/kern/apart", ApartHandler),
            (r"/kern/feed", FeedHandler),
            (r"/kern/approve", ApproveHandler),
            (r"/kern/inventory", InventoryHandler),
        ]
