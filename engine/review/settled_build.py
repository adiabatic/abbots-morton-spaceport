"""Whether the build a snapshot is to be taken of is one green build of the sources on disk, for the two ways to take one that compare it with no corpus: `engine.review.snapshot take` and the accept's `--retake`. An ordinary accept needs none of it, since it takes only the build whose font and tables' stamp the reviewed corpus records."""

from __future__ import annotations

from pathlib import Path

from engine.tools import artifact_cycle, cycle_paths

BUILD_REMEDY = "run `uv run python -m engine.pipeline.run_build` or `make artifact-cycle`"


def refusal(tables: Path) -> str | None:
    """Why the build in `tables` is no green build of the sources on disk, or None when it is one, or when `tables` is another directory than the build's own, for which no run keeps records. The tables' stamp does not say it: a build that went red or was killed after its tables, and before its font, leaves this tree's stamp over the font of the build before, and an edit to a kern line moves no stamp. So the Stage A record must match the sources (`artifact_cycle.stage_a_current`), run_build's green record must stand unmarked (`green_record.artifacts_replaced`), and no kern line or font-data line may have moved since that green, which neither says (`artifact_cycle.font_only_label`)."""
    if Path(tables).resolve() != cycle_paths.BUILD_OUT.resolve():
        return None
    if not artifact_cycle.stage_a_current(artifact_cycle.ROOT):
        return f"the last run over {tables} did not pass over the sources on disk; {BUILD_REMEDY}"
    record = artifact_cycle.read_green_record(cycle_paths.BUILD_GREEN)
    if record is None or artifact_cycle.artifacts_replaced(record):
        return f"no green build stands for the files in {tables}; {BUILD_REMEDY}"
    moved = artifact_cycle.moved_input_labels(
        record, artifact_cycle.run_build_skip_files(artifact_cycle.ROOT)
    )
    if any(artifact_cycle.font_only_label(label) for label in moved or ()):
        return f"a kern line or the font's data moved since the green build in {tables}; {BUILD_REMEDY}"
    return None
