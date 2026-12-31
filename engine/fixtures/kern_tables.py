"""The text of `kern.tsv` as a second statement of it over a resolution of the kern records, which the tests hold a glyph chain's to (`engine/build-blood/kern_stage.blood`) and write small builds with, and the value of each kerned break."""

from __future__ import annotations

from engine.pipeline.kern import TSV_COLUMNS, KernResolution
from engine.pipeline.kernel_exec import CellPair

TSV_COMMENT = "# kern table: one row per facing pair (engine/pipeline/kern.py gives the columns)"


def kern_tsv(resolution: KernResolution) -> str:
    """Return `kern.tsv`'s text, laid out as the module docstring of engine/pipeline/kern.py says."""
    lines = [TSV_COMMENT, "\t".join(TSV_COLUMNS)]
    for pair in resolution.pairs:
        lines.append(
            "\t".join(
                (
                    pair.leading.rune,
                    pair.leading.name,
                    pair.following.rune,
                    pair.following.name,
                    str(pair.by),
                    ", ".join(str(decider) for decider in pair.deciders),
                    ",".join(pair.configs),
                    pair.mixed,
                )
            )
        )
    return "\n".join(lines) + "\n"


def member_values(resolution: KernResolution) -> dict[CellPair, int]:
    """Return each member break of every facing pair whose value is not 0, with that value."""
    return {member: pair.by for pair in resolution.pairs if pair.by for member in pair.members}
