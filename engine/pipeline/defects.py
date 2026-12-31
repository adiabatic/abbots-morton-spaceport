"""The findings of the defect gates, the reviewed allow-list that blesses them (`read_allow`), and the kern editor's contact check of the breaks an edit moves (`check_kerned_breaks`).

The defect gates run in `ams-build`, and the opening comment of `engine/build-blood/defects.blood` specifies every gate and signature. A build runs them in its glyph chain. The review server answers a kern edit without running a build, so its kern editor has `ams-build draw` check the breaks the edit moves (`engine/build-blood/draw.blood`) as the gates check a build's kerned breaks (`E-CONTACT`): a break stands at the left glyph's compiled advance plus the kern stage's value for the pair (`kern.KernResolution.member_values`), the letters that join either glyph's far side move with it, and a cosmetic copy takes its cell's place. A defect whose signature is in the allow-list (the reviewed entries of `engine/contact-allow.yaml`) is reported as blessed instead of as an error, so an entry blesses the contact at one kern and one size, and another is reported again.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from engine.pipeline.model import CellId, ResolvedSpec
from engine.pipeline.table import JoinTable


@dataclass(frozen=True)
class Defect:
    code: str
    signature: str
    message: str


@dataclass
class DefectReport:
    errors: list[Defect] = field(default_factory=list)
    blessed: list[Defect] = field(default_factory=list)


def read_allow(path: Path) -> frozenset[str]:
    """Return the signatures a contact allow-list file (`engine/contact-allow.yaml`) blesses."""
    return frozenset(entry["signature"] for entry in yaml.safe_load(Path(path).read_text()) or ())


def check_kerned_breaks(
    spec: ResolvedSpec,
    allow: Iterable[str],
    cells: Iterable[CellId],
    checks: Sequence[Mapping[tuple[CellId, CellId], int]],
    joins: Path | JoinTable | None = None,
    *,
    build: bool = True,
) -> list[DefectReport]:
    """Check each of `checks`, a mapping from kerned break to its value in pixels, as the module docstring says, over the settled cells `cells`, the overlay's source cells and the kern glyphs, with the letters `joins`' rows join to each glyph, none without a join table (`minting.draw`). With `build` false the binary a build left runs and no compiler does."""
    from engine.pipeline import minting

    drawn = minting.draw(spec, cells, contact=(allow, joins, checks), build=build)
    assert drawn.contact is not None
    return [DefectReport(list(errors), list(blessed)) for errors, blessed in drawn.contact]
