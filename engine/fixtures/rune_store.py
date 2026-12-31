"""Lay a checkout's rune files for a hand-built spec (`lay`, or `checkout` for one laid once a process), for the tests that give the review's commands, which load the spec from a checkout (`engine/sweep-blood/rune_store.blood`), the spec a test build was settled over.

The commands read of a spec its runes' code points and ligature sequences, its boundary tokens, and the stylistic sets that give a rune a copy in the table for every combination (`marker_features` in `engine/kernel-blood/every_set.blood`). Each rune file holds those and one stance, which exits at the baseline, with a refusal of that exit gated on each of its sets, so the rune files spell as the spec does and settle nothing as it does.
"""

from __future__ import annotations

import hashlib
import shutil
import tempfile
from pathlib import Path

import yaml

from engine.pipeline.model import ResolvedSpec

REPO_ROOT = Path(__file__).resolve().parents[2]
SCHEMAS = REPO_ROOT / "engine" / "schema"
RECORD_KINDS = ("refuse", "prefer", "extend", "contract", "resolve")
# A Short drawing, the least a stance draws.
BITMAP = ["#"] * 6


def marker_sets(spec: ResolvedSpec) -> dict[str, list[str]]:
    """The sets that give each rune a copy, sorted, as `marker_features` reads them: the sets its unlocks name, and each set one of its policy records is gated on that no rune's unlock names."""
    unlocked = {
        unlock.feature
        for rune in spec.runes.values()
        for stance in rune.stances.values()
        for unlock in stance.surface.unlocks
    }
    found: dict[str, list[str]] = {}
    for name, rune in spec.runes.items():
        sets = {unlock.feature for stance in rune.stances.values() for unlock in stance.surface.unlocks}
        for kind in RECORD_KINDS:
            for record in getattr(rune.policy, kind):
                if record.when.feature is not None and record.when.feature not in unlocked:
                    sets.add(record.when.feature)
        if sets:
            found[name] = sorted(sets)
    return found


def _registry(spec: ResolvedSpec) -> dict:
    registry = spec.registry
    features = {}
    for tag, info in registry.features.items():
        entry: dict = {"kind": info.kind, "description": info.description or tag}
        if info.overlay is not None:
            entry["overlay"] = info.overlay
        features[tag] = entry
    families = {
        name: {"sequence": list(info.sequence)} if info.sequence else {"codepoint": info.codepoint}
        for name, info in registry.families.items()
    }
    return {
        "heights": dict(registry.heights),
        "boundary_tokens": {
            name: {"codepoint": token.codepoint, "splits_runs": token.splits_runs}
            for name, token in registry.boundary_tokens.items()
        },
        "features": features,
        "predicate_classes": {},
        "families": families,
    }


def _rune(name: str, codepoint: int | None, sequence: tuple[str, ...] | None, sets: list[str]) -> dict:
    rune: dict = {"rune": name}
    if sequence:
        rune["sequence"] = list(sequence)
    else:
        rune["codepoint"] = codepoint
    stance: dict = {"motion": "sole", "bitmap": BITMAP, "surface": {"exits": {"baseline": {"x": 1}}}}
    if sequence:
        # The ligature's own refusals stand for those it would take from its last letter.
        stance["outgoing"] = {"exception": "Its records are its own."}
    rune["ductus"] = {"sole": "a stroke"}
    rune["stances"] = {"sole": stance}
    if sets:
        rune["policy"] = {"refuse": [{"exit": "baseline", "when": {"feature": tag}} for tag in sets]}
    return rune


def _files(spec: ResolvedSpec) -> dict[str, str]:
    """The checkout's files for `spec` by their paths under its root, but the schemas."""
    sets = marker_sets(spec)
    files = {"glyph_data/script.yaml": yaml.safe_dump(_registry(spec), sort_keys=False)}
    for name, rune in spec.runes.items():
        files[f"glyph_data/runes/{name}.yaml"] = yaml.safe_dump(
            _rune(name, rune.codepoint, rune.sequence, sets.get(name, [])), sort_keys=False
        )
    return files


def lay(spec: ResolvedSpec, root: Path) -> Path:
    """Write under `root` a checkout's rune files and registry that spell as `spec` does, with the checkout's schemas beside them, and return `root`."""
    root = Path(root)
    (root / "glyph_data" / "runes").mkdir(parents=True)
    shutil.copytree(SCHEMAS, root / "engine" / "schema")
    for name, text in _files(spec).items():
        (root / name).write_text(text, encoding="utf-8")
    return root


_laid: list[tempfile.TemporaryDirectory] = []


def checkout(spec: ResolvedSpec) -> Path:
    """The checkout `lay` writes for `spec`, laid the first time this process asks for one that spells as it does, in a directory removed when the process ends."""
    if not _laid:
        _laid.append(tempfile.TemporaryDirectory(prefix="ams-rune-stores-"))
    digest = hashlib.sha256(repr(sorted(_files(spec).items())).encode()).hexdigest()[:16]
    root = Path(_laid[0].name) / digest
    return root if root.is_dir() else lay(spec, root)
