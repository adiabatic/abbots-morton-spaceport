"""Read-back of the fonts the tests compile of their own (`compile_runs.build_font`): `ams readback` (`engine/build-blood/readback.blood`, whose opening comment specifies the request and the answer), the check that a compiled font holds exactly what its emission planned. A build reads its fonts back in its own process.

`verify` writes the plan's bytes and the request to a scratch directory and runs the program over them. A request, a plan or a font the program refuses raises `ReadbackRunError` with its message. A report that does not pass is an answer, not an error.
"""

from __future__ import annotations

import json
import tempfile
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from engine.fixtures import compile_runs
from engine.pipeline import build_exec
from engine.tools import ams_program

FORMAT = "ams-readback/2"
# A plan of no rune feature code, as the emission writes one.
EMPTY_PLAN: dict[str, Any] = {
    "format": "ams-emit-plan/1",
    "classes": [],
    "gsub": {
        "rule_count": 0,
        "marker_glyphs": {},
        "locked_glyphs": {},
        "named_glyphs": [],
        "ss10_input": {},
        "formation_guarded_rows": [],
        "formation_plain": [],
        "marker_lines": {},
        "settle_rules": [],
        "namer_dot_stage": None,
        "namer_midword": [],
        "calt_stages": [],
        "cosmetic_lines": {},
    },
    "cursive": [],
    "kern": [],
    "labels": {},
}


class ReadbackRunError(ams_program.RunError):
    """The program refused the request, the plan or the font, with the message it gave."""


@dataclass(frozen=True)
class Answer:
    """One run's answer: the text of `readback_summary.json`, the report it holds, the coverage check's message or None, and, for a request that held `intent_sources`, the intent the program computed from them."""

    summary: str
    report: dict[str, Any]
    coverage: str | None
    intent: dict[str, Any] | None = None


@dataclass(frozen=True)
class IntentSources:
    """What the program computes the build's intent for a font from (the request's `intent_sources`, which `engine/build-blood/readback_sources.blood` reads): the glyph records the glyph chain minted, as a compile request holds them (`compile_runs.glyph_entries`), each modeled rune's code point, None for a rune of none, the glyph files in the order they merge, or None for a font of runes alone, the glyph-name map, and the checkout the glyph files lie under, which a refusal names them relative to."""

    glyphs: tuple[Mapping[str, Any], ...]
    rune_codepoints: Mapping[str, int | None]
    glyph_files: tuple[Path, ...] | None
    glyph_names: Path
    root: Path

    def document(self) -> dict[str, Any]:
        """The request's `intent_sources`."""
        return {
            "glyphs": [dict(entry) for entry in self.glyphs],
            "rune_codepoints": dict(self.rune_codepoints),
            "glyph_files": None if self.glyph_files is None else [str(path) for path in self.glyph_files],
            "glyph_names": str(self.glyph_names),
            "root": str(self.root),
        }


def intent_sources(
    records: Iterable[Any],
    rune_codepoints: Mapping[str, int | None],
    *,
    whole: bool,
    root: Path = compile_runs.REPO_ROOT,
) -> IntentSources:
    """The sources of the intent for the Senior Regular compiled from the glyph records `records` (`model.GlyphRecord`) under the checkout `root`: with `whole`, the whole font, with the glyph files `compile_runs.font_data` names there; without, a font of runes alone. Either reads the glyph-name map under `root`."""
    glyph_files, names = compile_runs.font_data(root)
    return IntentSources(
        glyphs=tuple(compile_runs.glyph_entries(records)),
        rune_codepoints=dict(rune_codepoints),
        glyph_files=tuple(glyph_files) if whole else None,
        glyph_names=names,
        root=Path(root),
    )


def run(request: Mapping[str, Any]) -> Answer:
    """Run the program over `request`. Raises `ReadbackRunError` for a refusal, its exit 1, and `ams_program.RunError` for any other failure."""
    ams_program.ensure_built()
    with tempfile.TemporaryDirectory() as scratch:
        path = Path(scratch) / "request.json"
        path.write_text(json.dumps(request) + "\n")
        finished = build_exec.invoke(["readback", str(path)])
    errors = finished.stderr.decode(errors="replace").strip()
    if finished.returncode == 1:
        raise ReadbackRunError(errors.removeprefix(build_exec.ERROR_PREFIX))
    if finished.returncode != 0:
        raise ams_program.RunError(f"the program exited {finished.returncode} on readback: {errors}")
    answer = json.loads(finished.stdout)
    summary = answer["summary"]
    return Answer(summary, json.loads(summary), answer["coverage"], answer.get("intent"))


def verify(
    font: Path,
    plan: bytes,
    *,
    bold: Path | None = None,
    variation_sequences: Mapping[int, Mapping[int, str]] | None = None,
    coverage: tuple[str, Iterable[str]] | None = None,
    intent_sources: IntentSources | None = None,
) -> Answer:
    """Read back `font`, and `bold` beside it, against `plan`, the plan's bytes as the emission wrote them, the glyph chain's variation sequences, `coverage`, a glyph-facts sidecar's text and the spec's runes, or None for no coverage check, and the intent the program computes from `intent_sources`, or None for no check of it."""
    with tempfile.TemporaryDirectory() as scratch:
        plan_path = Path(scratch) / "plan.json"
        plan_path.write_bytes(plan)
        return run(
            {
                "format": FORMAT,
                "font": str(font),
                "bold": None if bold is None else str(bold),
                "plan": str(plan_path),
                "variation_sequences": [
                    [selector, [[base, glyph] for base, glyph in mapping.items()]]
                    for selector, mapping in (variation_sequences or {}).items()
                ],
                "coverage": None if coverage is None else {"facts": coverage[0], "runes": list(coverage[1])},
                **(
                    {"intent": None}
                    if intent_sources is None
                    else {"intent_sources": intent_sources.document()}
                ),
            }
        )
