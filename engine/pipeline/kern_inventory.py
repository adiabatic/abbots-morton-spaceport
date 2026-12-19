"""The kern inventory, `kern-inventory.json`: what the review app's kerning view (`#view=kern`) draws. The view shapes nothing, since the browser's shaping cannot serve it: a span or a margin inside a run breaks the contextual substitutions, and the browser cannot say which glyphs it drew. It draws each witness as squares at the pen positions the inventory gives, and a kern value is a whole-pixel shift of everything after its junction, which the view applies itself. So the inventory holds no kern value: everything in it follows from the tables and the drawings, a `kern:` edit changes none of it, and the view takes the values from the review server's `GET /kern` (`engine/review/kern_routes.py`).

`run_build` writes it once read-back has passed, beside `kern-classes.json` (`write_inventory`), and only on a build: a `--kern-only` pass runs the glyph chain without it, and its staged publish leaves the inventory under `engine/out/build` in place. The file is stamped with the tables' stamp (`run_build.tables_inputs`, which hashes the rune files without their `kern` blocks and the pipeline's code, this module included) and the digest of the Manual pages its words come from (`MANUAL_PAGES`). A build whose stamp matches the file's leaves the file as it is and settles nothing; any other writes the file through a staging file renamed over it (`output_sink.replace_output`), so the review server, which reads it from this directory, never reads a torn file. `artifact_cycle.BUILD_ARTIFACT_NAMES` lists it, so a build directory without it is no build a cycle skips. The Manual pages are in no build key, so a page edit reaches the inventory with the next build that runs.

**The crate builds it.** One `kern-inventory` process (`build_inventory`, through `kernel_exec.kern_inventory`) resolves the runes' `kern:` records as the kern stage does, gives every facing pair and every joined group a witness, a real text whose settlement puts one of its member cell pairs side by side, settling each candidate text through the kernel, so no text is in the inventory that the kernel has not settled to the cells it shows, and answers the document's bytes, which this module writes as they are. `engine/kernel-rs/src/kern_ladder.rs` specifies the witness search (**Witnesses.** gives its steps, **Kern glyphs.** how a text holds a punctuation mark), and `engine/kernel-rs/src/kern_document.rs` the document (**Positions.** and **The document.**); `check_document` is the authority on the document's shape. This module hands the crate what it reads beside the kern stage's inputs: the Manual's words (`manual_words`, which decodes the pages' character references with HTML's entity table), the code point each kern glyph is typed with (`glyph_codepoints`) and the stamp (`inventory_stamp`).

**Checks.** `write_inventory` first sweeps every late-formation guard verdict of the spec (`kernel_exec.guard_sweep`, which a build's feature emission has already run in the same process), so a formation question the guard cannot answer fails the inventory before any text is settled, whether or not a candidate text reaches it; the crate asks the guard only what a batch's texts reach. It then checks the crate's document against its shape (`check_document`) and, when the build hands it the compiled font, shapes every text with HarfBuzz with `kern` off and checks each glyph's name and pen position against the inventory (`check_positions`). Either failing raises `KernInventoryError` before anything is written. HarfBuzz draws a ZWNJ as the `space` glyph, so either name passes there. A test hands `write_inventory` a stand-in settler's answers in place of the kernel (`answers`, which the crate reads through `kernel_io.settle_answers_json`), and then no guard sweep runs.

Run `uv run python -m engine.pipeline.kern_inventory --out PATH` to build it over the tables and the font under `engine/out/build` without a build, for development. It stamps the inventory with the tables' own stamp, since an edit to this module moves the stamp the sources on disk give.
"""

from __future__ import annotations

import argparse
import hashlib
import html
import json
import re
import time
import warnings
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from engine.pipeline import geometry, kern, kernel_exec, output_sink
from engine.pipeline.kernel_io import SettleAnswer
from engine.pipeline.labels import features_for_config
from engine.pipeline.model import CellId, GlyphRecord, ResolvedSpec
from engine.pipeline.settle import cell_label
from engine.pipeline.table import DecisionTable
from engine.tools.peak_rss import rss_token

REPO_ROOT = Path(__file__).resolve().parents[2]
KERN_INVENTORY_JSON = "kern-inventory.json"
INVENTORY_FORMAT = "ams-kern-inventory/1"
# The pages whose Quikscript words the inventory settles: The Manual, and the site's front page, which quotes it.
MANUAL_PAGES = ("site/the-manual.html", "site/index.html")
ZWNJ = 0x200C
ZWNJ_LABEL = "uni200C"
# HarfBuzz hides a ZWNJ as the font's space glyph, so a shaped ZWNJ carries either name.
ZWNJ_SHAPED_NAMES = frozenset({ZWNJ_LABEL, "space"})
# The reaches a facing pair's `reach` names: a break mid-word, a break across a ZWNJ, and a break under the overlay (the crate's `kern_ladder::reach_name`).
REACHES = ("word", "zwnj", "ss10")
_ENTITY = re.compile(r"&#[xX]([0-9a-fA-F]+);|&#([0-9]+);")
_TAG = re.compile(r"<[^<>]*>")
_QUIKSCRIPT_RUN = re.compile("[-‌]+")


class KernInventoryError(Exception):
    """The inventory cannot be built: a kern glyph has no code point to type it with (`glyph_codepoints`), the crate refuses a witness it settled (a text that breaks between two cells no facing pair holds, or joins two no joined group holds, or holds a boundary other than a ZWNJ) or a rune no code point types, the document fails `check_document`, or HarfBuzz shapes a text to other glyphs or other pen positions than the inventory gives (`check_positions`)."""


def glyph_codepoints(spec: ResolvedSpec) -> dict[str, int]:
    """Return the code point each kern glyph of the spec is typed with, as the font's cmap maps its name (`font_intent.code_point`, over the glyph-name map the font compile reads); a form of a character with no code point of its own (`periodcentered.lowered`) is typed with its base's. Raises `KernInventoryError` for a kern glyph no code point reaches, since no text could show it."""
    if not spec.kern_glyphs:
        return {}
    from engine.pipeline import font_intent

    names = font_intent.read_glyph_names(REPO_ROOT / "postscript_glyph_names.yaml")
    found: dict[str, int] = {}
    for name in spec.kern_glyphs:
        codepoint = font_intent.code_point(name, names)
        if codepoint is None:
            codepoint = font_intent.code_point(name.split(".")[0], names)
        if codepoint is None:
            raise KernInventoryError(
                f"the kern glyph {name} has no code point, so no text can be typed with it"
            )
        found[name] = codepoint
    return found


def read_manual_pages(repo_root: Path = REPO_ROOT) -> dict[str, bytes | None]:
    """Return each of `MANUAL_PAGES`' bytes by its repo-relative name, or None for a page that does not exist."""
    pages: dict[str, bytes | None] = {}
    for name in MANUAL_PAGES:
        try:
            pages[name] = (Path(repo_root) / name).read_bytes()
        except FileNotFoundError:
            pages[name] = None
    return pages


def manual_digest(pages: Mapping[str, bytes | None]) -> str:
    """Return the digest the inventory's stamp carries for the Manual pages: each page's name with its sha256, or `missing`."""
    lines = [
        f"{name}\t{'missing' if pages.get(name) is None else hashlib.sha256(pages[name] or b'').hexdigest()}"
        for name in MANUAL_PAGES
    ]
    return hashlib.sha256("\n".join(lines).encode()).hexdigest()


def manual_words(
    pages: Mapping[str, bytes | None], letters: Iterable[int], marks: Iterable[int] = ()
) -> list[tuple[int, ...]]:
    """Return the Manual's words: every run of Quikscript letters and ZWNJs in the pages, numeric character references decoded, with any ZWNJ at either end dropped, whose letters `letters` (the alphabet's code points) all holds, without repeats and sorted. A run with a letter the alphabet lacks is left out whole rather than cut around it.

    With `marks`, the code points of the kern glyphs (`glyph_codepoints`), a word keeps the marks written against it, so the inventory holds the Manual's own meetings of a letter and a mark, and of two marks: a run is then letters, ZWNJs and marks with at least one letter, read from the page's text with its tags taken out, so an attribute's quotation marks are no word's.
    """
    alphabet = frozenset(letters)
    marked = frozenset(marks) - alphabet - {ZWNJ}
    words: set[tuple[int, ...]] = set()
    pattern = _QUIKSCRIPT_RUN
    if marked:
        pattern = re.compile(
            _QUIKSCRIPT_RUN.pattern[:-2] + "".join(re.escape(chr(mark)) for mark in sorted(marked)) + "]+"
        )
    for name in MANUAL_PAGES:
        page = pages.get(name)
        if page is None:
            continue
        source = page.decode("utf-8")
        if marked:
            # A named reference ends in a semicolon, which is a mark, so every reference is decoded here, where the letters-only reading decodes the numeric ones alone.
            text = html.unescape(_TAG.sub("\x00", source))
        else:
            text = _ENTITY.sub(
                lambda match: chr(int(match[1], 16)) if match[1] else chr(int(match[2])),
                source,
            )
        for run in pattern.findall(text):
            word = tuple(ord(char) for char in run.strip(chr(ZWNJ)))
            if (
                word
                and any(codepoint in alphabet for codepoint in word)
                and all(
                    codepoint == ZWNJ or codepoint in alphabet or codepoint in marked for codepoint in word
                )
            ):
                words.add(word)
    return sorted(words)


def inventory_stamp(tables_inputs: str, pages: Mapping[str, bytes | None]) -> dict:
    """Return the stamp an inventory built over tables stamped `tables_inputs` and the Manual pages `pages` carries."""
    return {"tables": tables_inputs, "manual": manual_digest(pages)}


def check_document(document: object) -> list[str]:
    """Return every way `document` breaks the inventory's shape, as `engine/kernel-rs/src/kern_document.rs`'s **The document.** lays it out: its keys, the indexes each entry names, the lengths that must agree, and that each witness's gap holds its own pair (a facing pair at a break, -1 at a joined group's join). An empty list means the document holds."""
    errors: list[str] = []
    if not isinstance(document, dict):
        return ["the inventory is not a JSON object"]
    if document.get("format") != INVENTORY_FORMAT:
        errors.append(f"format is {document.get('format')!r}, not {INVENTORY_FORMAT!r}")
    stamp = document.get("stamp")
    if not isinstance(stamp, dict) or not all(
        isinstance(stamp.get(key), str) for key in ("tables", "manual")
    ):
        errors.append("stamp must name the tables and the Manual pages")
    if not isinstance(document.get("ink_x"), int):
        errors.append("ink_x must be an integer")
    lists = {}
    for key in ("configs", "runes", "glyphs", "sides", "pairs", "joined", "texts", "rune_pairs"):
        value = document.get(key)
        if not isinstance(value, list):
            errors.append(f"{key} must be a list")
            value = []
        lists[key] = value
    if errors:
        return errors
    counts = {key: len(value) for key, value in lists.items()}

    def index_ok(value: object, key: str) -> bool:
        return isinstance(value, int) and not isinstance(value, bool) and 0 <= value < counts[key]

    for number, rune in enumerate(lists["runes"]):
        if (
            not isinstance(rune, dict)
            or not isinstance(rune.get("name"), str)
            or not isinstance(rune.get("label"), str)
            or not isinstance(rune.get("glyph", False), bool)
        ):
            errors.append(f"runes[{number}] must have a name and a label, and `glyph` true or absent")
    for number, glyph in enumerate(lists["glyphs"]):
        if not isinstance(glyph, dict):
            errors.append(f"glyphs[{number}] is not an object")
            continue
        rows = glyph.get("rows")
        if not index_ok(glyph.get("rune"), "runes"):
            errors.append(f"glyphs[{number}] names no rune")
        if not isinstance(rows, list) or not all(
            isinstance(row, str) and set(row) <= {"#", " "} for row in rows
        ):
            errors.append(f"glyphs[{number}].rows must be strings of `#` and blanks")
        if not isinstance(glyph.get("y"), int) or not isinstance(glyph.get("adv"), int):
            errors.append(f"glyphs[{number}] must have an integer y and adv")
    for number, side in enumerate(lists["sides"]):
        if not isinstance(side, dict) or side.get("facing") not in (kern.LEADING, kern.FOLLOWING):
            errors.append(f"sides[{number}] must face leading or following")
            continue
        if not index_ok(side.get("rune"), "runes"):
            errors.append(f"sides[{number}] names no rune")
        if not all(index_ok(cell, "glyphs") for cell in side.get("cells") or [None]):
            errors.append(f"sides[{number}].cells must name glyphs")

    def check_witness(where: str, item: dict, join: bool, owner: int) -> None:
        member = item.get("member")
        if (
            not isinstance(member, list)
            or len(member) != 2
            or not all(index_ok(cell, "glyphs") for cell in member)
        ):
            errors.append(f"{where}.member must name two glyphs")
        witness, at = item.get("witness"), item.get("at")
        if witness is None:
            if at is not None:
                errors.append(f"{where} has a gap but no witness text")
            return
        if not index_ok(witness, "texts"):
            errors.append(f"{where}.witness names no text")
            return
        text = lists["texts"][witness]
        gaps = text.get("gaps") if isinstance(text, dict) else None
        if not isinstance(gaps, list) or not isinstance(at, int) or not 0 <= at < len(gaps):
            errors.append(f"{where}.at is no gap of its witness")
            return
        if gaps[at] != (-1 if join else owner):
            errors.append(f"{where}'s witness does not hold it at gap {at}")
        glyphs = text.get("glyphs")
        if isinstance(member, list) and isinstance(glyphs, list) and glyphs[at : at + 2] != member:
            errors.append(f"{where}.member is not the two glyphs at its witness's gap")

    for number, pair in enumerate(lists["pairs"]):
        where = f"pairs[{number}]"
        if not isinstance(pair, dict):
            errors.append(f"{where} is not an object")
            continue
        lead, follow = pair.get("lead"), pair.get("follow")
        if not index_ok(lead, "sides") or lists["sides"][lead].get("facing") != kern.LEADING:
            errors.append(f"{where}.lead names no leading side")
        if not index_ok(follow, "sides") or lists["sides"][follow].get("facing") != kern.FOLLOWING:
            errors.append(f"{where}.follow names no following side")
        if not pair.get("configs") or not all(
            index_ok(config, "configs") for config in pair.get("configs", [])
        ):
            errors.append(f"{where}.configs must name configurations")
        reach = pair.get("reach")
        if not reach or not isinstance(reach, list) or not set(reach) <= set(REACHES):
            errors.append(f"{where}.reach must be some of {', '.join(REACHES)}")
        if not isinstance(pair.get("members"), int) or pair["members"] < 1:
            errors.append(f"{where}.members must count at least one member")
        check_witness(where, pair, False, number)
        if "drawings" in pair:
            drawings = pair["drawings"]
            mixed = any(
                index_ok(pair.get(key), "sides") and lists["sides"][pair[key]].get("mixed")
                for key in ("lead", "follow")
            )
            if not mixed:
                errors.append(f"{where} carries drawings but no mixed side")
            if not (
                isinstance(drawings, list)
                and drawings
                and all(
                    isinstance(drawing, list)
                    and len(drawing) == 2
                    and all(index_ok(glyph, "glyphs") for glyph in drawing)
                    for drawing in drawings
                )
            ):
                errors.append(f"{where}.drawings must list members, two glyphs each")
    for number, group in enumerate(lists["joined"]):
        where = f"joined[{number}]"
        if not isinstance(group, dict):
            errors.append(f"{where} is not an object")
            continue
        if not index_ok(group.get("lead"), "runes") or not index_ok(group.get("follow"), "runes"):
            errors.append(f"{where} must name two runes")
        if not isinstance(group.get("height"), str):
            errors.append(f"{where}.height must name a height")
        check_witness(where, group, True, number)
    for number, text in enumerate(lists["texts"]):
        where = f"texts[{number}]"
        if not isinstance(text, dict):
            errors.append(f"{where} is not an object")
            continue
        glyphs, xs, gaps = text.get("glyphs"), text.get("x"), text.get("gaps")
        if (
            not isinstance(glyphs, list)
            or not glyphs
            or not all(index_ok(glyph, "glyphs") for glyph in glyphs)
        ):
            errors.append(f"{where}.glyphs must name glyphs")
            continue
        if not isinstance(xs, list) or len(xs) != len(glyphs) or not all(isinstance(x, int) for x in xs):
            errors.append(f"{where}.x must give one integer position per glyph")
        if not isinstance(gaps, list) or len(gaps) != len(glyphs) - 1:
            errors.append(f"{where}.gaps must give one entry per gap")
        elif not all(gap == -1 or index_ok(gap, "pairs") for gap in gaps):
            errors.append(f"{where}.gaps must name facing pairs or -1")
        else:
            joins = text.get("joins")
            if (
                not isinstance(joins, list)
                or len(joins) != len(gaps)
                or not all(
                    (gap == -1 and index_ok(group, "joined")) or (gap != -1 and group is None)
                    for gap, group in zip(gaps, joins)
                )
            ):
                errors.append(f"{where}.joins must name a joined group at each join and null at each break")
        if not all(isinstance(gap, int) and 0 <= gap < len(glyphs) - 1 for gap in text.get("zwnj", [])):
            errors.append(f"{where}.zwnj must name gaps")
        if not index_ok(text.get("config"), "configs"):
            errors.append(f"{where}.config names no configuration")
        if not isinstance(text.get("cp"), list) or not isinstance(text.get("notation"), str):
            errors.append(f"{where} must have its code points and its notation")
    for number, found in enumerate(lists["rune_pairs"]):
        where = f"rune_pairs[{number}]"
        if (
            not isinstance(found, dict)
            or not index_ok(found.get("lead"), "runes")
            or not index_ok(found.get("follow"), "runes")
        ):
            errors.append(f"{where} must name two runes")
            continue
        pair_ids = found.get("pairs", [])
        if not all(index_ok(index, "pairs") for index in pair_ids):
            errors.append(f"{where}.pairs must name facing pairs")
            continue
        for index in pair_ids:
            pair = lists["pairs"][index]
            if (
                not isinstance(pair, dict)
                or not index_ok(pair.get("lead"), "sides")
                or not index_ok(pair.get("follow"), "sides")
            ):
                continue
            runes = (lists["sides"][pair["lead"]].get("rune"), lists["sides"][pair["follow"]].get("rune"))
            if runes != (found["lead"], found["follow"]):
                errors.append(f"{where} lists pairs[{index}], which faces other runes")
        rep = found.get("rep")
        if (rep is None) != (not pair_ids) or (rep is not None and rep not in pair_ids):
            errors.append(f"{where}.rep must be one of its pairs, and null only when it has none")
        member = found.get("rep_member")
        if rep is None:
            if member is not None:
                errors.append(f"{where}.rep_member must be null with no representative")
        elif not (
            isinstance(member, list)
            and len(member) == 2
            and all(index_ok(glyph, "glyphs") for glyph in member)
        ):
            errors.append(f"{where}.rep_member must name two glyphs")
        elif (lists["glyphs"][member[0]].get("rune"), lists["glyphs"][member[1]].get("rune")) != (
            found["lead"],
            found["follow"],
        ):
            errors.append(f"{where}.rep_member must be two glyphs of its runes")
        if not all(index_ok(index, "joined") for index in found.get("joined", [])):
            errors.append(f"{where}.joined must name joined groups")
        if not all(
            index_ok(index, "texts") and lists["texts"][index].get("manual")
            for index in found.get("manual", [])
        ):
            errors.append(f"{where}.manual must name the Manual's texts")
    return errors


def check_positions(
    document: Mapping,
    shape: Callable[[str, frozenset[str]], list[dict]],
    copies: Mapping[str, str],
    overlay: Iterable[str],
    pixel: int = geometry.PIXEL,
) -> list[str]:
    """Shape every text of `document` through `shape` (HarfBuzz over the compiled font with `kern` off) and return each text whose glyphs or pen positions differ from the inventory's: a letter's glyph is its cell's, or under an overlay configuration (`overlay`, `kern.overlay_configs`) its letter's copy (`copies`), and a ZWNJ's is `uni200C` or `space`. Positions are in font units, `pixel` to a pixel."""
    problems: list[str] = []
    glyphs = document["glyphs"]
    runes = document["runes"]
    configs = document["configs"]
    overlays = frozenset(overlay)
    for number, text in enumerate(document["texts"]):
        config = configs[text["config"]]
        features = features_for_config(config)
        expected: list[tuple[frozenset[str], int]] = []
        across = set(text["zwnj"])
        for position, (glyph, x) in enumerate(zip(text["glyphs"], text["x"])):
            name = glyphs[glyph]["name"]
            if config in overlays:
                name = copies.get(runes[glyphs[glyph]["rune"]]["name"], name)
            expected.append((frozenset({name}), x))
            if position in across:
                expected.append((ZWNJ_SHAPED_NAMES, text["x"][position + 1]))
        shaped = shape("".join(chr(codepoint) for codepoint in text["cp"]), features)
        pen = 0
        found: list[tuple[str, int, int]] = []
        for slot in shaped:
            found.append((slot["name"], pen + slot["x_offset"], slot["y_offset"]))
            pen += slot["x_advance"]
        mismatch = len(found) != len(expected) or any(
            name not in names or x != want * pixel or y != 0
            for (name, x, y), (names, want) in zip(found, expected)
        )
        if mismatch:
            problems.append(
                f"texts[{number}] {text['notation']} under {config}: HarfBuzz gives {[(name, x // pixel) for name, x, _y in found]}, the inventory {[(sorted(names), want) for names, want in expected]}"
            )
    return problems


@dataclass(frozen=True)
class InventoryOutcome:
    """What `write_inventory` did: kept the file whose stamp matched, or built it, with the counts its timing line reports and the `kern-inventory` process's resident peak in bytes (`resident`, None where it cannot be read)."""

    kept: bool
    texts: int = 0
    pairs: int = 0
    sources: Mapping[str, int] = field(default_factory=dict)
    settled: int = 0
    resident: int | None = None

    def tokens(self) -> str:
        if self.kept:
            return "kept=true"
        sources = " ".join(f"{name}={count}" for name, count in sorted(self.sources.items()))
        peak = "" if self.resident is None else f" {rss_token(self.resident)}"
        return f"facing_pairs={self.pairs} texts={self.texts} settled={self.settled} {sources}{peak}"


def stamp_of(path: Path) -> dict | None:
    """Return the stamp of the inventory at `path`, or None when it is missing, does not parse, or is another format's."""
    try:
        document = json.loads(Path(path).read_text(encoding="utf-8"))
    except OSError, ValueError:
        return None
    if not isinstance(document, dict) or document.get("format") != INVENTORY_FORMAT:
        return None
    stamp = document.get("stamp")
    return stamp if isinstance(stamp, dict) else None


def write_inventory(
    spec: ResolvedSpec,
    tables: Mapping[str, object],
    cell_glyphs: Mapping[CellId, GlyphRecord],
    ss10_copies: Mapping[str, str] | None,
    out_dir: Path,
    tables_inputs: str,
    font_path: Path | None = None,
    *,
    repo_root: Path = REPO_ROOT,
    answers: Iterable[SettleAnswer] | None = None,
    unlisted: str = "refused",
) -> InventoryOutcome:
    """Write `kern-inventory.json` under `out_dir` for the tables stamped `tables_inputs`, unless the file there already carries this stamp, and return what it did, as the module docstring says. A kept file settles nothing and spawns no process. Otherwise it types the kern glyphs (`glyph_codepoints`), sweeps the late-formation guard (`kernel_exec.guard_sweep`) when the kernel settles, builds the document in the crate (`build_inventory`), checks it (`check_document`) and, given the compiled font, checks every text against HarfBuzz with `kern` off (`check_positions`), raising `KernInventoryError` on either before it writes the crate's bytes. With `answers`, the crate settles from a stand-in's canned answers in place of the kernel, a text they do not list answered as `unlisted` says (`kernel_io.settle_answers_json`)."""
    pages = read_manual_pages(repo_root)
    stamp = inventory_stamp(tables_inputs, pages)
    path = Path(out_dir) / KERN_INVENTORY_JSON
    if stamp_of(path) == stamp:
        return InventoryOutcome(kept=True)
    marks = glyph_codepoints(spec)
    if answers is None:
        kernel_exec.guard_sweep(spec)
    letters = [rune.codepoint for rune in spec.runes.values() if rune.codepoint is not None]
    data, outcome = build_inventory(
        spec,
        tables,
        cell_glyphs,
        ss10_copies,
        stamp,
        manual_words(pages, letters, marks.values()),
        marks,
        answers=answers,
        unlisted=unlisted,
    )
    document = json.loads(data)
    errors = check_document(document)
    if errors:
        raise KernInventoryError("the kern inventory breaks its own shape: " + "; ".join(errors[:5]))
    if font_path is not None:
        from engine.pipeline.shapers import Shaper

        shaper = Shaper(Path(font_path))
        problems = check_positions(
            document,
            lambda text, features: shaper.shape(text, features, kern=False),
            ss10_copies or {},
            kern.overlay_configs(spec),
        )
        if problems:
            raise KernInventoryError(
                f"{len(problems)} kern inventory text(s) disagree with HarfBuzz on {font_path} with kern off: "
                + "; ".join(problems[:3])
            )
    output_sink.replace_output(path, data, keep_if_equal=True)
    return outcome


def build_inventory(
    spec: ResolvedSpec,
    tables: Mapping[str, object],
    cell_glyphs: Mapping[CellId, GlyphRecord],
    ss10_copies: Mapping[str, str] | None,
    stamp: Mapping[str, str],
    words: Sequence[tuple[int, ...]],
    marks: Mapping[str, int],
    *,
    answers: Iterable[SettleAnswer] | None = None,
    unlisted: str = "refused",
    cargo: bool = True,
) -> tuple[bytes, InventoryOutcome]:
    """Return `kern-inventory.json`'s bytes, its trailing newline included, and the counts and the process's peak `write_inventory`'s outcome reports, built by the crate's `kern-inventory` (`kernel_exec.kern_inventory`) over the inputs `kern.resolve` takes, the Manual's words (`manual_words`), each kern glyph's code point (`glyph_codepoints`) and the stamp (`inventory_stamp`). The crate resolves the kern records itself, finds the witnesses, settling through the kernel or, with `answers`, from a stand-in's canned answers (`kernel_io.settle_answers_json`), and lays out the document (`engine/kernel-rs/src/kern_document.rs`). Raises as `kern.resolve` does for the resolution (`kern.KernInternalError`, then a configuration mismatch, then `kern.KernError`), and `KernInventoryError` with the message of a witness the crate refuses."""
    _sources, _realized, inputs = kern._crate_inputs(spec, tables, cell_glyphs, ss10_copies)
    answer = kernel_exec.kern_inventory(
        spec,
        *inputs,
        words=words,
        marks=marks,
        stamp=stamp,
        answers=answers,
        unlisted=unlisted,
        cargo=cargo,
    )
    if answer.internal is not None:
        raise kern.KernInternalError(answer.internal)
    if answer.issues is not None:
        kern._check_configs(spec, tables, answer.configs)
        raise kern.KernError(answer.issues)
    if answer.refused is not None:
        raise KernInventoryError(answer.refused)
    return answer.document, InventoryOutcome(
        kept=False,
        texts=answer.texts,
        pairs=answer.pairs,
        sources=dict(answer.sources),
        settled=answer.settled,
        resident=answer.resident,
    )


def mint_cells(
    spec: ResolvedSpec, tables: Mapping[str, DecisionTable | tuple[DecisionTable, ...]]
) -> dict[CellId, GlyphRecord]:
    """Return the glyph record of every cell the tables reach that the spec has, named by its label, as `run_build.mint_cell_glyphs` mints them, which engine/test_glyph_chain_exec.py holds to the build crate's minting; the command line needs them without the build's driver, which this module may not import (engine/test_build_code_closure.py), and engine/test_kern_inventory.py checks that the two agree."""
    from engine.pipeline import surface

    cells: set[CellId] = set()
    for entry in tables.values():
        decision = entry[0] if isinstance(entry, (tuple, list)) else entry
        cells.update(cell for cell in decision.reachable_cells() if cell.rune in spec.runes)
    return {
        cell: geometry.realize(spec, surface.resolve_cell(spec, cell), name=cell_label(spec, cell))
        for cell in sorted(cells, key=lambda one: cell_label(spec, one))
    }


def letter_copies(spec: ResolvedSpec) -> dict[str, str]:
    """Return each letter's ss10 copy name, for the letters `run_build.mint_raw_glyphs` gives a copy: the runes with a code point, which leaves out the ligatures."""
    from engine.pipeline.model import ss10_copy_name

    return {
        name: ss10_copy_name(name)
        for name, rune in spec.runes.items()
        if not rune.sequence and rune.codepoint is not None
    }


def main(argv: list[str] | None = None) -> None:
    """Build the inventory over the tables and the font under a build directory into `--out`, for development, as the module docstring says. The inventory is stamped with the tables' own stamp, so the review server reports it as built over those tables whether or not the sources on disk still give them."""
    from engine.pipeline import conform, spec_load
    from engine.pipeline import table as table_module

    parser = argparse.ArgumentParser(
        prog="python -m engine.pipeline.kern_inventory", description=main.__doc__
    )
    parser.add_argument(
        "--out", type=Path, required=True, help="the directory to write kern-inventory.json into"
    )
    parser.add_argument(
        "--tables",
        type=Path,
        default=REPO_ROOT / "engine" / "out" / "build",
        help="the build directory to read the tables and the font from",
    )
    args = parser.parse_args(argv)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", spec_load.SpecWarning)
        spec = spec_load.load_default_spec()
    tables: dict[str, tuple] = {}
    inputs: str | None = None
    for config in conform.SETTLEMENT_CONFIGS:
        stamp, decision = table_module.read_windows_head(args.tables, config, cells_only=True)
        if inputs is None:
            inputs = stamp
        if stamp != inputs:
            raise SystemExit(f"the tables under {args.tables} carry more than one stamp; run the build")
        tables[config] = (decision, table_module.read_join_tsv(args.tables / f"joins-{config}.tsv"))
    assert inputs is not None
    start = time.perf_counter()
    cell_glyphs = mint_cells(spec, tables)
    copies = letter_copies(spec)
    args.out.mkdir(parents=True, exist_ok=True)
    outcome = write_inventory(
        spec, tables, cell_glyphs, copies, args.out, inputs, args.tables / "Senior-Regular.otf"
    )
    print(f"kern_inventory {time.perf_counter() - start:.1f}s {outcome.tokens()}")


if __name__ == "__main__":
    main()
