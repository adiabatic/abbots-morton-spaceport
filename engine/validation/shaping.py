"""HarfBuzz shaping for the review corpus (`engine/review/diff_units.py`, `engine/review/ink.py`), at HarfBuzz's default cluster level. Each Shaper holds one hb.Font, the TTFont glyph order of the same file for full glyph names (HarfBuzz's glyph_to_string truncates names to 63 bytes), and one reused buffer. A shaping that moves a glyph vertically or gives clusters out of order raises `AssertionError`. `fingerprint.review_code_paths` hashes this module into the corpus's `review_code`."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import uharfbuzz as hb
from fontTools.ttLib import TTFont


@dataclass(frozen=True)
class ShapeResult:
    names: tuple[str, ...]
    clusters: tuple[int, ...]
    positions: tuple[tuple[int, int, int], ...]


class Shaper:
    def __init__(self, font_path: Path | str) -> None:
        blob = hb.Blob.from_file_path(str(font_path))
        self._font = hb.Font(hb.Face(blob))
        self._glyph_order = TTFont(str(font_path)).getGlyphOrder()
        self._buf = hb.Buffer()

    def glyph_name(self, glyph_id: int) -> str:
        """Return the full compiled glyph name from the TTFont glyph order. hb.Font.glyph_to_string truncates names to 63 bytes, and this font has longer ones."""
        return self._glyph_order[glyph_id]

    def shape(self, text: str, features: dict[str, bool] | None = None) -> ShapeResult:
        buf = self._buf
        buf.clear_contents()
        buf.add_str(text)
        buf.guess_segment_properties()
        if features:
            hb.shape(self._font, buf, features)
        else:
            hb.shape(self._font, buf)
        names = tuple(self.glyph_name(info.codepoint) for info in buf.glyph_infos)
        clusters = tuple(info.cluster for info in buf.glyph_infos)
        positions = []
        for pos in buf.glyph_positions:
            if pos.y_advance != 0:
                raise AssertionError(f"nonzero y_advance shaping {text!r}")
            positions.append((pos.x_offset, pos.y_offset, pos.x_advance))
        if any(b < a for a, b in zip(clusters, clusters[1:])):
            raise AssertionError(f"non-monotonic clusters shaping {text!r}: {clusters}")
        return ShapeResult(names, clusters, tuple(positions))


def last_glyph_covering(clusters: tuple[int, ...], position: int) -> int:
    covering = -1
    for i, cluster in enumerate(clusters):
        if cluster <= position:
            covering = i
        else:
            break
    if covering < 0:
        raise ValueError(f"no glyph covers input position {position} (clusters={clusters})")
    return covering


def first_glyph_covering(clusters: tuple[int, ...], position: int) -> int:
    last = last_glyph_covering(clusters, position)
    value = clusters[last]
    first = last
    while first > 0 and clusters[first - 1] == value:
        first -= 1
    return first
