"""Publish the six shipped fonts, Mono, Junior and Senior in Regular and Bold, into site/ under their shipped file names (`uv run python -m engine.tools.build_fonts`, which `make all` runs with `--build`). The font suite's session publishes through the same function before it collects, without `--build`.

Mono and Junior come from the rune files and the non-Quikscript glyph files, which `ams fonts` reads and compiles (`build_mono_and_junior`) with no settlement table, so they build while the tables are stale or absent. Senior is run_build's build: the command copies engine/out/build/Senior-Regular.otf and Senior-Bold.otf, and before it writes anything, and again right before the copy, it refuses with `StaleSeniorError`, naming the build command, when either is missing or no longer the build of its inputs (`senior_staleness`). `--build` runs that build first (`RUN_BUILD_COMMAND`) when the Senior is not current, as its `--kern-only` pass when that pass is enough (`kern_only_suffices`), and refuses only when the build fails. The glyph-facts sidecar the `data-expect` checker reads stays beside the build under engine/out/build (`glyph_facts.FILE_NAME`), so site/, which the deploy uploads whole, holds only what the site serves. The staleness decision reads run_build's own records:

- the run_build green record (`cycle_paths.BUILD_GREEN`) must hold every line of the run_build skip key (`skip_keys.run_build_skip_lines`) as it reads on disk, a gate-side line aside (`skip_keys.gate_side_label`), since no font reads one, and must not be marked as one whose files a later run replaced (`green_record.artifacts_replaced`);
- the Stage A record must be present (`fingerprint.read_stage_a`), since a build deletes it before its first write under engine/out/build and writes it back only once its gates pass, so its absence means a build that wrote there stopped or failed since the green one.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path
from typing import Sequence

from engine.pipeline import (
    build_exec,
    build_lock,
    compile_exec,
    fingerprint,
    glyph_facts,
    run_build,
    table,
)
from engine.tools import ams_program, skip_keys
from engine.tools.green_record import artifacts_replaced, read_green_record
from engine.tools.suite_fonts import font_file_name

REPO_ROOT = Path(__file__).resolve().parents[2]
SITE_DIR = REPO_ROOT / "site"
FONTS = ("mono", "junior", "senior")
# The build's Senior by style, as run_build writes it (`run_build.OUT_DIR`, `cycle_paths.BUILD_FONTS`).
BUILD_OUT = Path("engine") / "out" / "build"
SENIOR_SOURCES = {"Regular": "Senior-Regular.otf", "Bold": "Senior-Bold.otf"}
RUN_BUILD_MODULE = "engine.pipeline.run_build"
RUN_BUILD_COMMAND = f"uv run python -m {RUN_BUILD_MODULE}"
KERN_ONLY_FLAG = "--kern-only"
# What each line of the program's warnings starts with.
WARNING_PREFIX = "[warn] "


class StaleSeniorError(Exception):
    pass


def senior_staleness(root: Path = REPO_ROOT) -> str | None:
    """Why the build's Senior under `root`'s engine/out/build is not the build of the inputs on disk, or None when it is (the module docstring gives the test)."""
    from engine.tools import cycle_paths

    root = Path(root)
    build_out = root / BUILD_OUT
    missing = [
        (BUILD_OUT / name).as_posix()
        for name in (*SENIOR_SOURCES.values(), glyph_facts.FILE_NAME)
        if not (build_out / name).is_file()
    ]
    if missing:
        return f"{' and '.join(missing)} {'is' if len(missing) == 1 else 'are'} missing"
    if fingerprint.read_stage_a(build_out) is None:
        return f"{BUILD_OUT.as_posix()} holds no Stage A record, so a build that wrote there since the last green one stopped or failed"
    record = read_green_record(cycle_paths.BUILD_GREEN)
    if record is None or not isinstance(record.get("files"), dict):
        return "run_build has no green build on record"
    moved = skip_keys.moved_input_labels(record, skip_keys.run_build_skip_files(root)) or []
    font_side = [label for label in moved if not skip_keys.gate_side_label(label)]
    if font_side:
        return f"its inputs moved since run_build's last green build: {skip_keys.capped_labels(font_side)}"
    if not skip_keys.stage_a_current(root):
        return "its Stage A record names other code or data than the sources on disk, so it was built from an edit that has been undone since"
    if artifacts_replaced(record):
        return "a run since run_build's last green build replaced that build's fonts"
    return None


def require_current_senior(root: Path = REPO_ROOT) -> None:
    """Raise `StaleSeniorError`, naming the build command, while `senior_staleness` gives a reason."""
    reason = senior_staleness(root)
    if reason is not None:
        raise StaleSeniorError(
            f"the build's Senior is not current: {reason}. Build it with `{RUN_BUILD_COMMAND}`, or with `make all`, which runs it and publishes the fonts (a `make artifact-cycle` pass runs it too)"
        )


def kern_only_suffices(root: Path = REPO_ROOT) -> bool:
    """Whether `run_build --kern-only` rebuilds the stale Senior under `root` and records its green: only kern lines and font-data lines moved since the last green build, or nothing did and a later run replaced its font, and the build on disk is one that pass stands on. These are the artifact cycle's own conditions for planning that pass (`skip_keys.kern_only_rebuild`, `kern_only_base_present`, `skip_keys.stage_a_current`), so `make all` after a kern edit recompiles the font over the tables on disk, as a cycle pass does, instead of running the whole build. The two checks of the build on disk read the live checkout, so for any other `root` the answer is no."""
    from engine.tools import cycle_paths

    root = Path(root)
    if root != REPO_ROOT:
        return False
    record = read_green_record(cycle_paths.BUILD_GREEN)
    return (
        skip_keys.kern_only_rebuild(record, skip_keys.run_build_skip_files(root)) is not None
        and kern_only_base_present()
        and skip_keys.stage_a_current(root)
    )


def kern_only_base_present() -> bool:
    """Return whether engine/out/build holds what `run_build --kern-only` makes the font again over: the tables of the sources on disk (`run_build.serialized_tables`), the join table beside them, and the Manual-pin summary, which the pass keeps. Together with the Stage A record (`skip_keys.stage_a_current`) that is all the program asks of a build (`kern_only_build` in `engine/build-blood/build_command.blood`), so a planned rebuild is never one it refuses, which would otherwise be planned again on every pass until `--fresh`."""
    from engine.tools import cycle_paths

    out = run_build.OUT_DIR
    try:
        table.read_join_tsv(table.joins_path(out))
        pins = json.loads(cycle_paths.BUILD_SUMMARY_FILES["manual_pins"].read_text())
    except OSError, ValueError:
        return False
    return isinstance(pins, dict) and run_build.serialized_tables(out, run_build.tables_inputs()) is not None


def build_stale_senior(root: Path = REPO_ROOT) -> None:
    """Run the Senior's build (in a child with the terminal as its output) when `senior_staleness` gives a reason, and raise `StaleSeniorError` when the build fails or leaves the Senior stale. The build is `RUN_BUILD_COMMAND`, with `KERN_ONLY_FLAG` when that pass suffices (`kern_only_suffices`)."""
    reason = senior_staleness(root)
    if reason is None:
        return
    flags = [KERN_ONLY_FLAG] if kern_only_suffices(root) else []
    command = " ".join([RUN_BUILD_COMMAND, *flags])
    print(f"build_fonts: the build's Senior is not current ({reason}); building it with `{command}`")
    sys.stdout.flush()
    returncode = subprocess.run(
        [sys.executable, "-m", RUN_BUILD_MODULE, *flags], cwd=root, check=False
    ).returncode
    if returncode != 0:
        raise StaleSeniorError(f"`{command}` failed (exit {returncode}), so the Senior is not published")
    require_current_senior(root)


def build_mono_and_junior(
    out_dir: Path, fonts: Sequence[str] = ("mono", "junior"), root: Path = REPO_ROOT
) -> list[Path]:
    """Build the fonts `fonts` names of Mono and Junior, Regular and Bold, from the checkout `root` into `out_dir` under their shipped file names, in one run of `ams fonts` (the opening comment of `engine/build-blood/family.blood` says what it reads, makes and refuses), and return the font paths, Mono's first. A font whose bytes are already on disk is left alone, and the run replaces every font it writes or none. The program's warnings go to stderr. Raises `compile_exec.FontCompileError` for what the program refuses, a checkout that does not load and a set alphabet switch among it, and `ams_program.RunError` for a program that cannot answer."""
    if not fonts:
        return []
    ams_program.ensure_built()
    finished = build_exec.invoke(["fonts", f"--root={root}", f"--out={out_dir}", f"--only={','.join(fonts)}"])
    lines = finished.stderr.decode(errors="replace").splitlines()
    while lines and lines[0].startswith(WARNING_PREFIX):
        print(lines.pop(0), file=sys.stderr)
    message = "\n".join(lines).removeprefix(build_exec.ERROR_PREFIX)
    if finished.returncode == 1:
        raise compile_exec.FontCompileError(message)
    if finished.returncode != 0:
        raise ams_program.RunError(f"the build binary exited {finished.returncode} on fonts: {message}")
    return [Path(font["path"]) for font in compile_exec.decode_answer(finished.stdout).fonts]


def _copy_if_changed(source: Path, path: Path) -> None:
    data = source.read_bytes()
    if not path.is_file() or path.read_bytes() != data:
        path.write_bytes(data)


def _copy_senior(out_dir: Path, root: Path) -> list[Path]:
    """Check the Senior's currency again, since a run may have replaced it while Mono and Junior were built, and copy it, Regular and Bold, into `out_dir` under the shipped file names, both under the lock every run that writes there holds (`build_lock.reading`), so none replaces a font in between; raise `StaleSeniorError`, copying nothing, when it is not current. The copy leaves a file that already holds the same bytes alone, as the Mono and Junior builds do, so a server's watch on the fonts sees only a real change. Return the paths."""
    out_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    with build_lock.reading(root / BUILD_OUT):
        require_current_senior(root)
        for style, source in SENIOR_SOURCES.items():
            path = out_dir / font_file_name("senior", style)
            _copy_if_changed(root / BUILD_OUT / source, path)
            written.append(path)
    return written


def build(out_dir: Path, fonts: Sequence[str] = FONTS, root: Path = REPO_ROOT) -> list[Path]:
    """Write the fonts `fonts` names, each in Regular and Bold, into `out_dir` under their shipped file names, and return their paths. Senior's currency is checked before anything is written and again right before it is copied (`_copy_senior`), so a Senior a run replaces while Mono and Junior are built is refused, with those two already written."""
    out_dir, root = Path(out_dir), Path(root)
    if "senior" in fonts:
        require_current_senior(root)
    written = build_mono_and_junior(out_dir, [font for font in fonts if font != "senior"], root)
    if "senior" in fonts:
        written += _copy_senior(out_dir, root)
    return written


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m engine.tools.build_fonts",
        description="Publish the shipped fonts into site/: Mono and Junior from the rune files and the glyph files, and Senior from run_build's build under engine/out/build.",
    )
    parser.add_argument(
        "--build",
        action="store_true",
        help=f"run the Senior's build (`{RUN_BUILD_COMMAND}`) first when it is not current, instead of refusing",
    )
    args = parser.parse_args(argv)
    started = time.monotonic()
    try:
        if args.build:
            build_stale_senior()
        written = build(SITE_DIR)
    except (StaleSeniorError, compile_exec.FontCompileError) as error:
        print(f"build_fonts: {error}", file=sys.stderr)
        return 1
    except (ams_program.BuildError, ams_program.RunError) as error:
        print(f"build_fonts: ams failed: {error}", file=sys.stderr)
        return 1
    for path in written:
        print(f"wrote {path.relative_to(REPO_ROOT) if path.is_relative_to(REPO_ROOT) else path}")
    print(f"{len(written)} fonts in {time.monotonic() - started:.1f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
