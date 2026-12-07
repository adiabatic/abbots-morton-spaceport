"""Run the sweeps and the shaping subcommands of `ams-sweep` (`engine/sweep-rs`), the Rust binary of the font-versus-settlement sweeps, which shapes with HarfBuzz at the version uharfbuzz bundles and settles with the kernel crate it links. Its `main.rs` lists the subcommands and what each reads and writes; this module is the Python side of `shape`, `harfbuzz-version` and `sweep-font`. `engine/tools/sweep_binary.py` builds and spawns the binary for every caller, this one among them, under the binary's relink lock.

`sweep_font` runs one unit of an acceptance configuration's conformance sweep in the binary, a settlement configuration's, a cosmetic configuration's or the isolated overlay's, over every text up to a maximum length or over a list of texts, a targeted unit of a settlement configuration, and returns its `conform.ConformanceConfigResult`. `sweep_font_reaped` returns the process's peaks beside it, which gate:conform's sweep and `make conform-deep` record for each of their units (`engine/tools/sweep_runner.py`, `engine/tools/deep_sweep.py`). The binary reads the font only through HarfBuzz; everything else its checks read that is neither settlement nor shaping comes from the facts file `sweep_facts` writes for the font, the overlay's labels and the cosmetic configurations' renames among them.

The module lives under `engine/tools` because the sweep is gate-side code: a module under `engine/pipeline` is in the tables' stamp (`fingerprint.pipeline_code_paths`), and nothing here feeds a table.
"""

from __future__ import annotations

import json
import subprocess
from collections.abc import Callable, Collection, Mapping, Sequence
from pathlib import Path
from typing import NamedTuple

from engine.pipeline import conform, kernel_exec, settle
from engine.pipeline.labels import features_for_config
from engine.pipeline.model import (
    CellId,
    GlyphRecord,
    ResolvedSpec,
    cosmetic_renames,
    isolated_overlay_active,
    settlement_features,
)
from engine.pipeline.shapers import Shaper, isolated_overlay_labels, isolated_overlay_tokens
from engine.tools import sweep_binary
from engine.tools.peak_rss import ReapedPeaks


def harfbuzz_version() -> str:
    """The version of the HarfBuzz the binary links."""
    sweep_binary.ensure_built()
    return sweep_binary.run(["harfbuzz-version"]).decode().strip()


class _Spellings(dict[int, str]):
    """Each code point's spelling in `_texts_input`'s form, its hexadecimal digits and a space, made the first time `str.translate` asks for it."""

    def __missing__(self, codepoint: int) -> str:
        spelling = self[codepoint] = f"{codepoint:X} "
        return spelling


def _texts_input(texts: Sequence[str]) -> bytes:
    """The texts as the binary reads them, `shape`'s input and `sweep-font --texts=`'s: one text a line, its code points in hexadecimal separated by spaces. One `str.translate` spells a text, its last space giving way to the newline, in about a third of the time formatting each code point takes; a targeted unit's thread spells the unit's texts before it starts the unit's process (`sweep_font_reaped`), holding the interpreter's lock while it does."""
    spellings = _Spellings()
    return "".join(text.translate(spellings)[:-1] + "\n" for text in texts).encode()


class ShapedSlot(NamedTuple):
    """One shaped slot as `ams-sweep shape` writes it: `Shaper.shape`'s fields less the glyph name, which is the font's glyph order at `gid`."""

    gid: int
    cluster: int
    x_advance: int
    x_offset: int
    y_offset: int


def shape(
    font_path: Path, texts: Sequence[str], features: Collection[str] = (), kern: bool = True
) -> list[list[ShapedSlot]]:
    """Shape each of `texts` over the font with the binary's HarfBuzz, with `features` on and, with `kern` False, `kern` off, as `Shaper.shape` does with uharfbuzz, and return each text's slots."""
    sweep_binary.ensure_built()
    arguments = ["shape", str(font_path), "-"]
    if features:
        arguments.append(f"--features={','.join(sorted(features))}")
    if not kern:
        arguments.append("--no-kern")
    lines = sweep_binary.run(arguments, _texts_input(texts)).decode().split("\n")[:-1]
    if len(lines) != len(texts):
        raise sweep_binary.SweepRunError(f"shape returned {len(lines)} lines for {len(texts)} texts")
    return [
        [ShapedSlot(*(int(field) for field in slot.split(":"))) for slot in line.split("\t") if slot]
        for line in lines
    ]


# The `format` of a facts file, which `sweep.rs`'s `FACTS_FORMAT` reads.
FACTS_FORMAT = "ams-sweep-facts/2"


def sweep_facts(
    path: Path,
    font_path: Path,
    spec: ResolvedSpec,
    glyphs: Mapping[CellId, GlyphRecord] | None,
    kern_sides: conform.KernSides | None,
) -> Path:
    """Write the facts file `sweep-font` reads for `font_path` at `path` and return `path`. It holds what the binary's checks read that is neither settlement nor shaping: the font's glyph order (`getGlyphOrder`, so a glyph id is its index), and by glyph its `hmtx` advance (`Shaper.advance`), an outline class that two glyphs share exactly when `Shaper.outline_signature` is equal, and its entry and exit anchors in font units (`conform.anchors_in_font_units` over `glyphs`, or no anchors at all without them, so the sweep checks no join); the kern assignment (`kern_sides`, or none, so the sweep checks no kerned advance), by glyph name; `labels.BOUNDARY_GLYPH_NAMES`; the splitter code points (`conform.splitting_boundary_chars`); the alphabet's code points in order (`labels.spec_alphabet`); and the glyph name minted for each settled cell (`glyphs`), keyed by `settle.cell_label`, which the kernel spells alike. A cell whose name is empty is left out, and the binary expects its `cell_label` in its place. Two cells under one label with different names raise `ValueError`, since the binary could not tell them apart.

    Beside them it holds what the binary needs to sweep the configurations that are not settlement configurations (`overlay_facts`, `cosmetic_facts`): the isolated overlay's features and each alphabet symbol's overlay label, and each cosmetic configuration's features and renames, so one facts file serves every unit of a run.
    """
    shaper = Shaper(Path(font_path))
    order = shaper.tt.getGlyphOrder()
    classes: dict[tuple, int] = {}
    outlines = [classes.setdefault(shaper.outline_signature(name), len(classes)) for name in order]
    anchors = None
    if glyphs:
        anchors_of = conform.anchors_in_font_units({record.name: record for record in glyphs.values()})
        anchors = []
        for name in order:
            found = anchors_of(name) or {}
            anchors.append([found.get("entry"), found.get("exit")])
    kern = None
    if kern_sides is not None:
        kern = {
            "leading": dict(kern_sides.leading),
            "following": dict(kern_sides.following),
            "values": [[lead, follow, value] for (lead, follow), value in kern_sides.values.items()],
        }
    cells: dict[str, str] = {}
    for cell, record in (glyphs or {}).items():
        if not record.name:
            continue
        label = settle.cell_label(spec, cell)
        if cells.setdefault(label, record.name) != record.name:
            raise ValueError(
                f"two cells share the label {label} under the names {cells[label]} and {record.name}"
            )
    facts = {
        "format": FACTS_FORMAT,
        "glyphs": order,
        "advances": [shaper.advance(name) for name in order],
        "outlines": outlines,
        "anchors": anchors,
        "kern": kern,
        "boundary_glyphs": sorted(conform.BOUNDARY_GLYPH_NAMES),
        "splitters": sorted(ord(ch) for ch in conform.splitting_boundary_chars(spec)),
        "alphabet": [ord(ch) for ch in conform.spec_alphabet(spec)],
        "cells": sorted(cells.items()),
        "overlay": overlay_facts(spec),
        "cosmetic": cosmetic_facts(spec, glyphs),
    }
    path = Path(path)
    path.write_text(json.dumps(facts, separators=(",", ":")) + "\n")
    return path


def overlay_facts(spec: ResolvedSpec) -> dict | None:
    """The isolated overlay's part of the facts, or None for a spec whose registry marks no feature `overlay: isolated`: those features (`isolated_overlay_active`), with which `sweep-font` tells the overlay's unit from the others, and the glyph name each alphabet symbol renders as under them, in the alphabet's order, which is `isolated_overlay_labels` over `isolated_overlay_tokens`. Both give one name a symbol, whatever the symbols beside it, so a text's expected names are its symbols' labels in turn."""
    features = sorted(
        feature for feature in spec.registry.features if isolated_overlay_active(spec, (feature,))
    )
    if not features:
        return None
    alphabet = "".join(conform.spec_alphabet(spec))
    labels = isolated_overlay_labels(spec, isolated_overlay_tokens(spec, alphabet))
    if len(labels) != len(alphabet):
        raise ValueError(f"the overlay names {len(labels)} glyphs for the {len(alphabet)} alphabet symbols")
    return {"features": features, "labels": labels}


def cosmetic_facts(spec: ResolvedSpec, glyphs: Mapping[CellId, GlyphRecord] | None) -> list:
    """Each cosmetic configuration's part of the facts, as `[features, renames]`: for each of `conform.COSMETIC_CONFIGS` whose features differ from its settlement features, which is how a cosmetic configuration is told from a settlement one (`_settle_features`), its features and the renames `cosmetic_renames` gives them over `glyphs`' names. `sweep-font` finds a cosmetic unit's renames by its features."""
    glyph_names = {cell: record.name for cell, record in (glyphs or {}).items()}
    entries = []
    for config in conform.COSMETIC_CONFIGS:
        features = features_for_config(config)
        if _settle_features(spec, features) != features:
            renames = cosmetic_renames(spec, features, glyph_names)
            entries.append([sorted(features), sorted(renames.items())])
    return entries


def _settle_features(spec: ResolvedSpec, features: frozenset[str]) -> frozenset[str]:
    """The features a configuration's walk settles under: its settlement features (`model.settlement_features`) less any the spec's registry does not know, as a pinned spec that predates a cosmetic set does not."""
    return settlement_features(spec, features) & frozenset(spec.registry.features)


def _codepoint(ch: str) -> str:
    return f"U+{ord(ch):04X}"


def sweep_font(
    spec: ResolvedSpec,
    facts: Path,
    font_path: Path,
    config: str,
    max_length: int | None = None,
    *,
    texts: Sequence[str] | None = None,
    last: str | None = None,
    triggers: frozenset[str] = frozenset(),
    max_windows: int | None = None,
    progress: Callable[[int], None] | None = None,
) -> conform.ConformanceConfigResult:
    """Sweep one unit of the acceptance configuration `config` in the binary and return its result, the texts shaped over `font_path` and compared with the kernel's settlement in this process's settlement modes (`kernel_exec.settlement_flags`), the walk releasing its windows before they pass `max_windows`. `facts` is what `sweep_facts` wrote for the font.

    The unit's texts are given one of two ways. With `max_length`, they are the texts of length 1 to `max_length` over the alphabet in `conform.sweep_texts`' order, those ending in `last` when it is given and holding one of `triggers` when they are given, and the walk's horizon is `max_length`. With `texts` in its place, a targeted unit (`engine/tools/deep_sweep.py`), they are `texts` in their order, each a string of alphabet symbols, and the walk's horizon is the longest of them. Either way each divergence is ranked by its text's symbols, not by its place among the unit's texts, so `conform.merge_unit_results` merges units of either kind. Both or neither, or `texts` beside `last` or `triggers`, raises `ValueError`.

    A configuration that is not a settlement configuration is swept whole whatever `max_length` is. A cosmetic configuration, whose features differ from its settlement features, is swept to `conform.COSMETIC_MAX_LENGTH`, and given `texts`, `last` or `triggers` raises `ValueError`. The overlay (`isolated_overlay_active`) is swept to `conform.OVERLAY_MAX_LENGTH` with no walk, so `max_windows` does not reach it, and given `texts` or `triggers` it raises `ValueError`, since it sweeps every overlay text and no caller asks for either; a `last` takes the overlay texts that end in it.

    `progress`, when given, is called with the count of texts shaped so far after each chunk of the binary's `TEXT_CHUNK` texts (`engine/sweep-rs/src/sweep.rs`), of a length or of the list, and after each length's last texts or the list's, or for the overlay after each length alone. `sweep_font_reaped` runs it and returns the process's peaks beside the result.
    """
    result, _peaks = sweep_font_reaped(
        spec,
        facts,
        font_path,
        config,
        max_length,
        texts=texts,
        last=last,
        triggers=triggers,
        max_windows=max_windows,
        progress=progress,
    )
    return result


def sweep_font_reaped(
    spec: ResolvedSpec,
    facts: Path,
    font_path: Path,
    config: str,
    max_length: int | None = None,
    *,
    texts: Sequence[str] | None = None,
    last: str | None = None,
    triggers: frozenset[str] = frozenset(),
    max_windows: int | None = None,
    progress: Callable[[int], None] | None = None,
    spawned: Callable[[subprocess.Popen], None] | None = None,
) -> tuple[conform.ConformanceConfigResult, ReapedPeaks]:
    """`sweep_font`, returning beside the result the `sweep-font` process's own resident peak and peak footprint (`sweep_binary.run_reaped`), either None where it cannot be read. `spawned`, when given, is called with the process as soon as it is spawned, before anything is read from it, so a caller on another thread can read its pid and kill it. A list of texts reaches the binary on its standard input."""
    if (max_length is None) == (texts is None) or (texts is not None and (last is not None or triggers)):
        raise ValueError(
            "sweep-font sweeps every text up to a maximum length or a list of texts: give one of max_length and texts, and last or triggers only with max_length"
        )
    features = features_for_config(config)
    settle_features = _settle_features(spec, features)
    if settle_features != features:
        if texts is not None or last is not None or triggers:
            raise ValueError(
                f"{config} is a cosmetic configuration, swept whole to its own maximum length: give it no texts, last or triggers"
            )
        max_length = conform.COSMETIC_MAX_LENGTH
    if isolated_overlay_active(spec, features):
        if texts is not None or triggers:
            raise ValueError(
                f"{config} is an overlay configuration, which sweeps every text to its own maximum length: give it no texts or triggers"
            )
        max_length = conform.OVERLAY_MAX_LENGTH
        settle_features = frozenset()
        max_windows = None
    sweep_binary.ensure_built()
    arguments = [
        "sweep-font",
        str(kernel_exec._spec_dump(spec)),
        str(facts),
        str(font_path),
        f"--max-length={max_length}" if texts is None else "--texts=-",
        f"--config={config}",
    ]
    if last is not None:
        arguments.append(f"--last={_codepoint(last)}")
    if features:
        arguments.append(f"--features={','.join(sorted(features))}")
    if settle_features:
        arguments.append(f"--settle-features={','.join(sorted(settle_features))}")
    if triggers:
        arguments.append(f"--triggers={','.join(_codepoint(ch) for ch in sorted(triggers))}")
    if max_windows is not None:
        arguments.append(f"--memo-windows={max_windows}")
    arguments.extend(kernel_exec.settlement_flags())
    if progress is not None:
        arguments.append("--progress")
    stdin = None if texts is None else _texts_input(texts)
    stdout, peaks = sweep_binary.run_reaped(arguments, progress, spawned, stdin)
    document = json.loads(stdout)
    result = conform.ConformanceConfigResult(
        config=document["config"],
        sequences=document["sequences"],
        shaping_runs=document["shaping_runs"],
        divergences_by_kind=dict(document["divergences_by_kind"]),
        exemplars=[
            conform.DivergenceExemplar(
                conform.Divergence(
                    exemplar["text"],
                    document["config"],
                    exemplar["position"],
                    exemplar["expected"],
                    exemplar["got"],
                    exemplar["kind"],
                ),
                exemplar["length"],
                exemplar["rank"],
            )
            for exemplar in document["exemplars"]
        ],
        first_seen={kind: tuple(seen) for kind, seen in document["first_seen"].items()},
        modes=list(document["modes"]),
    )
    return result, peaks
