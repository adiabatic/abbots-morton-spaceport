"""Write the mini builds the sweep binary's runs in the tests are over, into `sweep-mini/` beside this file: `engine/test_sweep_boundary.py` runs the driver over their facts, `make_sweep_runs.py` writes the answers of real units over them, and `engine/test_shaper.py` reads their fonts.

Every file is kept once, gzipped with no timestamp, under `sweep-mini/store/`, named by the first sixteen hexadecimal digits of its SHA-256 and its kind, and `sweep-mini/manifest.json` names each by its hash. The builds are `engine/test_sweep_boundary.py`'s `mini` and `leaky` (`build_mini`, `build_leaky`), whose docstrings say what each font holds:

- `settlement_flags`: the settlement mode flags every unit takes (`kernel_exec.settlement_flags`);
- for each build, the spec's dump (`kernel_io.write_spec`), each font, and the facts the build binary writes for each font over the build's tables and, for `mini`, its kern assignment (`sweep_facts_exec.sweep_facts`; `leaky` has no kern lookup and its facts carry none);
- for each build, the list of texts `listed_texts` gives, which a targeted unit's list stands for, and the letters of each ligature rune;
- for `leaky`, the leak `_misordered` finds: its configuration, the glyph the row's input settles to before the ZWNJ and the glyph the misordered row gives it, the ligature's letters, and the texts that reach it;
- for `toy`, the toy alphabet of `engine/test_deep_sweep.py`, whose `default` table holds one `settle:bk1-la4` rule beside two that are not: its spec's dump, its alphabet and every settlement configuration's heads, over which the sweep package's tests hold the driver's targeted plan;
- for `mini`, the targeted mode's build directory (`heads`): each settlement configuration's windows head and head file, holding the head line's rules and certificates over the kernel's tables for the mini spec, with one rule of `default`'s given a guard certificate naming ss03, so a certificate is shaped under the configuration it names.

The perturbations the tests sweep (a minted name the font lacks, every exit anchor a pixel off, the kern assignment zeroed, without leading sides or absent, the cosmetic renames misspelled) are edits of the facts the tests make themselves; the three fonts `mini` holds beside its own are the perturbations a font makes.

Run it from the repository root, after a change to the mini fixture, the facts or the heads' format: `uv run python -m engine.fixtures.make_sweep_mini` builds both anew and writes the store and the manifest, dropping the files no manifest names. With `--check` it writes everything but the fonts over the checked-in fonts into a scratch directory and exits 1 naming each entry that differs, which `engine/test_sweep_boundary.py` runs; the fonts are the build binary's compile's output, whose bytes a recompile need not repeat.
"""

from __future__ import annotations

import argparse
import dataclasses
import gzip
import hashlib
import json
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

from engine.pipeline import conform, kernel_exec, kernel_io
from engine.pipeline import table as table_module
from engine.pipeline.table import DecisionTable
from engine.tools import sweep_facts_exec

OUT = Path(__file__).resolve().parent / "sweep-mini"
STORE = OUT / "store"
MANIFEST = OUT / "manifest.json"
STAMP = "sweep-mini"
# The `settle:bk1-la4` rule of `default`'s whose certificate is made a guard certificate naming this configuration.
GUARD_CONFIG = "ss03"


def store(directory: Path, data: bytes, kind: str) -> str:
    """Keep `data` in the store under `directory`, gzipped with no timestamp, and return its hash."""
    digest = hashlib.sha256(data).hexdigest()[:16]
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{digest}.{kind}.gz"
    if not path.is_file():
        path.write_bytes(gzip.compress(data, compresslevel=9, mtime=0))
    return digest


def unpack(directory: Path, digest: str, kind: str) -> bytes:
    return gzip.decompress((directory / f"{digest}.{kind}.gz").read_bytes())


def rules_head_line(config: str, decision: DecisionTable, stamp: str) -> str:
    """A configuration's head line holding the decision table's rules and certificates and no cell: what the targeted mode reads of a head."""
    head = {
        "inputs": stamp,
        "config": config,
        "rules": [table_module._rule_row(rule) for rule in decision.rules],
        "identity_guard_rules": 0,
        "cited_provenance": [],
        "deep_classes": [],
        "certificates": [list(tokens) for tokens in decision.certificates],
        "cells": [],
    }
    return f"# {table_module.WINDOWS_FORMAT}\t{json.dumps(head)}\n"


def facts(spec, tables: dict, font: Path, kern_classes: Path | None, scratch: Path) -> bytes:
    """The facts the build binary writes for `font` over `tables` and `kern_classes`."""
    from engine.test_kern_inventory import write_tables

    build = scratch / "tables"
    if not build.is_dir():
        write_tables(build, tables, STAMP)
    path = sweep_facts_exec.sweep_facts(
        scratch / "facts.json", font, spec, build, tuple(tables), STAMP, kern_classes
    )
    return path.read_bytes()


def targeted_tables(spec) -> dict[str, DecisionTable]:
    """Every settlement configuration's decision table over `spec`, built by the kernel, with the first `settle:bk1-la4` rule of `default`'s given a guard certificate naming `GUARD_CONFIG`."""
    tables = {
        config: kernel_exec.build_tables(spec, conform.features_for_config(config))[0]
        for config in conform.SETTLEMENT_CONFIGS
    }
    decision = tables["default"]
    at = next(
        index
        for index, rule in enumerate(decision.rules)
        if rule.backtrack is not None and rule.look4 is not None
    )
    certificates = list(decision.certificates)
    certificates[at] = ("#guard", GUARD_CONFIG, *certificates[at])
    tables["default"] = dataclasses.replace(decision, certificates=tuple(certificates))
    return tables


def entries(
    mini: SimpleNamespace, leaky: SimpleNamespace, fonts: dict[str, dict[str, Path]], store_dir: Path
) -> dict:
    """Every file of the manifest kept in the store under `store_dir`, the fonts `fonts` names among them, and the manifest that names them."""
    from engine.test_kern_inventory import write_head
    from engine.test_sweep_boundary import listed_texts

    manifest: dict = {"settlement_flags": kernel_exec.settlement_flags()}
    with tempfile.TemporaryDirectory(prefix="ams-sweep-mini-") as scratch:
        for name, build, kern_classes in (
            ("mini", mini, mini.kern_classes),
            ("leaky", leaky, None),
        ):
            spec_path = Path(scratch) / f"{name}-spec.json"
            kernel_io.write_spec(build.spec, spec_path)
            part: dict = {"spec": store(store_dir, spec_path.read_bytes(), "json"), "fonts": {}, "facts": {}}
            for variant, font in fonts[name].items():
                part["fonts"][variant] = store(store_dir, font.read_bytes(), "otf")
                written = facts(build.spec, build.tables, font, kern_classes, Path(scratch) / name)
                part["facts"][variant] = store(store_dir, written, "json")
            part["listed"] = listed_texts(build.spec)
            part["ligatures"] = [
                "".join(chr(build.spec.runes[member].codepoint) for member in rune.sequence)
                for rune in build.spec.runes.values()
                if rune.sequence
            ]
            manifest[name] = part
        leak = leaky.leak
        manifest["leaky"]["leak"] = {
            "config": leak.config,
            "settled": leak.settled,
            "leaked": leak.leaked,
            "ligature": leak.ligature,
            "texts": leak.texts,
        }
        heads = Path(scratch) / "heads"
        for config, decision in targeted_tables(mini.spec).items():
            write_head(heads, config, rules_head_line(config, decision, STAMP), STAMP)
        manifest["mini"]["heads"] = {
            path.relative_to(heads).as_posix(): store(store_dir, path.read_bytes(), "bin")
            for path in sorted(heads.rglob("*"))
            if path.is_file()
        }
        manifest["toy"] = toy_entry(Path(scratch), store_dir)
    return manifest


def toy_entry(scratch: Path, store_dir: Path) -> dict:
    """The toy alphabet of `engine/test_deep_sweep.py` (`toy_spec`, `toy_tables`) for the targeted plan's test: its spec's dump, its alphabet, and every settlement configuration's heads, `default`'s holding one `settle:bk1-la4` rule beside two that are not."""
    from engine.test_deep_sweep import toy_spec, toy_tables
    from engine.test_kern_inventory import write_head

    spec = toy_spec()
    spec_path = scratch / "toy-spec.json"
    kernel_io.write_spec(spec, spec_path)
    heads = scratch / "toy-heads"
    for config, decision in toy_tables().items():
        write_head(heads, config, rules_head_line(config, decision, STAMP), STAMP)
    return {
        "spec": store(store_dir, spec_path.read_bytes(), "json"),
        "alphabet": [ord(symbol) for symbol in conform.spec_alphabet(spec)],
        "heads": {
            path.relative_to(heads).as_posix(): store(store_dir, path.read_bytes(), "bin")
            for path in sorted(heads.rglob("*"))
            if path.is_file()
        },
    }


def font_paths(mini: SimpleNamespace, leaky: SimpleNamespace) -> dict[str, dict[str, Path]]:
    """Each build's fonts by the names the manifest gives them."""
    return {
        "mini": {
            "built": mini.font,
            "doubled": mini.doubled,
            "swapped": mini.swapped,
            "uncosmetic": mini.uncosmetic,
        },
        "leaky": {
            "built": leaky.font,
            "misordered": leaky.misordered,
            "unlocked": leaky.unlocked,
            "misordered_unlocked": leaky.misordered_unlocked,
            "misordered_unlocked_whole": leaky.misordered_unlocked_whole,
        },
    }


def checked_in_fonts(manifest: dict, directory: Path) -> dict[str, dict[str, Path]]:
    """The fonts the checked-in manifest names, unpacked into `directory`."""
    fonts: dict[str, dict[str, Path]] = {}
    for name in ("mini", "leaky"):
        fonts[name] = {}
        for variant, digest in manifest[name]["fonts"].items():
            path = directory / f"{name}-{variant}.otf"
            path.write_bytes(unpack(STORE, digest, "otf"))
            fonts[name][variant] = path
    return fonts


def builds(scratch: Path) -> tuple[SimpleNamespace, SimpleNamespace]:
    from engine.test_sweep_boundary import build_leaky, build_mini

    return build_mini(scratch / "mini"), build_leaky(scratch / "leaky")


def unpacked_heads(heads: dict[str, str], directory: Path) -> dict[str, object]:
    """What a build's heads hold whatever `zlib` packed them, from the store under `directory`: a head file's text, and a head without the size and the digest it records of its head file, which are held to that file here. Two versions of `zlib` pack one text into different bytes."""
    held: dict[str, object] = {}
    for name, digest in heads.items():
        data = unpack(directory, digest, "bin")
        if name.endswith(".gz"):
            held[name] = gzip.decompress(data).decode()
            continue
        head = json.loads(data)
        file = head["stamps"]["head_file"]
        packed = unpack(directory, heads[file["name"]], "bin")
        stated = (file.pop("size"), file.pop("sha256"))
        held[name] = (
            head if stated == (len(packed), hashlib.sha256(packed).hexdigest()) else "misstates its head file"
        )
    return held


def check(mini: SimpleNamespace, leaky: SimpleNamespace) -> list[str]:
    """The manifest's entries that `entries` writes otherwise over the checked-in fonts, each named by its path in the manifest. The heads are compared unpacked (`unpacked_heads`)."""
    recorded = json.loads(MANIFEST.read_text())
    with tempfile.TemporaryDirectory(prefix="ams-sweep-mini-check-") as scratch:
        fonts = checked_in_fonts(recorded, Path(scratch))
        written = entries(mini, leaky, fonts, Path(scratch) / "store")
        for manifest, directory in ((recorded, STORE), (written, Path(scratch) / "store")):
            for name in ("mini", "toy"):
                manifest[name]["heads"] = unpacked_heads(manifest[name]["heads"], directory)
    differing: list[str] = []

    def walk(left, right, path: str) -> None:
        if isinstance(left, dict) and isinstance(right, dict):
            for key in sorted(set(left) | set(right)):
                walk(left.get(key), right.get(key), f"{path}/{key}")
        elif left != right:
            differing.append(path)

    walk(recorded, written, "")
    return differing


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="write into a scratch directory and compare")
    args = parser.parse_args(argv)
    with tempfile.TemporaryDirectory(prefix="ams-sweep-mini-build-") as scratch:
        mini, leaky = builds(Path(scratch))
        if args.check:
            differing = check(mini, leaky)
            for path in differing:
                print(f"{path} differs from what {Path(__file__).name} writes", file=sys.stderr)
            return 1 if differing else 0
        manifest = entries(mini, leaky, font_paths(mini, leaky), STORE)
    MANIFEST.write_text(json.dumps(manifest, indent=2) + "\n")
    named = {
        f"{digest}.{kind}.gz"
        for name in ("mini", "leaky")
        for kind, digests in (
            ("json", [manifest[name]["spec"], *manifest[name]["facts"].values()]),
            ("otf", manifest[name]["fonts"].values()),
        )
        for digest in digests
    } | {f"{digest}.bin.gz" for name in ("mini", "toy") for digest in manifest[name]["heads"].values()}
    named.add(f"{manifest['toy']['spec']}.json.gz")
    for path in STORE.glob("*.gz"):
        if path.name not in named:
            path.unlink()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
