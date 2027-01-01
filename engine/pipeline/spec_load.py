"""Load the rune files, the script registry, the kern glyph file and the ligature-omission ledger into a `ResolvedSpec`, through the spec loader, `ams spec` (`engine/spec-blood`). The loader reads every file with its YAML 1.2 reader, checks each against its schema under engine/schema/, runs the lints, resolves the records, holds the right-facing ligature omissions to their ledger and checks the kern records; `engine/spec-blood/load.blood` says how it reads a store, and `engine/spec-blood/yaml.blood` what it refuses that a YAML 1.1 reader would read. `load_spec` runs one `ams spec load` and rebuilds the whole spec from the three documents it writes (`resolved_spec`), re-raises each of the load's warnings as a `SpecWarning`, and raises a store the loader refuses as a `SpecError` with every issue's file, path, line and message.

A rune's `kern:` block becomes its `Rune.kern` (`model.KernBlock`), which the kernel's spec dump leaves out; the kern payload carries it, and the extras carry the other fields the dump leaves out, each rune's `cosmetic:` records and the registry's variation sequences and kern glyphs. Ligature outgoing inheritance records which trailing stance each ligature stance takes its kern records from (`KernBlock.inherits`); the kern stage applies them (`engine/kernel-blood/kern_records.blood`, **Tiers.**).

The alphabet switch (`ams_program.RUNES_ENV`) narrows `load_default_spec` to a small alphabet: the whole store loads and resolves first, and the loader narrows it to the runes the switch names (`--runes=`, `narrowed` in `engine/spec-blood/load.blood`, which `narrowed` here restates for a spec already in memory). A spec the switch narrows to fewer runes than the store holds carries `model.ResolvedSpec.narrowed`, which the kern stage reads and no dump or stamp does, so the kern stage leaves stale records to the whole alphabet's build (`engine/kernel-blood/kern_records.blood`, **Precedence.**).
"""

from __future__ import annotations

import json
import os
import subprocess
import warnings
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from engine.pipeline import kernel_io
from engine.pipeline.model import (
    CosmeticRecord,
    KernBlock,
    KernGlyph,
    KernGroup,
    ResolvedSpec,
    VariationSelector,
)
from engine.tools import ams_program

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_RUNES_DIR = REPO_ROOT / "glyph_data" / "runes"
DEFAULT_REGISTRY_PATH = REPO_ROOT / "glyph_data" / "script.yaml"
DEFAULT_SCHEMA_DIR = REPO_ROOT / "engine" / "schema"
# The glyph file the registry's kern glyphs are drawn in and keep their `kern:` lists in.
DEFAULT_KERN_GLYPHS_PATH = REPO_ROOT / "glyph_data" / "punctuation.yaml"
# The ledger of right-facing ligature omissions the checkout's own rune store is held to.
DEFAULT_LIGATURE_OMISSIONS_PATH = REPO_ROOT / "engine" / "ligature-omissions.yaml"
# The format of the document `ams spec load` writes.
LOAD_FORMAT = "ams-spec-load/1"


@dataclass(frozen=True)
class SpecIssue:
    file: str
    path: str
    message: str
    line: int | None = None

    def __str__(self) -> str:
        where = f"{self.file}:{self.line}" if self.line is not None else self.file
        at = f" at {self.path}" if self.path else ""
        return f"{where}{at}: {self.message}"


class SpecError(Exception):
    def __init__(
        self,
        file: str,
        path: str,
        message: str,
        line: int | None = None,
        issues: tuple[SpecIssue, ...] | None = None,
    ):
        if issues is None:
            issues = (SpecIssue(file, path, message, line),)
        self.issues = tuple(issues)
        super().__init__("\n".join(str(issue) for issue in self.issues))

    @classmethod
    def from_issues(cls, issues: list[SpecIssue] | tuple[SpecIssue, ...]) -> "SpecError":
        ordered = tuple(issues)
        first = ordered[0]
        return cls(first.file, first.path, first.message, first.line, issues=ordered)


class SpecWarning(UserWarning):
    pass


class SpecRunError(ams_program.RunError):
    """The spec loader answered with something other than its documents."""


def _said(answer: subprocess.CompletedProcess[bytes]) -> str:
    return answer.stderr.decode(errors="replace").strip()


# The exception each failure other than a `SpecError` that the loader names is raised as, with the loader's message as its text: a file that does not open as the operating system's error, and a file that is not UTF-8 or a schema that is not JSON as a ValueError.
_FAILURES: dict[str, type[Exception]] = {
    "FileNotFoundError": FileNotFoundError,
    "PermissionError": PermissionError,
    "IsADirectoryError": IsADirectoryError,
    "OSError": OSError,
    "UnicodeDecodeError": ValueError,
    "JSONDecodeError": ValueError,
    "ValueError": ValueError,
    "TypeError": TypeError,
}


def load_arguments(
    runes_dir: Path,
    registry_path: Path,
    schema_dir: Path,
    glyphs_path: Path = DEFAULT_KERN_GLYPHS_PATH,
    omissions_path: Path | None = None,
    runes: str | None = None,
) -> list[str]:
    """Return the arguments after the subcommand that make `ams spec` load the store `load_spec` names: the checkout's own rune store held to `DEFAULT_LIGATURE_OMISSIONS_PATH` when no ledger is given and any other store to none, file labels relative to `REPO_ROOT`, and with `runes`, a value in the alphabet switch's form, the spec narrowed to the runes it names."""
    runes_dir = Path(runes_dir)
    if omissions_path is None and runes_dir.resolve() == DEFAULT_RUNES_DIR.resolve():
        omissions_path = DEFAULT_LIGATURE_OMISSIONS_PATH
    arguments = [
        str(runes_dir),
        str(Path(registry_path)),
        str(Path(schema_dir)),
        f"--glyphs={Path(glyphs_path)}",
        f"--root={REPO_ROOT}",
        "--no-omissions" if omissions_path is None else f"--omissions={Path(omissions_path)}",
    ]
    if runes is not None:
        arguments.append(f"--runes={runes}")
    return arguments


def _refusal(error: dict) -> Exception:
    """The exception for the `error` of an `ams-spec-load/1` document."""
    kind, message = error.get("kind"), error.get("message")
    if kind == "SpecError":
        return SpecError.from_issues(
            [
                SpecIssue(issue["file"], issue["path"], issue["message"], issue["line"])
                for issue in error["issues"]
            ]
        )
    failure = _FAILURES.get(kind) if isinstance(kind, str) else None
    if failure is None or not isinstance(message, str):
        return SpecRunError(f"ams spec load answered an error it does not name: {error!r}")
    return failure(message)


def _load_document(arguments: Sequence[str]) -> dict[str, Any]:
    """Run `ams spec load` with `arguments` (`load_arguments`) and return its `ams-spec-load/1` document, the warnings re-raised as `SpecWarning`s in their order, or raise what the load refused with (`_refusal`). Raises `SpecRunError` for a binary that answers with anything else."""
    ams_program.ensure_built()
    answer = ams_program.invoke("spec", ["load", *arguments])
    if answer.returncode not in (0, 1) or not answer.stdout:
        raise SpecRunError(f"ams spec load exited {answer.returncode}: {_said(answer)}")
    document = json.loads(answer.stdout)
    if not isinstance(document, dict) or document.get("format") != LOAD_FORMAT:
        raise SpecRunError(f"ams spec load answered something other than an {LOAD_FORMAT} document")
    for message in document["warnings"]:
        warnings.warn(message, SpecWarning, stacklevel=3)
    if document["error"] is not None:
        raise _refusal(document["error"])
    return document


def resolved_spec(dump: Any, kern: Any, extras: Any) -> ResolvedSpec:
    """Return the whole `ResolvedSpec` from the three documents `ams spec load` writes, each parsed from its JSON: the dump (`kernel_io.spec_json`'s form, with its format marker), the kern payload (`kernel_io.kern_payload`'s) and the extras (`{"cosmetic": {rune: [CosmeticRecord, ...]}, "variation_sequences": [[selector, VariationSelector], ...], "kern_glyphs": [...], "labels": {set: label}}`), every record through the dump's codec. Raises ValueError for a document that is not one of these or names other runes than the dump."""
    if not isinstance(dump, dict) or dump.get("format") != kernel_io.SPEC_FORMAT:
        raise ValueError(f"not an {kernel_io.SPEC_FORMAT} dump")
    spec = kernel_io._decode(ResolvedSpec, {key: item for key, item in dump.items() if key != "format"})
    if not isinstance(kern, dict) or set(kern) != {"narrowed", "runes", "kern_glyphs", "kern_groups"}:
        raise ValueError("a kern payload carries exactly narrowed, runes, kern_glyphs and kern_groups")
    if not isinstance(extras, dict) or set(extras) != {
        "cosmetic",
        "variation_sequences",
        "kern_glyphs",
        "labels",
    }:
        raise ValueError("the extras carry exactly cosmetic, variation_sequences, kern_glyphs and labels")
    blocks = kernel_io._decode(Mapping[str, KernBlock], kern["runes"])
    cosmetic = kernel_io._decode(Mapping[str, tuple[CosmeticRecord, ...]], extras["cosmetic"])
    if list(blocks) != list(spec.runes) or list(cosmetic) != list(spec.runes):
        raise ValueError("the kern payload and the extras name other runes than the dump")
    pairs = kernel_io._decode(tuple[tuple[int, VariationSelector], ...], extras["variation_sequences"])
    labels = kernel_io._decode(Mapping[str, str], extras["labels"])
    return ResolvedSpec(
        runes={
            name: replace(rune, cosmetic=cosmetic[name], kern=blocks[name])
            for name, rune in spec.runes.items()
        },
        registry=replace(
            spec.registry,
            features={
                tag: replace(info, label=labels.get(tag)) for tag, info in spec.registry.features.items()
            },
            variation_sequences=dict(pairs),
            kern_glyphs=kernel_io._decode(tuple[str, ...], extras["kern_glyphs"]),
        ),
        kern_glyphs=kernel_io._decode(Mapping[str, KernGlyph], kern["kern_glyphs"]),
        kern_groups=kernel_io._decode(Mapping[str, KernGroup], kern["kern_groups"]),
        narrowed=kernel_io._decode(bool, kern["narrowed"]),
    )


def load_spec(
    runes_dir: Path,
    registry_path: Path,
    schema_dir: Path,
    glyphs_path: Path = DEFAULT_KERN_GLYPHS_PATH,
    omissions_path: Path | None = None,
    *,
    runes: str | None = None,
) -> ResolvedSpec:
    """Load the rune files under `runes_dir` and the registry at `registry_path`, checked against the schemas under `schema_dir`, into a `ResolvedSpec`, with the registry's kern glyphs read from the glyph file at `glyphs_path`, which a registry that lists none never opens. The right-facing ligature omissions are held to the ledger at `omissions_path`: the checkout's own store to `DEFAULT_LIGATURE_OMISSIONS_PATH` when none is given, and any other store, such as a fixture's or an accepted snapshot's, only when one is. With `runes`, a value in the alphabet switch's form, the spec is narrowed to the runes it names. Each warning the load gives is raised as a `SpecWarning`; a store the loader refuses raises `SpecError` with every issue, a file that does not open the operating system's error, and a file that is not UTF-8 or a schema that is not JSON a ValueError."""
    document = _load_document(
        load_arguments(runes_dir, registry_path, schema_dir, glyphs_path, omissions_path, runes)
    )
    return resolved_spec(document["spec"], document["kern"], document["extras"])


def load_default_spec() -> ResolvedSpec:
    """Load the rune files, the registry and the schemas this checkout holds. When the alphabet switch (`ams_program.RUNES_ENV`) is set, the whole store loads and resolves first, so `against:` targets and the predicate classes resolve against every rune, and the result is narrowed to the runes the switch names."""
    return load_spec(
        DEFAULT_RUNES_DIR,
        DEFAULT_REGISTRY_PATH,
        DEFAULT_SCHEMA_DIR,
        runes=os.environ.get(ams_program.RUNES_ENV),
    )


def narrowed(spec: ResolvedSpec, names: Iterable[str]) -> ResolvedSpec:
    """Return `spec` holding only the runes `names` lists, in its own rune order, with its registry, predicate classes and every rune's resolved records as the whole store left them, as the loader's `--runes=` narrows a load. A ligature is kept only when it is named, and naming one is refused unless every component it names is named too, as is naming no rune or a rune the store does not hold, so the alphabet a build runs on is exactly the one named. The result carries `narrowed` (`model.ResolvedSpec.narrowed`) when it holds fewer runes than `spec`, or `spec` is already narrowed, so naming every rune of the store gives a spec the kern stage treats as the whole alphabet."""
    wanted = frozenset(names)
    if not wanted:
        raise SpecError(ams_program.RUNES_ENV, "", "names no runes")
    unknown = sorted(wanted - spec.runes.keys())
    if unknown:
        raise SpecError(
            ams_program.RUNES_ENV, "", f"names runes the store does not hold: {', '.join(unknown)}"
        )
    stranded = sorted(
        name for name in wanted if (sequence := spec.runes[name].sequence) and not set(sequence) <= wanted
    )
    if stranded:
        raise SpecError(
            ams_program.RUNES_ENV,
            "",
            f"names ligatures without every component they name: {', '.join(stranded)}",
        )
    runes = {name: rune for name, rune in spec.runes.items() if name in wanted}
    return replace(spec, runes=runes, narrowed=spec.narrowed or len(runes) < len(spec.runes))
