"""What the build makes Senior Regular hold, computed apart from the font and its compile: every glyph's advance, the cmap's mapping of code points to glyphs, and the GDEF glyph class of each glyph it classes. Read-back holds the compiled font to it (the request's `intent`, `readback_exec.request_document`; `engine/build-rs/src/readback_intent.rs` checks it), and through Regular holds Bold, whose advances, cmap and GDEF read-back holds to Regular's.

`senior` restates the rules the font compile follows (`engine/build-rs/src/assembly.rs`), so a compile that departs from them, or a font whose tables were edited after it, diverges in read-back. A rule changed on purpose in the compile changes here too: read-back's red line names this module when an intent line diverges, and `engine/test_font_intent.py` compiles small glyph stores that reach each branch below and holds the intent to the fonts. The build crate states the same rules for a read-back request that carries the intent's sources in its place (`engine/build-rs/src/readback_intent/senior.rs`), and `engine/tools/intent_parity.py` holds its intent to this module's, so a rule changed here changes there too. The crate follows the compile where this module does not, on the cases `engine/test_intent_parity.py` names (`DEPARTURES`): a later glyph file's null or empty `metadata`, which the compile passes over and `load_sources` takes for the font's; a glyph whose own name is still proportional (the glyph of a `x.prop.prop` key), which the compile maps at no code point and `senior` maps where its name stands; and a rune record whose name is proportional and starts with no `qs` (`a.prop`), whose glyph the compile names by the proportional name (`a`), as it names a glyph-file record's, where `senior` keeps the name the record gives.

What it shares with the compile is what both read, not how they read it: the glyph chain's minted records; the glyph files and the glyph-name map, which `load_sources` reads through PyYAML for the whole Senior, where the compile reads them through the spec crate's YAML reader (`engine/build-rs/src/font_data.rs`); the runes' code points from the spec; and, for a font of runes alone, the pixel size the compile writes one with (`RUNES_ALONE_PIXEL_SIZE`) and the glyph-name map, which it reads itself through the spec loader's YAML reader (`spec_load.yaml_value`). Every rule below is restated here, and no function of the compile is called.

- **The glyphs.** The rune records, a later record of one name replacing an earlier one, with `space` (7 pixels wide) and `uni200C` (0 wide) when no rune record names them, as the compile adds them. In the whole Senior, before them, the glyph-file records under their proportional names: a key that ends in `.prop`, or holds `.prop.`, names the glyph its key less that `.prop`, in place of the record its plain key names, and every other key names itself; a name a rune record takes is left to the rune record, and a record that is null, which the compile refuses, is left out, though a null proportional record still takes its name from the plain one. Two proportional keys of one name are refused, since the compile keeps only the later. `.notdef` is always there.
- **Advances.** `.notdef` is 7 pixels wide and `space` is its record's `advance_width`. Every other glyph draws its bitmap, or, for a composite (a record with `base` and no bitmap row), the canvas its base's own bitmap and its `top` and then its `bottom` accent compose to (`engine/build-rs/src/assembly.rs`): a part being the glyph its name with `.prop` after it names when there is one (a `x.prop.prop` key names `x.prop`), each accent sits on the base's `top_mark_y` or `bottom_mark_y`, moved by the `base_y_adjust` of the combining mark whose bitmap is the accent's (one YAML node), and the canvas runs from the lower of the two drawings' bottoms to the higher of their tops, as wide as the wider; a base that is itself a composite gives its own bitmap, which it lacks. A glyph whose drawing has no row is its `advance_width` in pixels, or 7 pixels when it gives none. A drawn glyph is its `advance_width` in pixels, or its drawing's width plus a blank pixel each side, less one pixel, the Senior tightening, for a Quikscript glyph (one whose name before its first `.` starts with `qs` or `uniE6`). An advance is a whole number of pixels: any other `advance_width` is refused.
- **The cmap.** `space` at U+0020, and each glyph at the code point its name stands for, a later glyph replacing an earlier one at one code point: a rune's bare glyph, which is named as the rune, at the code point its rune file gives it, or at none for a rune of no code point; any other name of one character at that character, `uniXXXX` at U+XXXX, `uXXXXX` past U+FFFF at U+XXXXX, and a name the glyph-name map holds at its code point.
- **GDEF glyph classes.** Those of the `mark` feature the glyph data gives (`engine/build-rs/src/latin_fea.rs`): each combining mark (`is_mark`) is class 3 (mark), and each glyph that is no mark, draws or gives an advance, and carries a mark anchor (`top_mark_y`, `bottom_mark_y`) of a side some mark sits on (a mark whose `y_offset` is 0 or more sits on top) is class 1 (base). No glyph is classed when there is no mark or no anchored glyph of either side, since no `mark` feature is written then. The feature text holds no `table GDEF` block, so the feature compilers infer the classes from mark classes and mark attachment lookups, and the rune features hold neither; neither infers one from a ligature substitution, so no glyph is of class 2.

A glyph file that does not read as YAML, a document that is no mapping of a glyph file's keys, a glyph record that is no mapping and an advance that is no whole number are refused with `FontSourceError`, the message naming the file or the glyph and its file; the compile refuses each of them first in a build, which reads the glyph files before it reads anything else. Data the compile itself refuses, a composite whose base or accent no record names among them, gets no value here, so the compile's own message stands.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from engine.pipeline import fingerprint
from engine.pipeline.model import GlyphRecord

REPO_ROOT = Path(__file__).resolve().parents[2]
# The pixel size a compile of runes alone writes its font with (`Metadata::senior_default` in engine/build-rs/src/font_data.rs).
RUNES_ALONE_PIXEL_SIZE = 50
# The top-level keys a glyph file's document may carry.
GLYPH_FILE_KEYS = frozenset({"metadata", "glyphs", "kerning", "kern_groups"})
# The width in pixels of `.notdef`, and of a glyph whose drawing has no row and that gives no advance.
DEFAULT_PIXELS = 7
# The widths in pixels of `space` and `uni200C` when no rune record names them.
BOUNDARY_PIXELS = {"space": 7, "uni200C": 0}
GDEF_BASE = 1
GDEF_MARK = 3
PROPORTIONAL = ".prop"


class FontSourceError(Exception):
    pass


@dataclass(frozen=True)
class FontSources:
    """The glyph files as the whole Senior merges them (`load_sources`): the glyph records keyed as the YAML keys them (`<name>.prop` for a proportional record), the glyph-name map's code points, and the metadata."""

    glyphs: Mapping[str, Any]
    postscript_names: Mapping[str, int]
    metadata: Mapping[str, Any]


def _yaml_documents(path: Path) -> list[Any]:
    import yaml

    loader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
    return list(yaml.load_all(path.read_text(), Loader=loader))


def load_sources(root: Path = REPO_ROOT) -> FontSources:
    """Read the glyph files and the glyph-name map under `root` (`fingerprint.font_data_paths`) through PyYAML: each file's `---`-separated documents in order, the last `metadata` kept and the `glyphs` merged by key, a later record replacing an earlier one in its place. Raises `FontSourceError` for a file that does not read as YAML and for a document that is no mapping of a glyph file's keys (`GLYPH_FILE_KEYS`)."""
    import yaml

    *glyph_files, names_path = fingerprint.font_data_paths(Path(root))
    metadata: Mapping[str, Any] = {}
    glyphs: dict[str, Any] = {}
    for path in glyph_files:
        try:
            documents = _yaml_documents(path)
        except (OSError, yaml.YAMLError) as error:
            raise FontSourceError(f"{path}: {error}") from None
        for document in documents:
            if document is None:
                continue
            if not isinstance(document, dict) or not set(document) <= GLYPH_FILE_KEYS:
                raise FontSourceError(
                    f"{path}: a document is not a mapping of {', '.join(sorted(GLYPH_FILE_KEYS))}"
                )
            if "metadata" in document:
                metadata = document["metadata"] or {}
            glyphs.update(document.get("glyphs") or {})
    return FontSources(glyphs, read_glyph_names(names_path), metadata)


def read_glyph_names(path: Path) -> dict[str, int]:
    """The glyph-name map at `path` (postscript_glyph_names.yaml) through PyYAML: each glyph name it holds with its code point. Raises `FontSourceError` for a file that does not read as YAML or is no mapping."""
    import yaml

    try:
        names = yaml.load(path.read_text(), Loader=getattr(yaml, "CSafeLoader", yaml.SafeLoader)) or {}
    except (OSError, yaml.YAMLError) as error:
        raise FontSourceError(f"{path}: {error}") from None
    if not isinstance(names, dict):
        raise FontSourceError(f"{path}: the glyph-name map is no mapping")
    return names


@dataclass(frozen=True)
class FontIntent:
    """Each glyph's advance in font units, keyed by name; each code point's glyph; and each glyph the build gives a GDEF glyph class, with its class."""

    advances: Mapping[str, int]
    cmap: Mapping[int, str]
    glyph_classes: Mapping[str, int]

    def document(self) -> dict[str, Any]:
        """The request's `intent`: `advances` and `glyph_classes` as mappings, `cmap` as `[code point, glyph]` pairs in code point order."""
        return {
            "advances": dict(self.advances),
            "cmap": [[code, glyph] for code, glyph in sorted(self.cmap.items())],
            "glyph_classes": dict(self.glyph_classes),
        }


def proportional_name(key: str) -> str | None:
    """The name a proportional key gives its glyph, as the module docstring says, or None for a plain key."""
    if key.endswith(PROPORTIONAL):
        return key[: -len(PROPORTIONAL)]
    if PROPORTIONAL + "." in key:
        return key.replace(PROPORTIONAL + ".", ".", 1)
    return None


def _where(key: str, root: Path) -> str:
    """The glyph file under `root` whose glyphs hold `key` last, as the merge takes it, or `the glyph data` when none can be read to hold it. Only a refusal's message reads it."""
    import yaml

    loader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
    found = "the glyph data"
    for path in fingerprint.font_data_paths(root)[:-1]:
        try:
            documents = list(yaml.load_all(path.read_text(), Loader=loader))
        except OSError, yaml.YAMLError:
            continue
        if any(
            isinstance(document, dict) and key in (document.get("glyphs") or {}) for document in documents
        ):
            found = str(path.relative_to(root)) if path.is_relative_to(root) else str(path)
    return found


def _bitmap(record: Mapping[str, Any] | None) -> list:
    """A record's own bitmap rows, none for a record that holds none."""
    return list((record or {}).get("bitmap") or [])


def _width(rows: list) -> int:
    return max((len(row) for row in rows), default=0)


def _composed(
    record: Mapping[str, Any],
    records: Mapping[str, Mapping[str, Any]],
    renamed: Mapping[str, str],
    adjusts: Mapping[int, Any],
) -> tuple[int, int] | None:
    """A composite's canvas as the compile composes it (`compose` in engine/build-rs/src/assembly.rs), as (rows, width), or None when a part it names, or the anchor an accent sits on, is missing, which the compile refuses. A part is the glyph named as the composite names it with `.prop` after it when one is (a `x.prop.prop` key names `x.prop`), and the glyph of that name otherwise."""
    base_name = renamed.get(record["base"], record["base"])
    base = records.get(base_name + PROPORTIONAL, records.get(base_name))
    if base is None:
        return None
    rows = _bitmap(base)
    height, width, bottom = len(rows), _width(rows), base.get("y_offset", 0)
    for side in ("top", "bottom"):
        if side not in record:
            continue
        accent = records.get(record[side] + PROPORTIONAL, records.get(record[side]))
        anchor = base.get(f"{side}_mark_y")
        if accent is None or anchor is None:
            return None
        accent_rows = _bitmap(accent)
        mark_y = anchor + (adjusts.get(id(accent.get("bitmap"))) or {}).get(base_name, 0)
        accent_height = len(accent_rows)
        if side == "top":
            accent_bottom, accent_top = mark_y, mark_y + accent_height
        else:
            accent_bottom, accent_top = mark_y - accent_height, mark_y
        top = max(bottom + height, accent_top)
        bottom = min(bottom, accent_bottom)
        height, width = top - bottom, max(width, _width(accent_rows))
        if height <= 0:
            height, width = 0, 0
    return height, width


def _whole(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def code_point(name: str, postscript_names: Mapping[str, int]) -> int | None:
    """The code point a glyph name stands for, as the module docstring's cmap rule gives it, or None."""
    if len(name) == 1:
        return ord(name)
    if name.startswith("uni") and len(name) == 7:
        try:
            return int(name[3:], 16)
        except ValueError:
            return None
    if name.startswith("u") and not name.startswith("uni") and len(name) == 6:
        try:
            code = int(name[1:], 16)
        except ValueError:
            return postscript_names.get(name)
        return code if code > 0xFFFF else None
    return postscript_names.get(name)


def _glyph_classes(records: Mapping[str, Mapping[str, Any]]) -> dict[str, int]:
    marks = [name for name, record in records.items() if record.get("is_mark")]
    sides = {"top" if records[name].get("y_offset", 0) >= 0 else "bottom" for name in marks}
    anchored = {
        side: [
            name
            for name, record in records.items()
            if not record.get("is_mark")
            and (record.get("advance_width") is not None or record.get("bitmap"))
            and f"{side}_mark_y" in record
        ]
        for side in ("top", "bottom")
    }
    if not marks or not (anchored["top"] or anchored["bottom"]):
        return {}
    classes = {name: GDEF_BASE for side in sorted(sides) for name in anchored[side]}
    classes.update({name: GDEF_MARK for name in marks})
    return classes


def _glyph_file_records(
    sources: FontSources, minted: Mapping[str, Any], root: Path
) -> tuple[dict[str, Mapping[str, Any]], dict[str, str]]:
    """The glyph-file records under their proportional names, in the merge's order, less those a rune record takes, and each proportional key's name; refuses a record that is no mapping and two proportional keys of one name."""
    taken: dict[str, str] = {}
    for key, record in sources.glyphs.items():
        if record is not None and not isinstance(record, Mapping):
            kind = type(record).__name__
            raise FontSourceError(
                f"{_where(key, root)}: glyph {key} is {'an' if kind[0] in 'aeiou' else 'a'} {kind}, where a glyph record is a mapping"
            )
        name = proportional_name(key)
        if name is None:
            continue
        if name in taken:
            raise FontSourceError(
                f"{_where(taken[name], root)}: glyph {taken[name]} and {_where(key, root)}: glyph {key} both name {name} in the proportional fonts, of which the compile keeps only the later; rename one"
            )
        taken[name] = key
    records: dict[str, Mapping[str, Any]] = {}
    renamed: dict[str, str] = {}
    for key, record in sources.glyphs.items():
        name = proportional_name(key)
        if name is None and key in taken:
            continue
        name = key if name is None else name
        if name in minted:
            continue
        if name != key:
            renamed[key] = name
        if record is not None:
            records[name] = record
    return records, renamed


def senior(
    runes: Iterable[GlyphRecord],
    sources: FontSources | None,
    rune_codepoints: Mapping[str, int | None],
    root: Path = REPO_ROOT,
) -> FontIntent:
    """The intent for the Senior Regular compiled from the rune records `runes` and, for the whole font, `sources` (`load_sources`), as the module docstring gives it; `rune_codepoints` maps each modeled rune's name to its rune file's code point, None for a rune of no code point, and `root` is the checkout `sources` were loaded from, whose glyph files a refusal names. Raises `FontSourceError` for what the module docstring says it refuses."""
    minted: dict[str, Mapping[str, Any]] = {}
    for rune in runes:
        definition: dict[str, Any] = {"bitmap": list(rune.bitmap)}
        if rune.advance_width is not None:
            definition["advance_width"] = rune.advance_width
        minted[rune.name] = definition
    for name, pixels in BOUNDARY_PIXELS.items():
        minted.setdefault(name, {"bitmap": [], "advance_width": pixels})
    renamed = {f"{name}{PROPORTIONAL}": name for name in minted if name.startswith("qs")}
    keys: dict[str, str] = {}
    if sources is not None:
        records, glyph_file_names = _glyph_file_records(sources, minted, root)
        renamed.update(glyph_file_names)
        keys = {name: key for key, name in glyph_file_names.items()}
        postscript_names: Mapping[str, int] = sources.postscript_names
        pixel = sources.metadata["pixel_size"]
    else:
        from engine.pipeline.spec_load import yaml_value

        records = {}
        postscript_names = yaml_value((root / "postscript_glyph_names.yaml").read_text()) or {}
        pixel = RUNES_ALONE_PIXEL_SIZE
    records.update(minted)
    for name, record in records.items():
        width = record.get("advance_width")
        if width is not None and not _whole(width):
            raise FontSourceError(
                f"{_where(keys.get(name, name), root) if name not in minted else 'the glyph chain'}: glyph {keys.get(name, name)}'s advance_width is {width!r}, where an advance is a whole number of pixels"
            )
    adjusts: dict[int, Any] = {}
    for record in records.values():
        if record.get("is_mark") and record.get("bitmap") is not None and "base_y_adjust" in record:
            adjusts[id(record.get("bitmap"))] = record["base_y_adjust"]
    advances = {".notdef": DEFAULT_PIXELS * pixel}
    cmap = {0x20: "space"}
    for name, record in records.items():
        code = rune_codepoints[name] if name in rune_codepoints else code_point(name, postscript_names)
        if code is not None:
            cmap[code] = name
        if name == ".notdef":
            continue
        width = record.get("advance_width")
        if name == "space":
            if width is not None:
                advances[name] = width * pixel
            continue
        rows, drawn = len(_bitmap(record)), _width(_bitmap(record))
        if "base" in record and not record.get("bitmap"):
            composed = _composed(record, records, renamed, adjusts)
            if composed is None:
                continue
            rows, drawn = composed
        if rows == 0:
            advances[name] = (DEFAULT_PIXELS if width is None else width) * pixel
        elif width is not None:
            advances[name] = width * pixel
        else:
            tightened = name.split(".")[0].startswith(("qs", "uniE6"))
            advances[name] = (drawn + 2 - (1 if tightened else 0)) * pixel
    return FontIntent(advances, cmap, _glyph_classes(records))
