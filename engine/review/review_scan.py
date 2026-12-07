"""The Python side of the review corpus's candidate scan, which the sweep binary runs (`ams-sweep review-scan`, whose module `engine/sweep-rs/src/review_scan.rs` specifies the scan, its request and its answer): `scan` writes the request (`write_request`), runs one process at the width `scan_threads` derives, and reads the answer strictly (`read_answer`), each configuration's substitutions, quiet records, join-row texts, witness finds and count of texts shaped. The corpus build (`diff_units.UnitFinder`) and the accept's sweep (`engine/review/accept_sweep.py`) each scan through it; `engine/tools/sweep_binary.py` builds and spawns the binary."""

from __future__ import annotations

import json
import os
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import NamedTuple

from fontTools.ttLib import TTFont

from engine.tools import memory_budget, sweep_binary
from engine.tools.peak_rss import ReapedPeaks

# The `format` of a request and of its answer, which `review_scan.rs`'s `REQUEST_FORMAT` and `ANSWER_FORMAT` name.
REQUEST_FORMAT = "ams-review-scan-request/2"
ANSWER_FORMAT = "ams-review-scan-answer/2"
# Where a join row's text came from, as the scan names it (`review_scan.rs`'s `Source`): a candidate the main scan saw it in, which a row with no text keeps too, the kerning inventory's text, an extended text, or the bounded pair search.
SOURCES = ("candidate", "inventory", "extended", "search")
# What one worker of the `review-scan` process holds, the divisor of `scan_threads`. A worker holds a HarfBuzz shaper over each font, which maps the font file and loads its layout tables at the first text, its scratch runs, and the reductions of the item it is on. The process holds the rest until its scan ends, a share that grows with the diff, with its changed letters times its configurations and with its changed join rows: the request, every configuration's candidates and witnesses packed at once, every item's reductions and every join group's shaped texts, held until the threads finish, and the answer. The readings are the whole process's resident peak (`ReviewScan.peaks`, `peak_rss.reap_peaks_bytes`) on the 18-core M5 Pro 48 GiB MacBook Pro in Low Power Mode. Over the table diff of the accepted snapshot 15cd082c53c0 against the build of commit 6d86f180, three runs at each width: 26.3 to 26.4 MB at one worker, 31.6 to 31.8 at two, 41.9 to 42.1 at four, 53.7 to 54.2 at six, 64.0 to 65.1 at eight, 84.9 to 85.3 at twelve and 115.8 at eighteen; each worker past the first adds about 5 MB, most of it the font files' mapped pages. Over a stress diff built by hand for the reading, the snapshot 5e50de8426b4's diff against the same build with three hundred random extra texts a configuration and the after font's GSUB table removed, so that nearly every candidate is a substitution, two runs at each width: 129.3 to 133.1 MB at one worker and 139.3 to 139.4 at eighteen, the process's share there outweighing the workers'. The highest share a worker has of the peak is the one-worker reading, which carries the process's share too, so every worker is booked at the stress diff's, 133.1 MB rounded up to 134 MB, which covers the process over those two diffs at every width measured and bounds no larger diff's. The accept's sweep of the same snapshot and build, its witnesses beside the corpus build's candidates, peaked at 107.6 MB at eighteen. Under the cycle the corpus build scans at the width the plan gives it (`artifact_cycle.corpus_scan_threads`): one thread beside gate:conform's sweep or gate:engine-contracts' pool, where `CORPUS_BUILD_BYTES` books the process with the build's own, and otherwise as many workers of this constant as fit beside gate:make-test's pool. By hand, and in the accept's sweep, it runs at the width this constant derives (`scan_threads`), beside nothing a pool books: the accept holds the pass lock while it sweeps. The corpus build's summary line prints the process's peak and the width it asked for; re-measure when the diffs the scan meets grow (more changed letters, configurations or join rows, the accept sweep's texts, or its witnesses), when the alphabet grows, since a changed letter's candidates grow with its square, or when an item or the process holds more.
REVIEW_SCAN_WORKER_BYTES = 134_000_000

_THREADS_ENV = "AMS_REVIEW_SCAN_THREADS"


@dataclass(frozen=True)
class ScanLetter:
    """A letter whose rows changed under a configuration, as the scan reads it: its rune, its spelling or None, the certificate texts of its rules in either table (`diff_units.rune_certificates`), and the witnesses the accept's sweep shapes for it, none in the corpus build's request."""

    rune: str
    word: str | None
    certificates: tuple[str, ...]
    witnesses: tuple[str, ...] = ()


@dataclass(frozen=True)
class ScanJoin:
    """A changed join row, as the scan reads it: its two cells, whether the old and the new table hold it, each cell's spelling or None, and the kerning inventory's shortest text that holds the pair in the new font, or None."""

    left: str
    right: str
    old: bool
    new: bool
    left_word: str | None
    right_word: str | None
    inventory: str | None


@dataclass(frozen=True)
class ScanConfig:
    """One configuration of a request: its name, the features it turns on, its changed letters in `diff_units.changed_letters` order, the accept's sweep's texts under it, and its changed join rows in diff order."""

    config: str
    features: tuple[str, ...]
    letters: tuple[ScanLetter, ...]
    extra_texts: tuple[str, ...]
    joins: tuple[ScanJoin, ...]


@dataclass(frozen=True)
class ScanCell:
    """One cell change a configuration's candidates show: its rune and its old and new glyph, the length of its shortest candidates and those candidates, and the (before, after) left glyphs it was seen after."""

    rune: str
    old: str
    new: str
    length: int
    texts: tuple[str, ...]
    lefts: tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class ScanQuiet:
    """The quiet record of a changed letter no substitution of the configuration names, `diff_units._QuietRecord`'s fields."""

    rune: str
    unattributed: str | None
    quiet_certificate: str | None
    quiet: str | None
    certificate: str | None


@dataclass(frozen=True)
class ScanFound:
    """A changed join row's text, or None, and where it came from, one of `SOURCES`."""

    text: str | None
    source: str


@dataclass(frozen=True)
class WitnessCell:
    """One cell change a configuration's witnesses show: its rune, its old and new glyph, and its first witness."""

    rune: str
    old: str
    new: str
    text: str


@dataclass(frozen=True)
class ScanAnswer:
    """What the scan answers for one configuration: how many texts it shaped, its cell changes in the order the scan first meets them, the quiet records of its letters in request order, each join row's text in request order, the cell changes its witnesses show in the order they first show them, and each letter's first quiet witness, by rune, in request order."""

    config: str
    texts: int
    substitutions: tuple[ScanCell, ...]
    quiet: tuple[ScanQuiet, ...]
    joins: tuple[ScanFound, ...]
    witness_cells: tuple[WitnessCell, ...] = ()
    witness_quiet: tuple[tuple[str, str], ...] = ()


class ReviewScan(NamedTuple):
    """`scan`'s answers, one a configuration in request order, beside the process's peaks and the width it asked the binary for, which the binary caps at the cores and its items."""

    answers: list[ScanAnswer]
    peaks: ReapedPeaks
    threads_asked: int


def scan_threads(*, total_bytes: int | None = None) -> int:
    """How many threads the `review-scan` process runs when its caller states no width: `AMS_REVIEW_SCAN_THREADS` whenever it is set, and otherwise as many workers of `REVIEW_SCAN_WORKER_BYTES` as `memory_budget.how_many_fit` finds room for, capped at the cores this process may run on (`memory_budget.usable_cores`), and at least one. A stated width is floored at one and not capped here, since the binary caps it at the cores and its items, and a value that is not a bare count raises. `total_bytes` is a keyword so a test can compute the width for an invented machine."""
    stated = os.environ.get(_THREADS_ENV)
    if stated is not None:
        try:
            return max(1, int(stated))
        except ValueError:
            raise RuntimeError(
                f"{_THREADS_ENV}={stated!r} is not a width: it takes a bare decimal count of threads, and leaving it unset is what asks for the width this machine derives."
            ) from None
    return memory_budget.how_many_fit(
        REVIEW_SCAN_WORKER_BYTES, cap=memory_budget.usable_cores(), total_bytes=total_bytes
    )


def write_request(
    glyphs: tuple[Sequence[str], Sequence[str]],
    unlike: Collection[str],
    alphabet: Sequence[str],
    context: int,
    configs: Sequence[ScanConfig],
) -> bytes:
    """The request the scan reads, as `review_scan.rs` lays it out: each font's glyph order, the glyphs whose outlines differ (sorted), the alphabet's code points, the sweep's context, and each configuration. Raises `ValueError` for an alphabet symbol that is not one character, and for a text holding a lone surrogate, which JSON cannot carry, naming its configuration and its code points."""
    if any(len(symbol) != 1 for symbol in alphabet):
        raise ValueError("review-scan takes an alphabet of single characters")
    for config in configs:
        texts = [
            *(
                text
                for letter in config.letters
                for text in (letter.word, *letter.certificates, *letter.witnesses)
            ),
            *config.extra_texts,
            *(text for row in config.joins for text in (row.left_word, row.right_word, row.inventory)),
        ]
        for text in texts:
            if text is not None and any(0xD800 <= ord(character) <= 0xDFFF for character in text):
                spelled = " ".join(f"{ord(character):04X}" for character in text)
                raise ValueError(
                    f"{config.config}: the text {spelled} holds a lone surrogate, which no review-scan request can carry"
                )
    document = {
        "format": REQUEST_FORMAT,
        "glyphs": [list(glyphs[0]), list(glyphs[1])],
        "unlike": sorted(unlike),
        "alphabet": [ord(symbol) for symbol in alphabet],
        "context": context,
        "configs": [
            {
                "config": config.config,
                "features": list(config.features),
                "letters": [
                    {
                        "rune": letter.rune,
                        "word": letter.word,
                        "certificates": list(letter.certificates),
                        "witnesses": list(letter.witnesses),
                    }
                    for letter in config.letters
                ],
                "extra_texts": list(config.extra_texts),
                "joins": [
                    {
                        "left": row.left,
                        "right": row.right,
                        "old": row.old,
                        "new": row.new,
                        "left_word": row.left_word,
                        "right_word": row.right_word,
                        "inventory": row.inventory,
                    }
                    for row in config.joins
                ],
            }
            for config in configs
        ],
    }
    return (json.dumps(document, separators=(",", ":")) + "\n").encode()


def glyph_order(path: Path) -> list[str]:
    """The font's glyph order (`getGlyphOrder`), so the binary names a glyph id as `Shaper.glyph_name` does."""
    font = TTFont(str(path), lazy=True)
    try:
        return font.getGlyphOrder()
    finally:
        font.close()


def scan(
    before_font: Path,
    after_font: Path,
    configs: Sequence[ScanConfig],
    *,
    unlike: Collection[str],
    alphabet: Sequence[str],
    context: int,
    threads: int | None = None,
) -> ReviewScan:
    """Run the scan over `configs` in one `review-scan` process asked for `threads` threads, `scan_threads` when None, the before font's run against the after font's, and return its answers, read by `read_answer`, beside the process's peaks and the width asked. The binary is built first if this process has not built it (`sweep_binary.ensure_built`). `unlike` is every glyph name both fonts have whose outlines differ (`diff_units.Fonts.unlike`), `alphabet` the alphabet's symbols in order and `context` the input sweep's letters of context. The request reaches the binary on its standard input. Raises `ValueError`, before the binary runs, for a request `write_request` cannot write: an alphabet symbol that is not one character, or a text holding a lone surrogate. Raises `sweep_binary.SweepRunError` for a request the binary refuses, a failure it reports, and an answer `read_answer` refuses."""
    width = max(1, scan_threads() if threads is None else threads)
    request = write_request(
        (glyph_order(Path(before_font)), glyph_order(Path(after_font))), unlike, alphabet, context, configs
    )
    sweep_binary.ensure_built()
    arguments = ["review-scan", str(before_font), str(after_font), "-", f"--threads={width}"]
    stdout, peaks = sweep_binary.run_reaped(arguments, stdin=request)
    return ReviewScan(read_answer(stdout, configs), peaks, width)


def _text_order(text: str) -> tuple[int, str]:
    return (len(text), text)


def _optional_text(value: object) -> bool:
    return value is None or isinstance(value, str)


def _scan_cell(row: object) -> ScanCell | None:
    """A substitution of the answer as a `ScanCell`, or None where it is not `{"rune", "old", "new", "length", "texts", "lefts"}` with three names, a count, a nonempty list of distinct texts of that length in candidate order, and a nonempty list of distinct [before, after] name pairs in sorted order."""
    if not isinstance(row, dict) or row.keys() != {"rune", "old", "new", "length", "texts", "lefts"}:
        return None
    names = [row["rune"], row["old"], row["new"]]
    length, texts, lefts = row["length"], row["texts"], row["lefts"]
    if (
        not all(isinstance(name, str) for name in names)
        or type(length) is not int
        or not isinstance(texts, list)
        or not texts
        or not all(isinstance(text, str) and len(text) == length for text in texts)
        or texts != sorted(set(texts))
        or not isinstance(lefts, list)
        or not lefts
        or not all(
            isinstance(pair, list) and len(pair) == 2 and all(isinstance(name, str) for name in pair)
            for pair in lefts
        )
    ):
        return None
    pairs = [(pair[0], pair[1]) for pair in lefts]
    if pairs != sorted(set(pairs)):
        return None
    return ScanCell(names[0], names[1], names[2], length, tuple(texts), tuple(pairs))


def _witness_cell(row: object, witnesses: frozenset[str]) -> WitnessCell | None:
    """A witness cell of the answer, or None where it is not `{"rune", "old", "new", "text"}` with three names and one of the configuration's witnesses."""
    if not isinstance(row, dict) or row.keys() != {"rune", "old", "new", "text"}:
        return None
    if (
        not all(isinstance(row[field], str) for field in ("rune", "old", "new"))
        or row["text"] not in witnesses
    ):
        return None
    return WitnessCell(row["rune"], row["old"], row["new"], row["text"])


def _scan_answer(row: object, config: ScanConfig) -> ScanAnswer:
    """One configuration of the answer, checked against the configuration it answers."""

    def refuse(what: str) -> sweep_binary.SweepRunError:
        return sweep_binary.SweepRunError(f"review-scan answered {config.config} with {what}")

    fields = {"config", "texts", "substitutions", "quiet", "joins", "witness_cells", "witness_quiet"}
    if not isinstance(row, dict) or row.keys() != fields:
        raise refuse("other than {config, texts, substitutions, quiet, joins, witness_cells, witness_quiet}")
    if row["config"] != config.config:
        raise refuse(f"the configuration {row['config']!r}")
    if type(row["texts"]) is not int or row["texts"] < 0:
        raise refuse(f"a text count of {row['texts']!r}")
    if not isinstance(row["substitutions"], list):
        raise refuse("substitutions that are not a list")
    cells: list[ScanCell] = []
    for found in row["substitutions"]:
        cell = _scan_cell(found)
        if cell is None:
            raise refuse(f"the malformed substitution {found!r}")
        cells.append(cell)
    if len({(cell.rune, cell.old, cell.new) for cell in cells}) != len(cells):
        raise refuse("a cell change listed twice")
    letters = {letter.rune: letter for letter in config.letters}
    order = [letter.rune for letter in config.letters]
    if not isinstance(row["quiet"], list):
        raise refuse("quiet records that are not a list")
    quiet: list[ScanQuiet] = []
    for record in row["quiet"]:
        names = ("rune", "unattributed", "quiet_certificate", "quiet", "certificate")
        if (
            not isinstance(record, dict)
            or record.keys() != set(names)
            or record["rune"] not in letters
            or not all(_optional_text(record[name]) for name in names[1:])
        ):
            raise refuse(f"the malformed quiet record {record!r}")
        certificates = letters[record["rune"]].certificates
        if record["certificate"] != (min(certificates, key=_text_order) if certificates else None):
            raise refuse(f"a quiet record whose certificate is not {record['rune']}'s least")
        quiet.append(ScanQuiet(*(record[name] for name in names)))
    runes = [record.rune for record in quiet]
    if runes != sorted(set(runes), key=order.index):
        raise refuse("quiet records out of the request's letter order")
    if not isinstance(row["joins"], list) or len(row["joins"]) != len(config.joins):
        raise refuse(f"other than one text for each of its {len(config.joins)} join rows")
    joins: list[ScanFound] = []
    for found in row["joins"]:
        if (
            not isinstance(found, dict)
            or found.keys() != {"text", "source"}
            or not _optional_text(found["text"])
            or found["source"] not in SOURCES
            or (found["text"] is None and found["source"] != "candidate")
        ):
            raise refuse(f"the malformed join text {found!r}")
        joins.append(ScanFound(found["text"], found["source"]))
    witnesses = frozenset(text for letter in config.letters for text in letter.witnesses)
    if not isinstance(row["witness_cells"], list):
        raise refuse("witness cells that are not a list")
    witness_cells: list[WitnessCell] = []
    for found in row["witness_cells"]:
        cell = _witness_cell(found, witnesses)
        if cell is None:
            raise refuse(f"the malformed witness cell {found!r}")
        witness_cells.append(cell)
    if len({(cell.rune, cell.old, cell.new) for cell in witness_cells}) != len(witness_cells):
        raise refuse("a witness cell listed twice")
    if not isinstance(row["witness_quiet"], list):
        raise refuse("quiet witnesses that are not a list")
    witness_quiet: list[tuple[str, str]] = []
    for found in row["witness_quiet"]:
        if (
            not isinstance(found, dict)
            or found.keys() != {"rune", "text"}
            or found["rune"] not in letters
            or found["text"] not in letters[found["rune"]].witnesses
        ):
            raise refuse(f"the malformed quiet witness {found!r}")
        witness_quiet.append((found["rune"], found["text"]))
    quiet_runes = [rune for rune, _text in witness_quiet]
    if quiet_runes != sorted(set(quiet_runes), key=order.index):
        raise refuse("quiet witnesses out of the request's letter order")
    return ScanAnswer(
        config.config,
        row["texts"],
        tuple(cells),
        tuple(quiet),
        tuple(joins),
        tuple(witness_cells),
        tuple(witness_quiet),
    )


def read_answer(stdout: bytes, configs: Sequence[ScanConfig]) -> list[ScanAnswer]:
    """Read the scan's answer to a request over `configs`, refusing with `sweep_binary.SweepRunError` anything but one JSON line in `ANSWER_FORMAT` that answers each configuration in request order with exactly the fields `review_scan.rs` writes: a substitution's texts are its length, distinct and in candidate order, and its left pairs distinct and sorted; a quiet record names a letter of the configuration, in the request's letter order, and its certificate is that letter's least; each join row has a text or None with a source of `SOURCES`, `candidate` where it has none; a witness cell's text is one of the configuration's witnesses and no cell is listed twice; and a quiet witness names a letter of the configuration, in the request's letter order, and one of that letter's witnesses."""
    if not stdout.endswith(b"\n") or b"\n" in stdout[:-1]:
        raise sweep_binary.SweepRunError("review-scan answered other than one line")
    try:
        document = json.loads(stdout)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise sweep_binary.SweepRunError(f"review-scan's answer is not JSON: {error}") from None
    if (
        not isinstance(document, dict)
        or document.keys() != {"format", "configs"}
        or document["format"] != ANSWER_FORMAT
    ):
        raise sweep_binary.SweepRunError(f"review-scan's answer is not an {ANSWER_FORMAT} document")
    rows = document["configs"]
    if not isinstance(rows, list) or len(rows) != len(configs):
        raise sweep_binary.SweepRunError(
            f"review-scan answered other than the {len(configs)} configurations it was asked"
        )
    return [_scan_answer(row, config) for row, config in zip(rows, configs)]
