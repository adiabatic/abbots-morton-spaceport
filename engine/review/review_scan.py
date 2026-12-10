"""The Python side of the review corpus's candidate scan, which the sweep binary runs (`ams-sweep review-scan`, whose module `engine/sweep-rs/src/review_scan.rs` specifies the scan, its request and its answer), and the corpus build's caller holds the scan's width (`review_corpus.scan_threads`). `scan` writes the request (`write_request`), runs one process at that width, and reads the answer strictly (`read_answer`), each configuration's substitutions, quiet records, witness finds and count of texts shaped. The accept's sweep (`engine/review/accept_sweep.py`) scans through it, its letters' candidates and witnesses with no extra texts or join rows, which the request then lists empty; the corpus build runs the same scan inside its own process of the binary (`engine/sweep-rs/src/review_corpus.rs`), so no module of the build imports this one. `engine/tools/sweep_binary.py` builds and spawns the binary."""

from __future__ import annotations

import json
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import NamedTuple

from fontTools.ttLib import TTFont

from engine.review import review_corpus
from engine.tools import sweep_binary
from engine.tools.peak_rss import ReapedPeaks

# The `format` of a request and of its answer, which `review_scan.rs`'s `REQUEST_FORMAT` and `ANSWER_FORMAT` name.
REQUEST_FORMAT = "ams-review-scan-request/2"
ANSWER_FORMAT = "ams-review-scan-answer/2"


@dataclass(frozen=True)
class ScanLetter:
    """A letter whose rows changed under a configuration, as the scan reads it: its rune, its spelling or None, the certificate texts of its rules in either table (`accept_sweep.rune_certificates`), and the witnesses the accept's sweep shapes for it."""

    rune: str
    word: str | None
    certificates: tuple[str, ...]
    witnesses: tuple[str, ...] = ()


@dataclass(frozen=True)
class ScanConfig:
    """One configuration of a request: its name, the features it turns on, and its changed letters in `accept_sweep.changed_letters` order."""

    config: str
    features: tuple[str, ...]
    letters: tuple[ScanLetter, ...]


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
    """The quiet record of a changed letter no substitution of the configuration names: the shortest candidate whose ink differs with every glyph name alike and that holds the letter's spelling (`unattributed`), the shortest certificate whose ink differs so (`quiet_certificate`), the shortest candidate whose ink differs so (`quiet`), and the letter's least certificate (`certificate`), each None where there is none."""

    rune: str
    unattributed: str | None
    quiet_certificate: str | None
    quiet: str | None
    certificate: str | None


@dataclass(frozen=True)
class WitnessCell:
    """One cell change a configuration's witnesses show: its rune, its old and new glyph, and its first witness."""

    rune: str
    old: str
    new: str
    text: str


@dataclass(frozen=True)
class ScanAnswer:
    """What the scan answers for one configuration: how many texts it shaped, its cell changes in the order the scan first meets them, the quiet records of its letters in request order, the cell changes its witnesses show in the order they first show them, and each letter's first quiet witness, by rune, in request order."""

    config: str
    texts: int
    substitutions: tuple[ScanCell, ...]
    quiet: tuple[ScanQuiet, ...]
    witness_cells: tuple[WitnessCell, ...] = ()
    witness_quiet: tuple[tuple[str, str], ...] = ()


class ReviewScan(NamedTuple):
    """`scan`'s answers, one a configuration in request order, beside the process's peaks and the width it asked the binary for, which the binary caps at the cores and its items."""

    answers: list[ScanAnswer]
    peaks: ReapedPeaks
    threads_asked: int


def write_request(
    glyphs: tuple[Sequence[str], Sequence[str]],
    unlike: Collection[str],
    alphabet: Sequence[str],
    context: int,
    configs: Sequence[ScanConfig],
) -> bytes:
    """The request the scan reads, as `review_scan.rs` lays it out: each font's glyph order, the glyphs whose outlines differ (sorted), the alphabet's code points, the sweep's context, and each configuration, with no extra texts and no join rows. Raises `ValueError` for an alphabet symbol that is not one character, and for a text holding a lone surrogate, which JSON cannot carry, naming its configuration and its code points."""
    if any(len(symbol) != 1 for symbol in alphabet):
        raise ValueError("review-scan takes an alphabet of single characters")
    for config in configs:
        texts = [
            text
            for letter in config.letters
            for text in (letter.word, *letter.certificates, *letter.witnesses)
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
                "extra_texts": [],
                "joins": [],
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
    """Run the scan over `configs` in one `review-scan` process asked for `threads` threads, `review_corpus.scan_threads` when None, the before font's run against the after font's, and return its answers, read by `read_answer`, beside the process's peaks and the width asked. The binary is built first if this process has not built it (`sweep_binary.ensure_built`). `unlike` is every glyph name both fonts have whose outlines differ (`accept_sweep.unlike`), `alphabet` the alphabet's symbols in order and `context` the input sweep's letters of context. The request reaches the binary on its standard input. Raises `ValueError`, before the binary runs, for a request `write_request` cannot write: an alphabet symbol that is not one character, or a text holding a lone surrogate. Raises `sweep_binary.SweepRunError` for a request the binary refuses, a failure it reports, and an answer `read_answer` refuses."""
    width = max(1, review_corpus.scan_threads() if threads is None else threads)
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
    if row["joins"] != []:
        raise refuse("join texts for none of the join rows it was asked")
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
        tuple(witness_cells),
        tuple(witness_quiet),
    )


def read_answer(stdout: bytes, configs: Sequence[ScanConfig]) -> list[ScanAnswer]:
    """Read the scan's answer to a request over `configs`, refusing with `sweep_binary.SweepRunError` anything but one JSON line in `ANSWER_FORMAT` that answers each configuration in request order with exactly the fields `review_scan.rs` writes: a substitution's texts are its length, distinct and in candidate order, and its left pairs distinct and sorted; a quiet record names a letter of the configuration, in the request's letter order, and its certificate is that letter's least; no join row has a text, since the request lists none; a witness cell's text is one of the configuration's witnesses and no cell is listed twice; and a quiet witness names a letter of the configuration, in the request's letter order, and one of that letter's witnesses."""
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
