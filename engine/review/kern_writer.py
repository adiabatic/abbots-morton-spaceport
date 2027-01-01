"""The kern editor's block writer and journal, which the review server's write routes run (`engine/review/kern_routes.py`). Nothing here loads the spec or resolves a value: the routes decide what a block holds, and this module turns records into text, text into records, and keeps the record of every write.

**The block.** A rune file's `kern:` block runs from the line that opens with `kern:` to the end of the file, `kern` being the file's last key (the spec loader's lint, `KERN_LAST_RULE` in `engine/spec-blood/lint.blood`); `split_file` cuts a file there, and `Located.with_block` puts a new block after the bytes before it, which it never reads past, so every byte before the `kern:` line is the file's own by construction. A file with no block gets one appended, and a block whose last record goes takes its `kern:` key with it, so the file is byte for byte what it was before its first record. The writer refuses (`BlockRefused`) a file that does not end on a newline before its block.

**A kern glyph's block.** A punctuation mark the registry lists as a kern glyph keeps the pairs it leads in a `kern:` list on its own entry of `glyph_data/punctuation.yaml`, a hand-kept file of many entries. `locate_glyph` finds the entry by its key under `glyphs:` (`<name>.prop`, or `<name>` where the file holds no such record) and cuts the file around the list, which must be the entry's last key, as a rune's is its file's: `Located` holds the text before it, the block as a rune file would write it (the entry's four-space indent taken off), and the text after it, and `Located.with_block` puts a new block back with that indent, so every byte outside the list is the file's own. An entry with no list gets one after its last line, and a list whose last record goes takes its `kern:` key with it. Everything below reads and writes a block in the unindented form, a rune's and a kern glyph's alike, and the journal holds it so.

**A kern group's block.** A kern group (`model.KernGroup`) keeps the pairs its marks lead in the `kern:` list of its own entry under `kern_groups:` in the same file. `locate_group` finds the entry by the group's name and cuts the file around the list as `locate_glyph` does, so the group's comments, its marks and every other list are bytes outside it. The list is a key the entry must have, so a list whose last record goes is left as `kern: []` (`Located.empty`), which reads as an empty block. An edit names the list's owner as `group:` and the group's name (`group_owner`), which no rune or mark is named.

**The form.** `render_block` writes the editor's form, the one `tools/reflow_yaml.py` keeps for a rune's `kern:` key: a block list with one flow-style record per line, through ruamel with the reflow tool's settings, so a reflow pass leaves the writer's output as it is. A new string (a `why`, or a name a scope writes) is written plain only when it is a letter followed by letters, digits, spaces and a few punctuation marks that are plain text in a flow mapping to every YAML reader, and is no word YAML 1.1 reads as a boolean or null; any other is written double-quoted, with ruamel's escapes (`_scalar`). The spec loader's YAML 1.2 reader and PyYAML, with which the tests read glyph_data/punctuation.yaml for the namer dot (`chain_runs.namer_dot_glyphs`), then read everything the writer writes as the same string. Every rendered block is read back with the loader's reader (`yaml_value`) to check that it says what the records say.

**The loader's reader.** `read_yaml` reads texts with the spec loader's own YAML reader (`ams spec read-yaml`, `engine/spec-blood/yaml.blood`), so the writer and the routes read a `kern:` block as the loader does.

**Reading a block back.** `parse_block` reads a block into its records, each a ruamel mapping that keeps its own key order and quoting, so a record the writer does not change is written back byte for byte: a hand-written record with a `class`, a family list, an `except`, a `bitmap` or an `entry` and its `why` among them. It refuses a block it cannot write back exactly, with a message that says what to fix by hand: a comment or a blank line inside the block, a multi-line string, anything after the list, a value the loader's YAML reader reads differently from ruamel or refuses (a number written with a leading zero, a tag), and a record not written as one flow mapping on a line of its own in the form `render_block` gives.

**Canonical order.** `canonical` sorts a block's records by follower, then from broader to narrower: a record naming no family (a `class` alone, or nothing) first, then by the code points of the first follower it names, so a ligature comes after its lead (`kern.rune_order_key`); within one follower, by how many keys narrow it (own-side `stance`, `entry` and `bitmap`, follower `stance`, `exit` and `bitmap`, and an `except`), a family list before a single family, and then by the record's own line.

**Scopes.** An edit names one record by its scope (`Scope`): the letters scope of a leading rune and a following rune is the record whose keys are only `right: {family: <following rune>}`, or `right: {glyph: <following kern glyph>}` once the scope is bound to the spec's kern glyphs (`Scope.bound`), and a facing pair's scope is the record whose own-side keys and `right` keys are exactly the two sides' keys, read from the side names `kern.Side.name` spells (`parse_side`): a leading side's stance, `entry` state and bound drawing, and a following side's rune as `family`, its stance, `exit` state and bound drawing. A record with a `class`, a family list or an `except` is never a scope's record, so the editor never rewrites one. When a facing pair's two sides are whole runes, its scope and the letters scope are one record. A group's scope (`group_scope`) is the record of the group's list whose `right` keys are exactly the following side's keys, a whole rune's or a mark's name among them.

**The journal** (`Journal`) is `var/kern/journal.ndjson` beside `var/kern/journal.lock`, which every append holds. Each line is one event, numbered by `seq`:

- `applied`: a delta written to a rune file, with the rune, its `file`, the whole block text `before` and `after` and their sha256s, the `delta` as the route took it, the time, and `pending` when it was a pending delta's. `rune` is the owner of the block: a rune, a kern glyph, or `group:` and a kern group's name, whose event also has `reaches`, for each of the delta's sets the `lead|follow` keys of the facing pairs the set decides.
- An `applied` event of an answer (`POST /kern/answer`) has no `rune` and no `delta`. It has the `answer` as the route took it and its `id`; `blocks`, one for each block it changed, with the `rune`, `file`, `before`, `after` and sha256s above; `reaches`, for each of the answer's sets the facing pairs the set decides, or for one that drops its record the ones the record decided; `kept`, the answers of `feed.json` it replaced (`before`, null where there was none) and wrote (`after`), by facing pair; and `changes`, the reply's.
- `undo`: the revert of the `applied` event `undoes` names, with the same fields, and for an answer its `blocks` and `kept` the other way round.
- `pending`: a request a running pass kept from the file (`request`, a delta, an answer or an undo), with the rune a delta edits.
- `dropped`: a pending request that no longer applied when the pass ended, or whose application raised, with its `reason` and, for an answer that no longer fits the values, the facing `pairs` that are why; `unchanged` closes a pending request that changed nothing, and `cancelled` one an undo took back before it was written.

`JournalState` folds the events: the pending requests in order, the dropped ones, the `applied` events no `undo` has reverted, the newest of which is the one an undo may revert, what settled each pending request, and the first event of each answer's `id`. The fold reads only what was appended since its last read, and starts over when the file is replaced or cut. An append that fails takes what it wrote off the file again. An append first ends the file on a newline, and the fold skips a line that is not a whole JSON object, so a torn append loses only itself.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import stat
import sys
import tempfile
import threading
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from datetime import datetime, timezone
from io import StringIO
from pathlib import Path
from typing import Any

from ruamel.yaml import YAML
from ruamel.yaml.comments import CommentedMap, CommentedSeq
from ruamel.yaml.error import YAMLError
from ruamel.yaml.scalarstring import DoubleQuotedScalarString

from engine.pipeline import kern
from engine.pipeline.model import CellId, KernFollower, KernRecord, Provenance
from engine.review import store_lock
from engine.tools import ams_program, closure_record

KERN_LINE = "kern:"
# The format of the document `ams spec read-yaml` writes.
YAML_FORMAT = "ams-spec-yaml/1"
JOURNAL_NAME = "journal.ndjson"
JOURNAL_LOCK_NAME = "journal.lock"
JOURNAL_LOCK_TIMEOUT_S = 10.0
DROPPED_KEPT = 20  # the newest dropped requests the fold keeps, which `GET /kern` reports
SETTLING_EVENTS = (
    "applied",
    "undo",
    "dropped",
    "unchanged",
    "cancelled",
)  # the events that close a pending request
OWN_KEYS = ("stance", "entry", "bitmap")
NARROWING_FOLLOWER_KEYS = ("stance", "exit", "bitmap")
LETTERS = "letters"
FACING = "facing"
GROUP = "group"
GROUP_OWNER = "group:"  # what an owner's name begins with when it is a kern group (`group_owner`)
_SIDE_NAME = re.compile(r"^([A-Za-z0-9_]+(?:\.[A-Za-z0-9]+)*)(?:\[([^\[\]]*)\])?$")
# A new string the writer may write plain (`_scalar`): a letter, then letters, digits, `_`, spaces and punctuation that no YAML reader treats as an indicator inside a flow mapping. A digit, sign or dot first could make a number, a timestamp or a sexagesimal; `:`, `#`, `?`, `,`, brackets, braces and `|` are indicators somewhere in some reader; and the characters a reader treats as a line break or does not print are outside the set.
_PLAIN_SCALAR = re.compile(r"[^\W\d_][\w .'()/!;~\u00b7\"=+%&<>-]*")
# The words a YAML 1.1 reader reads as a boolean or a null when written plain, compared lowercased.
_PLAIN_WORDS = frozenset({"y", "n", "yes", "no", "on", "off", "true", "false", "null"})
GLYPHS_LINE = "glyphs:"
# The top-level key of the kern glyph file that holds the kern groups.
KERN_GROUPS_KEY = "kern_groups"
GROUPS_LINE = f"{KERN_GROUPS_KEY}:"
GLYPH_ENTRY_INDENT = "  "  # the indent of an entry's key under a glyph file's `glyphs:` or `kern_groups:`
GLYPH_KEY_INDENT = "    "  # the indent of an entry's own keys, its `kern:` list among them

_yaml = YAML()
_yaml.preserve_quotes = True
_yaml.width = 1 << 30
_yaml.indent(mapping=2, sequence=2, offset=0)
# A ruamel `YAML` instance keeps its parser's and emitter's state on itself, so two threads using it at once corrupt each other's work; the writer thread and `GET /kern` (`kern_routes.block_refusal`) both reach it.
_yaml_lock = threading.Lock()


class BlockRefused(ValueError):
    """The writer cannot write this block, or this edit to it, back exactly; the message says what to fix by hand."""


class JournalBusy(RuntimeError):
    """Another process kept the journal's lock past `JOURNAL_LOCK_TIMEOUT_S`."""


class YamlRefused(ValueError):
    """The loader's YAML reader refuses a text (`read_yaml`): a syntax error, or a construct it refuses, such as a key a mapping holds twice, a plain integer with a leading zero, a tag or a second document; or the text's value has a mapping key JSON cannot carry as it is. `line` is the line the reader names, or None."""

    def __init__(self, message: str, line: int | None = None) -> None:
        super().__init__(message if line is None else f"line {line}: {message}")
        self.line = line


# What `read_yaml` has read, by its text: the text's documents, or its refusal. The review server's kern routes read every block on every `GET /kern`, so a text already read costs no process. It is emptied when it would pass `_TEXTS_READ_CAP` texts.
_TEXTS_READ: dict[str, list[Any] | YamlRefused] = {}
_TEXTS_READ_CAP = 4096
_TEXTS_READ_LOCK = threading.Lock()


def _universal_newlines(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def read_yaml(texts: Sequence[str]) -> list[list[Any] | YamlRefused]:
    """Read each text with the loader's YAML reader, as the loader reads a file, and return, in order, its documents as JSON values (none for a text that holds no document, one otherwise) or the reader's refusal (`YamlRefused`). The texts not read before in this process (`_TEXTS_READ`) are read in one `ams spec read-yaml` process. A mapping key reads as Python's `json.dumps` writes it: an integer key as its decimal digits, a boolean as `true` or `false`, null as `null`. The values are shared with every later caller that reads the same text, so a caller builds new containers instead of changing the ones it is given. Every call raises `closure_record.PROGRAM_EVENT`, since what it returns is the loader's answer whether or not this call started the process that gave it."""
    sys.audit(closure_record.PROGRAM_EVENT, "spec")
    texts = [_universal_newlines(text) for text in texts]
    with _TEXTS_READ_LOCK:
        known = {text: _TEXTS_READ[text] for text in texts if text in _TEXTS_READ}
    unread = list(dict.fromkeys(text for text in texts if text not in known))
    if unread:
        ams_program.ensure_built()
        answer = ams_program.invoke("spec", ["read-yaml"], stdin=json.dumps(unread).encode("utf-8"))
        if answer.returncode != 0:
            raise ams_program.RunError(
                f"ams spec read-yaml exited {answer.returncode}: {answer.stderr.decode(errors='replace').strip()}"
            )
        document = json.loads(answer.stdout)
        if not isinstance(document, dict) or document.get("format") != YAML_FORMAT:
            raise ams_program.RunError(
                f"ams spec read-yaml answered something other than an {YAML_FORMAT} document"
            )
        read = document["texts"]
        if not isinstance(read, list) or len(read) != len(unread):
            raise ams_program.RunError(
                f"ams spec read-yaml answered for other texts than the {len(unread)} it was given"
            )
        for text, entry in zip(unread, read):
            known[text] = (
                YamlRefused(entry["error"], entry["line"]) if "error" in entry else entry["documents"]
            )
        with _TEXTS_READ_LOCK:
            if len(_TEXTS_READ) + len(unread) > _TEXTS_READ_CAP:
                _TEXTS_READ.clear()
            _TEXTS_READ.update((text, known[text]) for text in unread)
    return [known[text] for text in texts]


def yaml_values(texts: Sequence[str]) -> list[Any]:
    """Return the value of each text's document as the loader's YAML reader reads it (`read_yaml`, one process for the texts not read before), None for a text that holds none. Raises `YamlRefused` for the first text the reader refuses."""
    values = []
    for read in read_yaml(texts):
        if isinstance(read, YamlRefused):
            raise read
        values.append(read[0] if read else None)
    return values


def yaml_value(text: str) -> Any:
    """Return the value of `text`'s document as the loader's YAML reader reads it (`yaml_values`), None for a text that holds none. Raises `YamlRefused` for a text the reader refuses."""
    (value,) = yaml_values([text])
    return value


def split_file(text: str) -> tuple[str, str]:
    """Return a rune file's text before its `kern:` line and its `kern:` block, the text from that line to the end of the file, which is empty when the file has none."""
    offset = 0
    for line in text.splitlines(keepends=True):
        if line.startswith(KERN_LINE):
            return text[:offset], text[offset:]
        offset += len(line)
    return text, ""


@dataclass(frozen=True)
class Located:
    """A kern block where its file holds it: the file's text before the block, the block in the unindented form a rune file writes (empty when the file holds none), the text after it, the indent the file gives each of the block's lines, and the text an empty block leaves in its place. A rune file's block runs to the end of the file with no indent; a kern glyph's and a kern group's sit inside their entries (`locate_glyph`, `locate_group`)."""

    prefix: str
    block: str
    suffix: str = ""
    indent: str = ""
    empty: str = ""

    def with_block(self, block: str, file: str) -> str:
        """Return the file with `block`, in the unindented form, in place of this one (none when it is empty). Raises `BlockRefused` for a block that would follow a line with no newline."""
        if block and self.prefix and not self.prefix.endswith("\n"):
            raise BlockRefused(
                f"{file} does not end on a newline, so a kern block cannot be appended to it; end its last line and try again"
            )
        if not block:
            return self.prefix + self.empty + self.suffix
        if self.indent:
            block = "".join(self.indent + line for line in block.splitlines(keepends=True))
        return self.prefix + block + self.suffix


def locate_rune(text: str) -> Located:
    """Return a rune file's kern block where the file holds it (`split_file`)."""
    prefix, block = split_file(text)
    return Located(prefix, block)


def group_owner(name: str) -> str:
    """Return the owner an edit, a journal event and a pending request name for the kern list of the kern group `name`."""
    return f"{GROUP_OWNER}{name}"


def owner_group(owner: str) -> str | None:
    """Return the kern group whose list `owner` names, or None when it names a rune or a kern glyph."""
    return owner[len(GROUP_OWNER) :] if owner.startswith(GROUP_OWNER) else None


def locate_glyph(text: str, name: str, file: str) -> Located:
    """Return the kern list of the kern glyph `name` where the glyph file `text` holds it, as the module docstring says. Raises `BlockRefused` when the file has no entry for the glyph, the entry is not a block mapping with lines of its own, or its `kern:` list is not its last key."""
    lines = text.splitlines(keepends=True)
    start = _entry_line(lines, GLYPHS_LINE, (f"{name}.prop", name))
    if start is None:
        raise BlockRefused(
            f"{file} has no entry for {name} written as a block mapping (`{GLYPH_ENTRY_INDENT}{name}.prop:` on a line of its own), so the editor cannot find where its kern list goes"
        )
    return _locate_entry(lines, start, name, file)


def locate_group(text: str, name: str, file: str) -> Located:
    """Return the kern list of the kern group `name` where the glyph file `text` holds it, as the module docstring says. Raises `BlockRefused` as `locate_glyph` does."""
    lines = text.splitlines(keepends=True)
    start = _entry_line(lines, GROUPS_LINE, (name,))
    if start is None:
        raise BlockRefused(
            f"{file} has no kern group {name} written as a block mapping (`{GLYPH_ENTRY_INDENT}{name}:` on a line of its own under `{GROUPS_LINE}`), so the editor cannot find its kern list"
        )
    return _locate_entry(
        lines, start, f"the kern group {name}", file, f"{GLYPH_KEY_INDENT}{KERN_LINE} []{line_ending(text)}"
    )


def _entry_line(lines: Sequence[str], section: str, keys: Iterable[str]) -> int | None:
    """Return the index of the line that opens the entry of the first of `keys` a glyph file has under its top-level key `section`, or None when it has none of them."""
    opens = next((index for index, line in enumerate(lines) if line.startswith(section)), None)
    if opens is None:
        return None
    closes = opens + 1
    while closes < len(lines) and (not lines[closes].strip() or lines[closes][0] in " #"):
        closes += 1
    for key in keys:
        head = re.compile(rf"^{GLYPH_ENTRY_INDENT}{re.escape(key)}:\s*(#.*)?$")
        for index in range(opens + 1, closes):
            if head.match(lines[index].rstrip("\r\n")):
                return index
    return None


def _locate_entry(lines: Sequence[str], start: int, label: str, file: str, empty: str = "") -> Located:
    """Return the kern list of the entry that opens on line `start`, which a refusal names by `label`. `empty` is the line the entry holds in place of a list with no record, for an entry that must have the key."""
    end = start + 1
    while end < len(lines) and (not lines[end].strip() or lines[end].startswith(GLYPH_KEY_INDENT)):
        end += 1
    while end > start + 1 and not lines[end - 1].strip():
        end -= 1
    opens = next(
        (
            index
            for index in range(start + 1, end)
            if lines[index].rstrip("\r\n") == f"{GLYPH_KEY_INDENT}{KERN_LINE}" or lines[index] == empty
        ),
        None,
    )
    if opens is None:
        if any(line.startswith(f"{GLYPH_KEY_INDENT}{KERN_LINE}") for line in lines[start + 1 : end]):
            raise BlockRefused(
                f"the kern: key of {label} in {file} is not a block list on the lines after it; write it as one record per line by hand"
            )
        return Located("".join(lines[:end]), "", "".join(lines[end:]), GLYPH_KEY_INDENT, empty)
    closes = opens + 1
    while closes < end and lines[closes].startswith((f"{GLYPH_KEY_INDENT}-", f"{GLYPH_KEY_INDENT} ")):
        closes += 1
    if closes != end:
        raise BlockRefused(
            f"the entry of {label} in {file} has keys after kern:, which must be the entry's last key; move them above it"
        )
    block = "".join(line[len(GLYPH_KEY_INDENT) :] for line in lines[opens:closes])
    if lines[opens] == empty:
        block = ""
    return Located("".join(lines[:opens]), block, "".join(lines[closes:]), GLYPH_KEY_INDENT, empty)


def line_ending(text: str) -> str:
    """Return the line ending a file uses, `\\r\\n` when its first line ends with one and `\\n` otherwise, which the writer gives every line of a block it writes there."""
    index = text.find("\n")
    return "\r\n" if index > 0 and text[index - 1] == "\r" else "\n"


def read_text(path: Path) -> str:
    """Return a file's text as its bytes hold it, with no newline translation, so a CRLF file's bytes before its block are written back as they were."""
    return Path(path).read_bytes().decode("utf-8")


def replace_text(path: Path, text: str, staging_dir: Path) -> None:
    """Put `text` in place of `path` atomically: a staging file in `staging_dir`, outside version control, given the file's mode, or 0644 when there is no such file yet, and renamed over it, so nothing but the rune file itself is ever written under `glyph_data/`."""
    staging_dir = Path(staging_dir)
    staging_dir.mkdir(parents=True, exist_ok=True)
    fd, staging = tempfile.mkstemp(prefix=f"{Path(path).name}.", suffix=".partial", dir=staging_dir)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(text.encode("utf-8"))
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(staging, stat.S_IMODE(Path(path).stat().st_mode) if Path(path).exists() else 0o644)
        os.replace(staging, path)
    except BaseException:
        Path(staging).unlink(missing_ok=True)
        raise


def sync(path: Path) -> None:
    """Put a file's bytes, or a directory's names, on the disk before anything that is written after them."""
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def block_sha(block: str) -> str:
    return hashlib.sha256(block.encode()).hexdigest()


def plain(node: Any) -> Any:
    """Return a parsed YAML node as plain Python data: dicts, lists, and the scalars' own types."""
    if isinstance(node, dict):
        return {str(key): plain(value) for key, value in node.items()}
    if isinstance(node, list):
        return [plain(item) for item in node]
    if isinstance(node, bool) or node is None:
        return node
    if isinstance(node, int):
        return int(node)
    if isinstance(node, str):
        return str(node)
    return node


def _has_comments(node: Any) -> bool:
    if isinstance(node, (CommentedMap, CommentedSeq)):
        if node.ca.comment or node.ca.items:
            return True
        children = node.values() if isinstance(node, CommentedMap) else node
        return any(_has_comments(child) for child in children)
    return False


def _multiline(node: Any) -> bool:
    if isinstance(node, dict):
        return any(_multiline(value) for value in node.values())
    if isinstance(node, list):
        return any(_multiline(item) for item in node)
    return isinstance(node, str) and "\n" in node


def _dump(records: Sequence[CommentedMap] | None) -> str:
    top = CommentedMap()
    if records is None:
        top["kern"] = None
    else:
        seq = CommentedSeq(records)
        seq.fa.set_block_style()
        for record in records:
            record.fa.set_flow_style()
        top["kern"] = seq
    buffer = StringIO()
    with _yaml_lock:
        _yaml.dump(top, buffer)
    return buffer.getvalue()


def render_block(records: Sequence[CommentedMap], newline: str = "\n") -> str:
    """Return the block that holds `records` in their order, in the editor's form with each line ending in `newline`, or the empty string for none. The block is read back with the spec loader's YAML reader (`yaml_value`), and one that does not say what the records say raises `BlockRefused`."""
    if not records:
        return ""
    text = _dump(records)
    try:
        back = yaml_value(text)
    except YamlRefused as error:
        raise BlockRefused(f"the written kern block does not read back ({error})") from None
    if not isinstance(back, dict) or back.get("kern") != [plain(record) for record in records]:
        raise BlockRefused("the written kern block reads back as other records than the ones written")
    return text.replace("\n", newline)


def parse_block(block: str, file: str, newline: str = "\n") -> list[CommentedMap]:
    """Return the records of `block`, whose lines end in `newline`, as ruamel mappings that keep their key order and quoting, or raise `BlockRefused` naming what keeps the writer from writing the block back exactly. An empty block has none."""
    if not block:
        return []
    written = block
    block = block.replace("\r\n", "\n")
    if "\r" in block or block.replace("\n", newline) != written:
        raise BlockRefused(
            f"the kern block of {file} does not end each of its lines the way the file's first line ends; give them one line ending by hand"
        )
    try:
        with _yaml_lock:
            top = _yaml.load(block)
    except YAMLError as error:
        raise BlockRefused(
            f"the kern block of {file} does not parse on its own ({type(error).__name__}); fix it by hand"
        ) from None
    if not isinstance(top, CommentedMap) or list(top) != ["kern"]:
        raise BlockRefused(
            f"{file} has keys after kern:, which must be the file's last key; move them above it"
        )
    raw = top["kern"]
    if raw is not None and not isinstance(raw, CommentedSeq):
        raise BlockRefused(f"the kern: key of {file} is not a list of records; fix it by hand")
    if _has_comments(top):
        raise BlockRefused(
            f"the kern block of {file} holds a comment or a blank line, which the editor cannot keep; move a rationale into the record's why: and delete the comment or the blank line by hand"
        )
    entries = list(raw or ())
    if not all(isinstance(entry, CommentedMap) for entry in entries):
        raise BlockRefused(f"the kern block of {file} holds an entry that is not a record; fix it by hand")
    records: list[CommentedMap] = [entry for entry in entries if isinstance(entry, CommentedMap)]
    if _multiline(plain(records)):
        raise BlockRefused(
            f"the kern block of {file} holds a multi-line string; make each record's why: one line by hand"
        )
    try:
        loaded = yaml_value(block)
    except YamlRefused:
        loaded = None
    if not isinstance(loaded, dict) or (loaded.get("kern") or []) != plain(records):
        raise BlockRefused(
            f"the kern block of {file} holds what the spec loader reads differently from the editor's YAML or refuses (a number written with a leading zero, a tag, a key given twice); fix it by hand"
        )
    if _dump(records if raw is not None else None) != block:
        raise BlockRefused(
            f"the kern block of {file} is not one flow-style record per line; run `uv run python tools/reflow_yaml.py {file}` and check the result"
        )
    return records


def _follower_order(data: Mapping[str, Any], order_key: Callable[[str], tuple[int, ...]]) -> tuple:
    family = _named_followers(data)
    families = [family] if isinstance(family, str) else list(family or ())
    if not families:
        return (0,)
    return (1, order_key(families[0]))


def _named_followers(data: Mapping[str, Any]) -> Any:
    """Return what a record's `right` names its followers by, as written: its `family`, or its `glyph` for a kern glyph follower."""
    right = data.get("right", {})
    return right.get("family") or right.get("glyph")


def _narrowness(data: Mapping[str, Any]) -> int:
    right = data.get("right", {})
    count = sum(key in data for key in OWN_KEYS)
    count += sum(key in right for key in NARROWING_FOLLOWER_KEYS)
    return count + ("except" in right)


def canonical(
    records: Iterable[CommentedMap], order_key: Callable[[str], tuple[int, ...]]
) -> list[CommentedMap]:
    """Return `records` in the block's canonical order, as the module docstring says. `order_key` gives a rune's code-point key (`kern.rune_order_key`)."""

    def key(record: CommentedMap) -> tuple:
        data = plain(record)
        family = _named_followers(data)
        single = isinstance(family, str)
        return (_follower_order(data, order_key), _narrowness(data), single, record_line(record))

    return sorted(records, key=key)


def _scalar(value: str) -> str:
    """Return `value` as the writer puts it in a record: plain when it matches `_PLAIN_SCALAR`, ends on no space and is none of `_PLAIN_WORDS`, and double-quoted otherwise, so the spec loader's YAML reader and PyYAML read it as `value` wherever it stands."""
    plain = _PLAIN_SCALAR.fullmatch(value) and not value.endswith(" ") and value.lower() not in _PLAIN_WORDS
    return value if plain else DoubleQuotedScalarString(value)


@dataclass(frozen=True)
class Side:
    """One side as a side name spells it (`kern.Side.name`): its rune and the keys that narrow it."""

    rune: str
    stance: str | None = None
    state: str | None = None
    bitmap: str | None = None


def parse_side(name: str, facing: str) -> Side:
    """Read a side name, `qsNo`, `qsNo[flipped]`, `qsGay[sole entry=baseline]`, or `qsTea[half exit=x-height bitmap=padded-left-1]`, on the `facing` (`kern.LEADING` or `kern.FOLLOWING`) side. Raises `ValueError` for a name that is not one."""
    match = _SIDE_NAME.match(name)
    if match is None:
        raise ValueError(f"{name!r} is not a side name")
    rune, inside = match.group(1), match.group(2)
    state_key = "entry" if facing == kern.LEADING else "exit"
    stance = state = bitmap = None
    for index, token in enumerate((inside or "").split()):
        key, has_value, value = token.partition("=")
        if not has_value:
            if index != 0:
                raise ValueError(f"{name!r} names its stance after another key")
            stance = token
        elif key == state_key and state is None:
            state = value
        elif key == "bitmap" and bitmap is None:
            bitmap = value
        else:
            raise ValueError(f"{name!r} has a key a {facing} side does not take ({key})")
    if inside is not None and stance is None and state is None and bitmap is None:
        raise ValueError(f"{name!r} has empty brackets")
    return Side(rune, stance, state, bitmap)


@dataclass(frozen=True)
class Scope:
    """The record an edit names: the owner of the block that holds it (the leading rune, a kern glyph, or a kern group as `group_owner` names it), its own-side keys, and its `right` keys, each only where it is set."""

    kind: str
    rune: str
    own: tuple[tuple[str, str], ...]
    right: tuple[tuple[str, str], ...]

    @property
    def group(self) -> str | None:
        """The kern group whose list holds the record, or None when a rune or a kern glyph leads."""
        return owner_group(self.rune)

    @property
    def follow_rune(self) -> str:
        right = dict(self.right)
        return right["glyph"] if "glyph" in right else right["family"]

    @property
    def label(self) -> str:
        own = dict(self.own)
        lead = kern.Side(
            self.group or self.rune, kern.LEADING, own.get("stance"), own.get("entry"), own.get("bitmap")
        ).name
        right = dict(self.right)
        follow = kern.Side(
            self.follow_rune, kern.FOLLOWING, right.get("stance"), right.get("exit"), right.get("bitmap")
        ).name
        return f"{lead} | {follow}"

    def bound(self, kern_glyphs: Iterable[str]) -> "Scope":
        """Return this scope with a follower that is one of `kern_glyphs` named by `glyph`, as a record names a kern glyph, where a scope read from a request names every follower by `family`."""
        right = dict(self.right)
        if right.get("family") not in set(kern_glyphs):
            return self
        return Scope(self.kind, self.rune, self.own, (("glyph", right["family"]),))

    def fits(self, cell: CellId) -> bool:
        """Return whether the scope's `right` keys fit a following cell, as the kern stage reads them (`KernAtom.fits` in `engine/kernel-blood/kern_records.blood`): its rune or its mark, its stance, its exit state, and the drawing its last `bind` adjustment names."""
        right = dict(self.right)
        bound = None
        for adjustment in cell.adjustments:
            if adjustment.startswith(("en-bind-", "ex-bind-")):
                bound = adjustment[len("en-bind-") :]
        return cell.rune == self.follow_rune and all(
            right.get(key) in (None, state)
            for key, state in (("stance", cell.stance), ("exit", cell.exit or "none"), ("bitmap", bound))
        )

    def matches(self, record: Mapping[str, Any]) -> bool:
        data = plain(record)
        own = {key: data[key] for key in OWN_KEYS if key in data}
        return own == dict(self.own) and data.get("right") == dict(self.right)

    def record(self, by: int, why: str | None) -> CommentedMap:
        """Return a new record of this scope with `by` and, when given, `why`, in the canonical key order."""
        node = CommentedMap()
        for key, value in self.own:
            node[key] = _scalar(value)
        right = CommentedMap()
        for key, value in self.right:
            right[key] = _scalar(value)
        right.fa.set_flow_style()
        node["right"] = right
        node["by"] = by
        if why:
            node["why"] = _scalar(why)
        return node


def letters_scope(lead: str, follow: str) -> Scope:
    return Scope(LETTERS, lead, (), (("family", follow),))


def facing_scope(lead: str, follow: str) -> Scope:
    """Return the scope of the facing pair whose sides are named `lead` and `follow`. Raises `ValueError` when either is not a side name."""
    leading = parse_side(lead, kern.LEADING)
    own = tuple(
        (key, value)
        for key, value in (("stance", leading.stance), ("entry", leading.state), ("bitmap", leading.bitmap))
        if value is not None
    )
    return Scope(FACING, leading.rune, own, _follower_keys(follow))


def kerned_by_itself(pair: kern.FacingPair) -> bool:
    """Whether the pair's break has a shape on either side that is kerned by itself for the letter joined to it: one its side names by its drawing, such as a `kern_apart` or `pad_left` record's copy."""
    return pair.following.bitmap is not None or pair.leading.bitmap is not None


def group_scope(name: str, follow: str) -> Scope:
    """Return the scope of the record that kerns every mark of the kern group `name` before the following side `follow`, a whole rune or a mark among them. Raises `ValueError` when `follow` is not a side name."""
    return Scope(GROUP, group_owner(name), (), _follower_keys(follow))


def _follower_keys(name: str) -> tuple[tuple[str, str], ...]:
    """Return the `right` keys that name the following side `name`, or raise `ValueError` when it is not a side name."""
    following = parse_side(name, kern.FOLLOWING)
    return tuple(
        (key, value)
        for key, value in (
            ("family", following.rune),
            ("stance", following.stance),
            ("exit", following.state),
            ("bitmap", following.bitmap),
        )
        if value is not None
    )


def scope_index(records: Sequence[CommentedMap], scope: Scope, file: str) -> int | None:
    """Return the index of the scope's record in `records`, None when it has none, and raise `BlockRefused` when several records are the scope's."""
    found = [index for index, record in enumerate(records) if scope.matches(record)]
    if len(found) > 1:
        raise BlockRefused(
            f"{file} holds {len(found)} records for {scope.label}; merge them into one by hand"
        )
    return found[0] if found else None


def record_line(record: CommentedMap) -> str:
    """Return the line `render_block` writes for the record, without its newline."""
    return _dump([copy.deepcopy(record)]).splitlines()[1]


def with_value(record: CommentedMap, by: int, why: str | None) -> CommentedMap:
    """Return a copy of `record` with `by` and, when `why` is not None, its `why` set (an empty string removes it), every other key as written, a `why` equal to the one it holds included."""
    node = copy.deepcopy(record)
    node["by"] = by
    if why is not None:
        if not why:
            if "why" in node:
                del node["why"]
        elif node.get("why") != why:
            node["why"] = _scalar(why)
    return node


def _follower(raw: Mapping[str, Any]) -> KernFollower:
    family = raw.get("family")
    glyph = raw.get("glyph")
    return KernFollower(
        family=(family,) if isinstance(family, str) else tuple(family or ()),
        klass=raw.get("class"),
        stance=raw.get("stance"),
        exit=raw.get("exit"),
        bitmap=raw.get("bitmap"),
        except_=tuple(_follower(item) for item in raw.get("except", ())),
        glyph=(glyph,) if isinstance(glyph, str) else tuple(glyph or ()),
    )


def kern_record(rune: str, record: Mapping[str, Any], provenance: Provenance) -> KernRecord:
    """Return the `KernRecord` the spec loader builds from one record of `rune`'s block, so the routes can resolve a block before it is written."""
    data = plain(record)
    return KernRecord(
        rune=rune,
        right=_follower(data["right"]),
        by=data["by"],
        stance=data.get("stance"),
        entry=data.get("entry"),
        bitmap=data.get("bitmap"),
        why=data.get("why"),
        provenance=provenance,
    )


def record_sides(rune: str, record: Mapping[str, Any]) -> list[str] | None:
    """Return the two side names whose facing pair's scope is this record of `rune`'s block, as written, or None for a record with a `class`, a family list or a glyph list (one of one name among them) or an `except`, which is no scope's."""
    data = plain(record)
    right = data.get("right") if isinstance(data, dict) else None
    if isinstance(right, dict) and isinstance(right.get("glyph"), str) and list(right) == ["glyph"]:
        return [
            kern.Side(rune, kern.LEADING, data.get("stance"), data.get("entry"), data.get("bitmap")).name,
            right["glyph"],
        ]
    if (
        not isinstance(right, dict)
        or not isinstance(right.get("family"), str)
        or "class" in right
        or "except" in right
    ):
        return None
    return [
        kern.Side(rune, kern.LEADING, data.get("stance"), data.get("entry"), data.get("bitmap")).name,
        kern.Side(
            right["family"], kern.FOLLOWING, right.get("stance"), right.get("exit"), right.get("bitmap")
        ).name,
    ]


def follower_narrowness(right: KernFollower) -> int:
    """Return how many of `stance`, `exit` and `bitmap` narrow a record's follower."""
    return sum(value is not None for value in (right.stance, right.exit, right.bitmap))


def record_narrow(record: KernRecord) -> bool:
    """Return whether the record names any key that narrows it below the two letters: an own-side `stance`, `entry` or `bitmap`, or a follower's `stance`, `exit` or `bitmap`."""
    right = record.right
    return any(
        value is not None
        for value in (record.stance, record.entry, record.bitmap, right.stance, right.exit, right.bitmap)
    )


def now_stamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


@dataclass
class JournalState:
    """The journal folded: the last `seq`; the pending requests by `seq`, in order; the newest dropped ones; each `applied` event's offset in the file; the `applied` events no `undo` has reverted, oldest first (`stack`); for each pending request no longer pending, the event that settled it (`settled`, its kind, its `seq`, a drop's reason and its offset); and for each answer's `id` the `seq` and the offset of the event that wrote it, or of the first one that queued it while none has (`answers`), so an `id` queued twice, by two servers, is answered as written once either is."""

    seq: int = 0
    pending: dict[int, dict] = field(default_factory=dict)
    dropped: list[dict] = field(default_factory=list)
    applied: dict[int, int] = field(default_factory=dict)
    undone: set[int] = field(default_factory=set)
    stack: list[int] = field(default_factory=list)
    settled: dict[int, dict] = field(default_factory=dict)
    answers: dict[str, tuple[int, int]] = field(default_factory=dict)

    def fold(self, event: dict, offset: int) -> None:
        seq = event.get("seq")
        if not isinstance(seq, int):
            return
        self.seq = max(self.seq, seq)
        kind = event.get("event")
        closes = event.get("pending")
        if isinstance(closes, int) and kind in SETTLING_EVENTS:
            self.pending.pop(closes, None)
            self.settled[closes] = {
                "event": kind,
                "seq": seq,
                "reason": event.get("reason"),
                "offset": offset,
            }
        answer = event.get("answer") if kind == "applied" else None
        if kind == "pending" and isinstance(event.get("request"), dict):
            answer = event["request"].get("answer")
        if isinstance(answer, dict) and isinstance(answer.get("id"), str):
            if kind == "applied" or answer["id"] not in self.answers:
                self.answers[answer["id"]] = (seq, offset)
        if kind == "applied":
            self.applied[seq] = offset
            self.stack.append(seq)
        elif kind == "undo" and isinstance(event.get("undoes"), int):
            undoes = event["undoes"]
            self.undone.add(undoes)
            if self.stack and self.stack[-1] == undoes:
                self.stack.pop()
            elif undoes in self.stack:
                self.stack.remove(undoes)
        elif kind == "pending":
            self.pending[seq] = event
        elif kind == "dropped":
            self.dropped = [*self.dropped[-(DROPPED_KEPT - 1) :], event]

    def undo_target(self) -> int | None:
        """Return the `seq` of the newest `applied` event no `undo` has reverted, or None."""
        return self.stack[-1] if self.stack else None


class Journal:
    """The kern editor's journal under `directory` (`var/kern/`), as the module docstring says. One instance serves a process; its methods are safe across its threads, and each reads only what was appended since the last read, so its cost does not grow with the journal. `id` names the file the fold read (its inode and the digest of its first line), so a reader that holds a `seq` from a journal since deleted or replaced can tell its `seq`s started over."""

    def __init__(self, directory: Path) -> None:
        self.path = Path(directory) / JOURNAL_NAME
        self.lock_path = Path(directory) / JOURNAL_LOCK_NAME
        self._mutex = threading.Lock()
        self._state = JournalState()
        self._read_to = 0
        self._inode: int | None = None
        self._id: str | None = None

    def _refresh(self) -> JournalState:
        try:
            stat = self.path.stat()
        except FileNotFoundError:
            self._state, self._read_to, self._inode, self._id = JournalState(), 0, None, None
            return self._state
        if stat.st_ino != self._inode or stat.st_size < self._read_to:
            self._state, self._read_to, self._inode, self._id = JournalState(), 0, stat.st_ino, None
        if stat.st_size == self._read_to:
            return self._state
        with self.path.open("rb") as handle:
            handle.seek(self._read_to)
            offset = self._read_to
            for line in handle:
                if not line.endswith(b"\n"):
                    break
                if offset == 0:
                    self._id = f"{stat.st_ino}:{hashlib.sha256(line).hexdigest()[:16]}"
                try:
                    event = json.loads(line)
                except ValueError:
                    event = None
                if isinstance(event, dict):
                    self._state.fold(event, offset)
                offset += len(line)
            self._read_to = offset
        return self._state

    def summary(self) -> dict:
        """Return what `GET /kern` reports of the journal: its `id`, its last `seq`, how many requests are pending, and the newest dropped ones, newest first."""
        with self._mutex:
            state = self._refresh()
            return {
                "id": self._id,
                "seq": state.seq,
                "pending": len(state.pending),
                "dropped": [
                    {
                        "seq": event.get("seq"),
                        "time": event.get("time"),
                        "pending": event.get("pending"),
                        "reason": event.get("reason", ""),
                        "request": event.get("request"),
                        "pairs": event.get("pairs", []),
                    }
                    for event in reversed(state.dropped)
                ],
            }

    def pending_items(self) -> list[tuple[int, dict]]:
        """Return the pending requests by `seq`, in order."""
        with self._mutex:
            return list(self._refresh().pending.items())

    def pending_count(self) -> int:
        with self._mutex:
            return len(self._refresh().pending)

    def is_pending(self, seq: int) -> bool:
        with self._mutex:
            return seq in self._refresh().pending

    def settled(self, seq: int) -> dict | None:
        """Return the event that settled the pending request `seq` (its kind, its `seq` and a drop's reason), or None while it is pending or was never one."""
        with self._mutex:
            found = self._refresh().settled.get(seq)
            return dict(found) if found is not None else None

    def undo_target(self) -> int | None:
        with self._mutex:
            return self._refresh().undo_target()

    def applied(self, seq: int) -> dict | None:
        """Return the `applied` event `seq` as written, or None when there is none, and whether an `undo` reverted it under `undone`."""
        with self._mutex:
            state = self._refresh()
            offset = state.applied.get(seq)
            undone = seq in state.undone
        if offset is None:
            return None
        return {**self._event_at(offset), "undone": undone}

    def close_line(self) -> None:
        """End the journal's last line when it is a whole event without its newline, which a server killed inside `append` can leave, so that it reads as written now and not once the next event is appended after it. Raises `JournalBusy` as `append` does."""
        if not self._open_event():
            return
        with self._mutex, self._held():
            if self._open_event():
                with self.path.open("ab", buffering=0) as handle:
                    handle.write(b"\n")
                    os.fsync(handle.fileno())

    def _open_event(self) -> bool:
        """Return whether the journal ends in a whole event with no newline after it."""
        try:
            tail = self.path.read_bytes().rpartition(b"\n")[2]
            return isinstance(json.loads(tail), dict) if tail else False
        except FileNotFoundError, ValueError:
            return False

    def undone(self, seq: int) -> bool:
        """Return whether an `undo` reverted the `applied` event `seq`."""
        with self._mutex:
            return seq in self._refresh().undone

    def answer(self, name: str) -> tuple[dict, dict] | None:
        """Return the event that holds the answer whose `id` is `name` (`JournalState.answers`), and the event that says what came of it: the same one for an answer that is written or still pending, with `undone` when an `undo` reverted it, and otherwise the one that settled it. None when no answer has the `id`."""
        with self._mutex:
            state = self._refresh()
            found = state.answers.get(name)
            if found is None:
                return None
            seq, offset = found
            settled = state.settled.get(seq)
            last = settled["offset"] if settled is not None else offset
            undone = (settled["seq"] if settled is not None else seq) in state.undone
        return self._event_at(offset), {**self._event_at(last), "undone": undone}

    @contextmanager
    def _held(self) -> Iterator[None]:
        try:
            with store_lock.hold_flock(self.lock_path, timeout=JOURNAL_LOCK_TIMEOUT_S):
                yield
        except store_lock.LockBusy:
            raise JournalBusy(f"another process holds {self.lock_path}") from None

    def _event_at(self, offset: int) -> dict:
        with self.path.open("rb") as handle:
            handle.seek(offset)
            return json.loads(handle.readline())

    def append(self, event: dict) -> dict:
        """Append `event` with the next `seq` and the time, under the journal's lock, and return it as written. Raises `JournalBusy` when another holder keeps the lock past `JOURNAL_LOCK_TIMEOUT_S`."""
        with self._mutex, self._held():
            state = self._refresh()
            written = {"seq": state.seq + 1, "time": now_stamp(), **event}
            line = json.dumps(written, ensure_ascii=False).encode() + b"\n"
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a+b", buffering=0) as handle:
                end = handle.seek(0, os.SEEK_END)
                if end > 0:
                    handle.seek(-1, os.SEEK_END)
                    if handle.read(1) != b"\n":
                        line = b"\n" + line
                try:
                    left = memoryview(line)
                    while left:
                        left = left[handle.write(left) :]
                    os.fsync(handle.fileno())
                except BaseException:
                    with suppress(OSError):
                        handle.truncate(end)
                    raise
            self._refresh()
            return written
