"""Build and run `ams-sweep` (`engine/sweep-rs`), the Rust binary of the font-versus-settlement sweeps, which shapes with HarfBuzz at the version uharfbuzz bundles and settles with the kernel crate it links. Its `main.rs` lists the subcommands and what each reads and writes; this module is the Python side of each.

The binary is built and spawned under the discipline `kernel_exec.LOCK_PATH`'s comment describes for the kernel, with a lock of its own: `cargo_build` holds the lock exclusively through `cargo build` and the new binary's first run, and `run` holds it shared for the spawn only. `cargo_build` fetches the HarfBuzz source first (`harfbuzz_source.ensure_source`), which reaches the network only when the tree that `uv.lock` pins is not already unpacked.

`review_scan` runs the review corpus's candidate scan in the binary (`review-scan`, whose module `engine/sweep-rs/src/review_scan.rs` specifies it): it writes the request (`review_scan_request`), runs the one process at the width `review_scan_threads` derives, and reads the answer strictly (`decode_review_scan`), each configuration's substitutions, quiet records, join-row texts and count of texts shaped, as `diff_units.UnitFinder.add_config` keeps them.

`sweep_font` runs one unit of an acceptance configuration's conformance sweep in the binary, a settlement configuration's, a cosmetic configuration's or the isolated overlay's, over every text up to a maximum length or over a list of texts, a targeted unit of a settlement configuration, and returns its `conform.ConformanceConfigResult`. `sweep_font_reaped` returns the process's peaks beside it, which gate:conform's sweep and `make conform-deep` record for each of their units (`engine/tools/sweep_runner.py`, `engine/tools/deep_sweep.py`). The binary reads the font only through HarfBuzz; everything else its checks read that is neither settlement nor shaping comes from the facts file `sweep_facts` writes for the font, the overlay's labels and the cosmetic configurations' renames among them.

The module lives under `engine/tools` because the sweep is gate-side code: a module under `engine/pipeline` is in the tables' stamp (`fingerprint.pipeline_code_paths`), and nothing here feeds a table.
"""

from __future__ import annotations

import fcntl
import json
import os
import subprocess
import threading
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import IO, NamedTuple

from fontTools.ttLib import TTFont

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
from engine.tools import harfbuzz_source, memory_budget
from engine.tools.peak_rss import ReapedPeaks, reap_peaks_bytes

REPO_ROOT = Path(__file__).resolve().parents[2]
MANIFEST = REPO_ROOT / "engine" / "sweep-rs" / "Cargo.toml"
BINARY = MANIFEST.parent / "target" / "release" / "ams-sweep"
LOCK_PATH = MANIFEST.parent / "target" / ".ams-sweep-relink.lock"
# How long a build, the first run after it, or a `shape` call is waited for before it is killed: a limit that stops a hung process, not one that bounds a slow one.
TIMEOUT = 1800
BUILD_TAIL_LINES = 20

_BUILT = False


class SweepBuildError(RuntimeError):
    """The sweep binary did not build."""


class SweepRunError(RuntimeError):
    """The sweep binary is missing, gave no answer, or exited with an error."""


class _RelinkLock:
    def __init__(self, mode: int) -> None:
        self._mode = mode
        self._handle = None

    def __enter__(self):
        LOCK_PATH.parent.mkdir(parents=True, exist_ok=True)
        self._handle = LOCK_PATH.open("w")
        fcntl.flock(self._handle, self._mode)
        return self

    def __exit__(self, *_exc) -> None:
        assert self._handle is not None
        fcntl.flock(self._handle, fcntl.LOCK_UN)
        self._handle.close()


def _no_binary() -> SweepRunError:
    return SweepRunError(
        f"no sweep binary at {BINARY} — run `make sweep-build` first, or let the caller's cargo_build() build it"
    )


def _finish_first_exec_scan() -> None:
    """Run the new binary with no arguments, to which it answers with its usage and exit 2, and wait for it to exit, so the file's first-exec scan has ended before the caller releases the lock (`kernel_exec._finish_first_exec_scan`)."""
    try:
        finished = subprocess.run([str(BINARY)], capture_output=True, timeout=TIMEOUT)
    except FileNotFoundError:
        raise _no_binary() from None
    except subprocess.TimeoutExpired:
        raise SweepRunError(
            f"the sweep binary gave no answer within {TIMEOUT} seconds on its first run"
        ) from None
    if finished.returncode != 2:
        errors = finished.stderr.decode(errors="replace").strip()
        raise SweepRunError(f"the sweep binary exited {finished.returncode} on its first run: {errors}")


def cargo_build(*, capture: bool = True) -> None:
    """Fetch the pinned HarfBuzz source if it is not unpacked, then build the binary in release mode, holding the relink lock exclusively through the build and the new binary's first run. With `capture` false, cargo writes to this process's stdout and stderr as it runs."""
    arguments = ["cargo", "build", "--release", "--manifest-path", str(MANIFEST)]
    try:
        with _RelinkLock(fcntl.LOCK_EX):
            try:
                harfbuzz_source.ensure_source(REPO_ROOT)
            except harfbuzz_source.HarfBuzzSourceError as error:
                raise SweepBuildError(
                    f"the sweep binary's HarfBuzz source is not available: {error}"
                ) from None
            finished = subprocess.run(arguments, capture_output=capture, timeout=TIMEOUT)
            if finished.returncode == 0:
                _finish_first_exec_scan()
    except FileNotFoundError:
        raise SweepBuildError(
            "no cargo on PATH — install the Rust toolchain (https://rustup.rs) to build the sweep binary"
        ) from None
    except subprocess.TimeoutExpired:
        raise SweepBuildError(
            f"cargo gave no answer within {TIMEOUT} seconds on {' '.join(arguments)}"
        ) from None
    if finished.returncode != 0:
        if not capture:
            raise SweepBuildError(f"the sweep binary did not build (cargo exited {finished.returncode})")
        errors = finished.stderr.decode(errors="replace").strip().split("\n")
        tail = "\n".join(errors[-BUILD_TAIL_LINES:])
        raise SweepBuildError(f"the sweep binary did not build (cargo exited {finished.returncode}):\n{tail}")


def ensure_built() -> None:
    """Run `cargo_build` once per process and do nothing on later calls."""
    global _BUILT
    if _BUILT:
        return
    cargo_build()
    _BUILT = True


def spawn(arguments: Sequence[str], *, stdin: int | None, stderr: int = subprocess.PIPE) -> subprocess.Popen:
    """Spawn the binary with `arguments`, holding the relink lock shared for the spawn only, so a caller waits on the process without the lock. Raises `SweepRunError` for a missing binary."""
    try:
        with _RelinkLock(fcntl.LOCK_SH):
            return subprocess.Popen(
                [str(BINARY), *arguments], stdin=stdin, stdout=subprocess.PIPE, stderr=stderr
            )
    except FileNotFoundError:
        raise _no_binary() from None


def run(arguments: Sequence[str], stdin: bytes | None = None, *, timeout: float = TIMEOUT) -> bytes:
    """Run the binary to completion and return its stdout. Raises `SweepRunError` for a missing binary, a call that has not answered within `timeout` (after killing it), or a nonzero exit, with the binary's stderr in the message."""
    process = spawn(arguments, stdin=subprocess.PIPE if stdin is not None else None)
    try:
        stdout, stderr = process.communicate(stdin, timeout=timeout)
    except subprocess.TimeoutExpired:
        process.kill()
        process.communicate()
        raise SweepRunError(
            f"the sweep binary gave no answer within {timeout:.0f} seconds on {' '.join(arguments)}"
        ) from None
    if process.returncode != 0:
        errors = stderr.decode(errors="replace").strip()
        raise SweepRunError(f"the sweep binary exited {process.returncode} on {arguments[0]}: {errors}")
    return stdout


def harfbuzz_version() -> str:
    """The version of the HarfBuzz the binary links."""
    ensure_built()
    return run(["harfbuzz-version"]).decode().strip()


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
    ensure_built()
    arguments = ["shape", str(font_path), "-"]
    if features:
        arguments.append(f"--features={','.join(sorted(features))}")
    if not kern:
        arguments.append("--no-kern")
    lines = run(arguments, _texts_input(texts)).decode().split("\n")[:-1]
    if len(lines) != len(texts):
        raise SweepRunError(f"shape returned {len(lines)} lines for {len(texts)} texts")
    return [
        [ShapedSlot(*(int(field) for field in slot.split(":"))) for slot in line.split("\t") if slot]
        for line in lines
    ]


# The `format` of a facts file, which `sweep.rs`'s `FACTS_FORMAT` reads.
FACTS_FORMAT = "ams-sweep-facts/2"
# What `sweep-font --progress` writes before its count of texts shaped so far.
PROGRESS_PREFIX = "[p] shaped "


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
    """`sweep_font`, returning beside the result the `sweep-font` process's own resident peak and peak footprint (`peak_rss.reap_peaks_bytes`), either None where it cannot be read. `spawned`, when given, is called with the process as soon as it is spawned, before anything is read from it, so a caller on another thread can read its pid and kill it. A list of texts reaches the binary on its standard input."""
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
    ensure_built()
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
    stdout, peaks = _run_sweep(arguments, progress, spawned, stdin)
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


def _feed(pipe: IO[bytes], payload: bytes) -> None:
    """Write `payload` to a process's standard input and close it. A process that exits before reading it all, with an error or killed, closes the pipe, which is not this writer's error to report: the process's exit is."""
    try:
        pipe.write(payload)
    except BrokenPipeError:
        pass
    finally:
        try:
            pipe.close()
        except BrokenPipeError:
            pass


def _run_sweep(
    arguments: Sequence[str],
    progress: Callable[[int], None] | None,
    spawned: Callable[[subprocess.Popen], None] | None = None,
    stdin: bytes | None = None,
) -> tuple[bytes, ReapedPeaks]:
    """Run one process of the binary, `sweep-font` or `review-scan`, to completion and return its stdout and its peaks, passing each progress line's count to `progress` as it arrives. `spawned` gets the process first. `stdin`, when given, is written to the process's standard input from a thread of its own (`_feed`), so neither side waits on the other's pipe. It waits with no time limit, since a deep `sweep-font` unit runs for hours, and reads the peaks between the process's exit and its reap (`peak_rss.reap_peaks_bytes`), once both pipes are drained. An exception while it waits kills and reaps the process before it propagates, and every pipe is closed however it ends: standard input by its writer, or here when the writer never started. Raises `SweepRunError` for a nonzero exit, with the binary's stderr in the message, and for any stderr on a clean exit other than progress lines."""
    process = spawn(arguments, stdin=None if stdin is None else subprocess.PIPE)
    assert process.stdout is not None and process.stderr is not None
    stdout, stderr = process.stdout, process.stderr
    taken: list[bytes] = []
    reader = threading.Thread(target=lambda: taken.append(stdout.read()), daemon=True)
    writer = None
    if stdin is not None:
        assert process.stdin is not None
        writer = threading.Thread(target=_feed, args=(process.stdin, stdin), daemon=True)
    errors: list[str] = []
    with stdout, stderr:
        try:
            if spawned is not None:
                spawned(process)
            reader.start()
            if writer is not None:
                writer.start()
            for raw in stderr:
                line = raw.decode(errors="replace").rstrip("\n")
                count = line.removeprefix(PROGRESS_PREFIX)
                if progress is not None and count != line and count.isdigit():
                    progress(int(count))
                else:
                    errors.append(line)
            reader.join()
            if writer is not None:
                writer.join()
        except BaseException:
            process.kill()
            process.wait()
            if writer is not None and writer.ident is None and process.stdin is not None:
                process.stdin.close()
            raise
        peaks = reap_peaks_bytes(process)
        returncode = process.wait()
    if returncode != 0:
        raise SweepRunError(f"the sweep binary exited {returncode} on {arguments[0]}: {chr(10).join(errors)}")
    if errors:
        raise SweepRunError(f"the sweep binary wrote to stderr on a clean exit: {chr(10).join(errors)}")
    return (taken[0] if taken else b""), peaks


# The `format` of a review-scan request and of its answer, which `review_scan.rs`'s `REQUEST_FORMAT` and `ANSWER_FORMAT` name.
REVIEW_SCAN_REQUEST_FORMAT = "ams-review-scan-request/1"
REVIEW_SCAN_ANSWER_FORMAT = "ams-review-scan-answer/1"
# Where a join row's text came from, as `review-scan` names it (`review_scan.rs`'s `Source`): a candidate the main scan saw it in, which a row with no text keeps too, the kerning inventory's text, an extended text, or the bounded pair search.
REVIEW_SCAN_SOURCES = ("candidate", "inventory", "extended", "search")
# What one worker of the `review-scan` process holds, the divisor of `review_scan_threads`. A worker holds a HarfBuzz shaper over each font, which maps the font file and loads its layout tables at the first text, its scratch runs, and the reductions of the item it is on. The process holds the rest until its scan ends, a share that grows with the diff, with its changed letters times its configurations and with its changed join rows: the request, every configuration's candidates packed at once, every main-scan item's reductions and every join group's shaped texts, held until the threads finish, and the answer. The readings are the whole process's resident peak (`ReviewScan.peaks`, `peak_rss.reap_peaks_bytes`) on the 18-core M5 Pro 48 GiB MacBook Pro in Low Power Mode. Over the table diff of the accepted snapshot 15cd082c53c0 against the build of commit 6d86f180, whose letters, join rows and texts `review_scan_parity` prints, three runs at each width: 26.3 to 26.4 MB at one worker, 31.6 to 31.8 at two, 41.9 to 42.1 at four, 53.7 to 54.2 at six, 64.0 to 65.1 at eight, 84.9 to 85.3 at twelve and 115.8 at eighteen; each worker past the first adds about 5 MB, most of it the font files' mapped pages. Over a stress diff built by hand for the reading, the snapshot 5e50de8426b4's diff against the same build with three hundred random extra texts a configuration and the after font's GSUB table removed, so that nearly every candidate is a substitution, two runs at each width: 129.3 to 133.1 MB at one worker and 139.3 to 139.4 at eighteen, the process's share there outweighing the workers'. The highest share a worker has of the peak is the one-worker reading, which carries the process's share too, so every worker is booked at the stress diff's, 133.1 MB rounded up to 134 MB, which covers the process over those two diffs at every width measured and bounds no larger diff's. The scan runs only under `review_scan_parity`, run by hand beside nothing the cycle books, so nothing is subtracted. Retake the real diff's readings with `uv run python -m engine.tools.review_scan_parity --threads N`, which prints each width's peak; re-measure when the diffs the scan meets grow (more changed letters, configurations or join rows, or the accept sweep's texts), when the alphabet grows, since a changed letter's candidates grow with its square, or when an item or the process holds more.
REVIEW_SCAN_WORKER_BYTES = 134_000_000

_REVIEW_SCAN_THREADS_ENV = "AMS_REVIEW_SCAN_THREADS"


@dataclass(frozen=True)
class ScanLetter:
    """A letter whose rows changed under a configuration, as `review-scan` reads it: its rune, its spelling or None, and the certificate texts of its rules in either table (`diff_units.rune_certificates`)."""

    rune: str
    word: str | None
    certificates: tuple[str, ...]


@dataclass(frozen=True)
class ScanJoin:
    """A changed join row, as `review-scan` reads it: its two cells, whether the old and the new table hold it, each cell's spelling or None, and the kerning inventory's shortest text that holds the pair in the new font, or None."""

    left: str
    right: str
    old: bool
    new: bool
    left_word: str | None
    right_word: str | None
    inventory: str | None


@dataclass(frozen=True)
class ScanConfig:
    """One configuration of a review-scan request: its name, the features it turns on, its changed letters in `diff_units.changed_letters` order, the accept's sweep's texts under it, and its changed join rows in diff order."""

    config: str
    features: tuple[str, ...]
    letters: tuple[ScanLetter, ...]
    extra_texts: tuple[str, ...]
    joins: tuple[ScanJoin, ...]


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
    """The quiet record of a changed letter no substitution of the configuration names, `diff_units._QuietRecord`'s fields."""

    rune: str
    unattributed: str | None
    quiet_certificate: str | None
    quiet: str | None
    certificate: str | None


@dataclass(frozen=True)
class ScanFound:
    """A changed join row's text, or None, and where it came from, one of `REVIEW_SCAN_SOURCES`."""

    text: str | None
    source: str


@dataclass(frozen=True)
class ScanAnswer:
    """What `review-scan` answers for one configuration: how many texts `add_config` would shape, its cell changes in the order the scan first meets them, the quiet records of its letters in request order, and each join row's text in request order."""

    config: str
    texts: int
    substitutions: tuple[ScanCell, ...]
    quiet: tuple[ScanQuiet, ...]
    joins: tuple[ScanFound, ...]


class ReviewScan(NamedTuple):
    """`review_scan`'s answers, one a configuration in request order, beside the process's peaks."""

    answers: list[ScanAnswer]
    peaks: ReapedPeaks


def review_scan_threads(*, total_bytes: int | None = None) -> int:
    """How many threads the `review-scan` process runs: `AMS_REVIEW_SCAN_THREADS` whenever it is set, and otherwise as many workers of `REVIEW_SCAN_WORKER_BYTES` as `memory_budget.how_many_fit` finds room for, capped at the cores this process may run on (`memory_budget.usable_cores`), and at least one. A stated width is floored at one and not capped here, since the binary caps it at the cores and its items, and a value that is not a bare count raises. `total_bytes` is a keyword so a test can compute the width for an invented machine."""
    stated = os.environ.get(_REVIEW_SCAN_THREADS_ENV)
    if stated is not None:
        try:
            return max(1, int(stated))
        except ValueError:
            raise RuntimeError(
                f"{_REVIEW_SCAN_THREADS_ENV}={stated!r} is not a width: it takes a bare decimal count of threads, and leaving it unset is what asks for the width this machine derives."
            ) from None
    return memory_budget.how_many_fit(
        REVIEW_SCAN_WORKER_BYTES, cap=memory_budget.usable_cores(), total_bytes=total_bytes
    )


def review_scan_request(
    glyphs: tuple[Sequence[str], Sequence[str]],
    unlike: Collection[str],
    alphabet: Sequence[str],
    context: int,
    configs: Sequence[ScanConfig],
) -> bytes:
    """The request `review-scan` reads, as `review_scan.rs` lays it out: each font's glyph order, the glyphs whose outlines differ (sorted), the alphabet's code points, the sweep's context, and each configuration. Raises `ValueError` for an alphabet symbol that is not one character, and for a text holding a lone surrogate, which JSON cannot carry, naming its configuration and its code points."""
    if any(len(symbol) != 1 for symbol in alphabet):
        raise ValueError("review-scan takes an alphabet of single characters")
    for config in configs:
        texts = [
            *(text for letter in config.letters for text in (letter.word, *letter.certificates)),
            *config.extra_texts,
            *(text for row in config.joins for text in (row.left_word, row.right_word, row.inventory)),
        ]
        for text in texts:
            if text is not None and any(0xD800 <= ord(character) <= 0xDFFF for character in text):
                spelled = " ".join(f"{ord(character):04X}" for character in text)
                raise ValueError(
                    f"{config.config}: the text {spelled} holds a lone surrogate, which no review-scan request can carry"
                )
    document = {
        "format": REVIEW_SCAN_REQUEST_FORMAT,
        "glyphs": [list(glyphs[0]), list(glyphs[1])],
        "unlike": sorted(unlike),
        "alphabet": [ord(symbol) for symbol in alphabet],
        "context": context,
        "configs": [
            {
                "config": config.config,
                "features": list(config.features),
                "letters": [
                    {"rune": letter.rune, "word": letter.word, "certificates": list(letter.certificates)}
                    for letter in config.letters
                ],
                "extra_texts": list(config.extra_texts),
                "joins": [
                    {
                        "left": row.left,
                        "right": row.right,
                        "old": row.old,
                        "new": row.new,
                        "left_word": row.left_word,
                        "right_word": row.right_word,
                        "inventory": row.inventory,
                    }
                    for row in config.joins
                ],
            }
            for config in configs
        ],
    }
    return (json.dumps(document, separators=(",", ":")) + "\n").encode()


def review_scan(
    before_font: Path,
    after_font: Path,
    configs: Sequence[ScanConfig],
    *,
    unlike: Collection[str],
    alphabet: Sequence[str],
    context: int,
    threads: int = 1,
) -> ReviewScan:
    """Run the review corpus's candidate scan over `configs` in one `review-scan` process at `threads` threads, the before font's run against the after font's, and return its answers, read by `decode_review_scan`, beside the process's peaks. Each font's glyph order is read here (`getGlyphOrder`), so the binary names a glyph id as `Shaper.glyph_name` does. `unlike` is every glyph name both fonts have whose outlines differ, `alphabet` the alphabet's symbols in order and `context` the input sweep's letters of context (`diff_units.UnitFinder`). The request reaches the binary on its standard input. Raises `ValueError`, before the binary runs, for a request `review_scan_request` cannot write: an alphabet symbol that is not one character, or a text holding a lone surrogate. Raises `SweepRunError` for a request the binary refuses, a failure it reports, and an answer `decode_review_scan` refuses."""
    orders = []
    for path in (before_font, after_font):
        font = TTFont(str(path), lazy=True)
        try:
            orders.append(font.getGlyphOrder())
        finally:
            font.close()
    request = review_scan_request((orders[0], orders[1]), unlike, alphabet, context, configs)
    ensure_built()
    arguments = ["review-scan", str(before_font), str(after_font), "-", f"--threads={max(1, threads)}"]
    stdout, peaks = _run_sweep(arguments, None, stdin=request)
    return ReviewScan(decode_review_scan(stdout, configs), peaks)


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


def _scan_answer(row: object, config: ScanConfig) -> ScanAnswer:
    """One configuration of the answer, checked against the configuration it answers."""

    def refuse(what: str) -> SweepRunError:
        return SweepRunError(f"review-scan answered {config.config} with {what}")

    if not isinstance(row, dict) or row.keys() != {"config", "texts", "substitutions", "quiet", "joins"}:
        raise refuse("other than {config, texts, substitutions, quiet, joins}")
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
        fields = ("rune", "unattributed", "quiet_certificate", "quiet", "certificate")
        if (
            not isinstance(record, dict)
            or record.keys() != set(fields)
            or record["rune"] not in letters
            or not all(_optional_text(record[field]) for field in fields[1:])
        ):
            raise refuse(f"the malformed quiet record {record!r}")
        certificates = letters[record["rune"]].certificates
        if record["certificate"] != (min(certificates, key=_text_order) if certificates else None):
            raise refuse(f"a quiet record whose certificate is not {record['rune']}'s least")
        quiet.append(ScanQuiet(*(record[field] for field in fields)))
    runes = [record.rune for record in quiet]
    if runes != sorted(set(runes), key=order.index):
        raise refuse("quiet records out of the request's letter order")
    if not isinstance(row["joins"], list) or len(row["joins"]) != len(config.joins):
        raise refuse(f"other than one text for each of its {len(config.joins)} join rows")
    joins: list[ScanFound] = []
    for found in row["joins"]:
        if (
            not isinstance(found, dict)
            or found.keys() != {"text", "source"}
            or not _optional_text(found["text"])
            or found["source"] not in REVIEW_SCAN_SOURCES
            or (found["text"] is None and found["source"] != "candidate")
        ):
            raise refuse(f"the malformed join text {found!r}")
        joins.append(ScanFound(found["text"], found["source"]))
    return ScanAnswer(config.config, row["texts"], tuple(cells), tuple(quiet), tuple(joins))


def decode_review_scan(stdout: bytes, configs: Sequence[ScanConfig]) -> list[ScanAnswer]:
    """Read `review-scan`'s answer to a request over `configs`, refusing with `SweepRunError` anything but one JSON line in `REVIEW_SCAN_ANSWER_FORMAT` that answers each configuration in request order with exactly the fields `review_scan.rs` writes: a substitution's texts are its length, distinct and in candidate order, and its left pairs distinct and sorted; a quiet record names a letter of the configuration, in the request's letter order, and its certificate is that letter's least; and each join row has a text or None with a source of `REVIEW_SCAN_SOURCES`, `candidate` where it has none."""
    if not stdout.endswith(b"\n") or b"\n" in stdout[:-1]:
        raise SweepRunError("review-scan answered other than one line")
    try:
        document = json.loads(stdout)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise SweepRunError(f"review-scan's answer is not JSON: {error}") from None
    if (
        not isinstance(document, dict)
        or document.keys() != {"format", "configs"}
        or document["format"] != REVIEW_SCAN_ANSWER_FORMAT
    ):
        raise SweepRunError(f"review-scan's answer is not an {REVIEW_SCAN_ANSWER_FORMAT} document")
    rows = document["configs"]
    if not isinstance(rows, list) or len(rows) != len(configs):
        raise SweepRunError(f"review-scan answered other than the {len(configs)} configurations it was asked")
    return [_scan_answer(row, config) for row, config in zip(rows, configs)]


def main() -> None:
    cargo_build(capture=False)


if __name__ == "__main__":
    main()
