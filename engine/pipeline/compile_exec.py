"""Run the build crate's font compile and decode what it answers: `ams-build compile` (`engine/build-rs/src/compile.rs`, whose module docs specify the request, the answer and the errors, and `engine/build-rs/src/kern_compile.rs`, the kern request's), and the compile the glyph chain runs in its own process (an `ams-build glyph-chain` request's `compile`, `engine/build-rs/src/glyph_chain.rs`). Every font this repository builds comes from it.

- A build and a `--kern-only` pass compile Senior Regular and Bold inside the glyph chain (`run_build._run_glyph_chain`): `chain_field` writes the request's `compile`, the glyph files and the glyph-name map the whole Senior is compiled with (`font_data`) and the paths of the two fonts and the `.fea` sidecar, and `decode_chain_compile` reads what the chain answers for it, which `raise_refusal` raises as `FontCompileError`.
- `request_document` writes a compile request: Senior's from the glyph chain's records (`glyph_entries`), or Mono's and Junior's from `build_family.family_glyphs`' (`family_entries`), with the layout `compiled_layout` names (Junior's feature code from its parts, `junior_features`) or Departure Mono's for Mono (`departure_layout`). `kern_request` writes a kern request, which recompiles the rune kern lookups of fonts of this build. `run` runs one request through the binary and decodes its answer.
- `build_font` compiles Senior from glyph records and one Quikscript feature text, for the scratch build (`engine/tools/scratch_build.py`) and the tests that compile a font of their own; `with_kern` gives a font with its rune kern lookups recompiled from a kern text, for the review app's live kern preview (`kern_routes.with_live_kern`), without building the binary, waiting out a build that is relinking it, or running past `KERN_TIMEOUT_S`.

A request, a file or a font the binary refuses, its exit 1, raises `FontCompileError` with the binary's one-line message; a binary that is missing, gives no answer within `build_exec.TIMEOUT`, exits otherwise, or answers outside the specification raises `build_exec.RunError`.
"""

from __future__ import annotations

import json
import tempfile
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from engine.pipeline import build_exec, fingerprint

REPO_ROOT = Path(__file__).resolve().parents[2]
REQUEST_FORMAT = "ams-compile-request/1"
KERN_REQUEST_FORMAT = "ams-compile-kern-request/1"
ANSWER_FORMAT = "ams-compile/1"
FONT_KEYS = ("style", "path", "glyphs", "bytes", "tables")
# How long `with_kern` waits for a kern request, which takes about 10 ms on the shipped Senior: a bound on a hung or overloaded run that keeps the review app's preview answering, not a measure of the run.
KERN_TIMEOUT_S = 5.0
# Departure Mono, whose glyphs Mono bundles and whose layout tables it takes (`engine/build-rs/src/departure.rs`).
DEPARTURE_MONO = Path("reference") / "DepartureMono-Regular.otf"


class FontCompileError(Exception):
    """The build crate refused a compile: its request, a file it reads, or the font it would write. The message is the binary's, one line."""


@dataclass(frozen=True)
class Compiled:
    """One compile's answer: each font written, `{"style", "path", "glyphs", "bytes", "tables"}`, Regular first, and the feature compiler's warnings, each one line."""

    fonts: tuple[dict[str, Any], ...]
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class ChainCompile:
    """What the glyph chain answers for its `compile`: `refused`, the compile's message, or the fonts written and the warnings; `skipped` when the emission refused, so nothing was compiled."""

    refused: str | None = None
    compiled: Compiled | None = None
    skipped: bool = False


def font_data(root: Path = REPO_ROOT) -> tuple[list[Path], Path]:
    """The glyph files the whole font is compiled with, in the order they merge, and the glyph-name map (`fingerprint.font_data_paths`)."""
    *glyph_files, names = fingerprint.font_data_paths(Path(root))
    return glyph_files, names


def chain_field(regular: Path, bold: Path | None, fea: Path | None, root: Path = REPO_ROOT) -> dict[str, Any]:
    """The glyph chain request's `compile` for the whole Senior: the glyph files and glyph-name map under `root` (`font_data`), Regular at `regular`, Bold at `bold`, and the `.fea` sidecar at `fea`."""
    glyph_files, names = font_data(root)
    return {
        "glyph_files": [str(path) for path in glyph_files],
        "glyph_names": str(names),
        "outputs": {"regular": str(regular), "bold": None if bold is None else str(bold)},
        "fea": None if fea is None else str(fea),
    }


def _refuse(what: str, value: object) -> build_exec.RunError:
    return build_exec.RunError(
        f"the build binary answered {what} that is not what compile.rs specifies: {value!r:.200}"
    )


def _fonts(value: object) -> tuple[dict[str, Any], ...]:
    if not isinstance(value, list):
        raise _refuse("fonts", value)
    for font in value:
        if not isinstance(font, dict) or tuple(font) != FONT_KEYS:
            raise _refuse("a font", font)
    return tuple(value)


def _warnings(value: object) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(line, str) for line in value):
        raise _refuse("warnings", value)
    return tuple(value)


def decode_chain_compile(value: object) -> ChainCompile:
    """Decode the glyph chain's answer `compile` (glyph_chain.rs's module docs), refusing anything they do not allow."""
    if value is None:
        return ChainCompile(skipped=True)
    if isinstance(value, dict) and tuple(value) == ("refused",) and isinstance(value["refused"], str):
        return ChainCompile(refused=value["refused"])
    if not isinstance(value, dict) or tuple(value) != ("fonts", "warnings"):
        raise _refuse("a compile", value)
    return ChainCompile(compiled=Compiled(_fonts(value["fonts"]), _warnings(value["warnings"])))


def raise_refusal(compiled: ChainCompile) -> None:
    """Raise the chain's compile refusal as `FontCompileError`."""
    if compiled.refused is not None:
        raise FontCompileError(compiled.refused)


def glyph_entries(records: Iterable[Any]) -> list[dict[str, Any]]:
    """A request's `glyphs` from glyph records (`model.GlyphRecord`), in their order."""
    return [
        {
            "name": record.name,
            "bitmap": list(record.bitmap),
            "y_offset": record.y_offset,
            "advance_width": record.advance_width,
        }
        for record in records
    ]


def family_entries(records: Mapping[str, Mapping[str, Any]]) -> list[dict[str, Any]]:
    """A request's `glyphs` for Mono and Junior: the records `build_family.family_glyphs` makes, each under its key."""
    return [
        {
            "name": key,
            "bitmap": list(record["bitmap"]),
            "y_offset": record.get("y_offset", 0),
            "advance_width": record.get("advance_width"),
        }
        for key, record in records.items()
    ]


def junior_features(spec: Any, family: Any) -> dict[str, Any]:
    """A request's `features` for Junior: the parts the crate writes Junior's feature code from (`engine/build-rs/src/junior.rs`), with the mid-word glyphs its glyph files give: each Junior Quikscript glyph and the letter it draws, each cosmetic set's substitutions, the registry's cosmetic and isolated overlay sets, and the runes of the `shorts` predicate class."""
    from engine.pipeline import build_family
    from engine.pipeline.model import COSMETIC_OVERLAY

    features = spec.registry.features
    return {
        "junior": {
            "letters": [[glyph, letter] for glyph, letter in family.letters.items()],
            "cosmetic": [
                [tag, [[letter, copy] for letter, copy in pairs.items()]]
                for tag, pairs in family.cosmetic.items()
            ],
            "cosmetic_sets": sorted(
                tag for tag, info in features.items() if info.overlay == COSMETIC_OVERLAY
            ),
            "isolated_sets": sorted(
                tag for tag, info in features.items() if info.overlay == build_family.ISOLATED_OVERLAY
            ),
            "shorts": sorted(spec.registry.predicate_classes.get(build_family.SHORTS_CLASS, frozenset())),
        }
    }


def compiled_layout(features: Path | Mapping[str, Any] | None, fea: Path | None) -> dict[str, Any]:
    """A request's `layout` for a layout the crate compiles: `features` is None for no Quikscript feature code, one file's path, the emission's three texts' paths under `substitution`, `cursive` and `kern` (None for no kern text), or Junior's parts as `junior_features` gives them; `fea` is where the feature file is written, or None."""
    if isinstance(features, Mapping) and "junior" in features:
        named: Any = dict(features)
    elif isinstance(features, Mapping):
        named = {key: None if path is None else str(path) for key, path in features.items()}
    else:
        named = None if features is None else str(features)
    return {"compile": {"features": named, "fea": None if fea is None else str(fea)}}


def departure_layout(root: Path = REPO_ROOT) -> dict[str, Any]:
    """Mono's `layout`: Departure Mono under `root`, whose glyphs Mono bundles and whose layout tables it takes."""
    return {"departure": str(Path(root) / DEPARTURE_MONO)}


def request_document(
    variant: str,
    glyphs: list[dict[str, Any]],
    *,
    variation_sequences: Mapping[int, Mapping[int, str]] | None,
    glyph_files: Sequence[Path] | None,
    glyph_names: Path,
    layout: Mapping[str, Any] | None,
    regular: Path,
    bold: Path | None,
) -> dict[str, Any]:
    """The compile request compile.rs specifies: `variant` (`senior`, `junior` or `mono`), its `glyphs` (`glyph_entries`, `family_entries`), each selector's sequences, the glyph files (None for a Senior of the runes alone) and the glyph-name map, the request's `layout` as it stands (`compiled_layout`, `departure_layout`, or None for no layout tables), and the paths of Regular and Bold."""
    return {
        "format": REQUEST_FORMAT,
        "variant": variant,
        "glyphs": glyphs,
        "variation_sequences": [
            [selector, [[base, glyph] for base, glyph in sorted(mapping.items())]]
            for selector, mapping in sorted((variation_sequences or {}).items())
        ],
        "glyph_files": None if glyph_files is None else [str(path) for path in glyph_files],
        "glyph_names": str(glyph_names),
        "layout": None if layout is None else dict(layout),
        "outputs": {"regular": str(regular), "bold": None if bold is None else str(bold)},
    }


def kern_request(sources: Sequence[Path], outputs: Sequence[Path], kern: Path | None) -> dict[str, Any]:
    """The kern request kern_compile.rs specifies, over `sources` (Regular, then Bold) written at `outputs`, with the rune kern text at `kern`, or None for none."""
    fonts: dict[str, Any] = {"regular": None, "bold": None}
    for style, source, output in zip(("regular", "bold"), sources, outputs):
        fonts[style] = {"source": str(source), "output": str(output)}
    return {"format": KERN_REQUEST_FORMAT, "fonts": fonts, "kern": None if kern is None else str(kern)}


def decode_answer(stdout: bytes) -> Compiled:
    """Decode one `ams-compile/1` answer, refusing anything compile.rs does not specify."""
    text = stdout.decode()
    if text.count("\n") != 1 or not text.endswith("\n"):
        raise _refuse("an answer", text[:200])
    try:
        answer = json.loads(text)
    except json.JSONDecodeError as error:
        raise build_exec.RunError(
            f"the build binary answered compile with text that is not JSON: {error}"
        ) from None
    if (
        not isinstance(answer, dict)
        or tuple(answer) != ("format", "fonts")
        or answer["format"] != ANSWER_FORMAT
    ):
        raise _refuse("an answer", answer)
    return Compiled(_fonts(answer["fonts"]))


def run(
    request: Mapping[str, Any],
    *,
    build: bool = True,
    timeout: float = build_exec.TIMEOUT,
    wait_for_relink: bool = True,
) -> Compiled:
    """Run `ams-build compile` over `request`, which it writes into a scratch directory removed when the run ends, and return its answer with the feature compiler's warnings, which the binary writes on stderr. With `build` the binary is built first (`build_exec.ensure_built`); without it the binary a build left runs, as the review server's routes run it. `timeout` bounds the run, and without `wait_for_relink` a build relinking the binary refuses the run at once (`build_exec.RelinkingError`). Raises as the module docstring says."""
    if build:
        build_exec.ensure_built()
    with tempfile.TemporaryDirectory() as scratch:
        path = Path(scratch) / "request.json"
        path.write_text(json.dumps(request) + "\n")
        finished = build_exec.invoke(["compile", str(path)], timeout=timeout, wait_for_relink=wait_for_relink)
    errors = finished.stderr.decode(errors="replace")
    if finished.returncode == 1:
        raise FontCompileError(errors.strip().removeprefix("ams-build: "))
    if finished.returncode != 0:
        raise build_exec.RunError(
            f"the build binary exited {finished.returncode} on compile: {errors.strip()}"
        )
    warnings = []
    for line in errors.splitlines():
        if not line.startswith("[warn] the feature text: "):
            raise _refuse("a line on stderr", line)
        warnings.append(line.removeprefix("[warn] the feature text: "))
    answer = decode_answer(finished.stdout)
    return Compiled(answer.fonts, tuple(warnings))


def build_font(
    glyphs: Mapping[Any, Any],
    fea: str | None,
    out_path: Path,
    *,
    glyph_files: Sequence[Path] | None = None,
    variation_sequences: Mapping[int, Mapping[int, str]] | None = None,
    bold_path: Path | None = None,
    fea_path: Path | None = None,
    root: Path = REPO_ROOT,
) -> Path:
    """Compile Senior from the glyph records `glyphs` (a mapping, its values in order, a later record of one name replacing an earlier one) and the Quikscript feature text `fea` (None for none) into `out_path`, with its `.fea` sidecar at `fea_path` (by default `out_path` with a `.fea` suffix) and Bold at `bold_path` when one is given, and return `out_path`. `glyph_files` names the glyph files of the whole Senior (`font_data`), or None for a font of the runes alone; the glyph-name map is `root`'s. Raises as the module docstring says."""
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    _files, names = font_data(root)
    with tempfile.TemporaryDirectory() as scratch:
        features = None
        if fea is not None:
            features = Path(scratch) / "features.fea"
            features.write_text(fea)
        request = request_document(
            "senior",
            glyph_entries(glyphs.values()),
            variation_sequences=variation_sequences,
            glyph_files=glyph_files,
            glyph_names=names,
            layout=compiled_layout(features, fea_path or out_path.with_suffix(".fea")),
            regular=out_path,
            bold=bold_path,
        )
        run(request)
    return out_path


def with_kern(source: bytes, kern: str) -> bytes:
    """The font `source`, a Senior of this build, with its rune kern lookups recompiled from the rune kern text `kern` (empty for no kerned pair) and every other table as it stands (kern_compile.rs), through the binary a build left (`run` without `build`), within `KERN_TIMEOUT_S` and without waiting for a build that is relinking the binary. Raises as the module docstring says: `FontCompileError` for a font or text the crate refuses, and `build_exec.RunError` for a binary that is missing, relinking (`build_exec.RelinkingError`), killed, or gives no answer in time."""
    with tempfile.TemporaryDirectory() as scratch:
        directory = Path(scratch)
        font, output = directory / "source.otf", directory / "kerned.otf"
        font.write_bytes(source)
        text = None
        if kern:
            text = directory / "kern.fea"
            text.write_text(kern)
        run(kern_request([font], [output], text), build=False, timeout=KERN_TIMEOUT_S, wait_for_relink=False)
        return output.read_bytes()
