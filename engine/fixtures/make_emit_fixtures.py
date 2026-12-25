"""Write the inputs of the emission's whole runs (`engine/build-blood/emit_build_tests.blood`), which `engine/test_every_set_emission.py` compiles a font from too, into the build package's fixtures, `engine/build-blood/fixtures/`, which the paths below are relative to. The texts the program emits over them are the goldens under `emit/golden/`, which this writer leaves alone.

The fixtures (`FIXTURES`), each a spec dump, the request's fields the dump leaves out (`extras.json`, as `glyph_chain_exec.request_document` writes them) and its configurations' tables (`head-<config>.txt`, the head file's line unpacked, and `joins-<config>.tsv`):

- `letters`: the dump and the extras of `glyph-chain/letters/`, the extras under `emit/letters/` without ·It's kern record and the `stops` group's, which reach ·Tea's coverage-only entry (the tests' refusal of that entry keeps them), and its tables under the six settlement configurations, built with ·Tea's `policy.order` `(full, half)` as that fixture's own tables were.
- `marked`: `glyph-chain/marked/`'s inputs as they are, under `default`.
- `narrowed`: under `emit/narrowed/`, the rune files narrowed to `NARROWED_RUNES`' dump, extras with no kern record and no kern glyph, and its tables under the six configurations, of which `NARROWED_CONFIGS` are kept: `ss04`'s holds a marker tag, `qsLow@ss03`. Each kept head leaves out the certificates and imports, which the emission does not read, and keeps the rules `kept_rule` keeps, with their buckets. The alphabet forms ·See+Utter under a guard whose blocking followers make a class, and its rules carry joint rows and lookahead slots past the first.
- `every-set`: under `emit/every-set/`, the rune files narrowed to `EVERY_SET_RUNES`' dump, extras as `narrowed`'s, and the one table that covers every combination of the sets, whose rules ship in place of the configurations', its head without the certificates. The alphabet holds every letter a set changes, ·Tea, ·It and ·Owe, and ·Tea's ligature with ·Oy. `engine/test_every_set_emission.py` compiles it and shapes it under every combination.

Run it from the repository root: `uv run python -m engine.fixtures.make_emit_fixtures` writes `letters`' extras again; `--tables` also builds `letters`' and `narrowed`'s tables again through the kernel (`table_build_exec.build_tables`) from their checked-in dumps; `--narrowed-dump` first writes `narrowed`'s dump and extras again from the rune files as they stand; and `--every-set` writes `every-set`'s dump, extras and table again from the rune files. A run that changes an input can change the goldens too: write them next with `uv run python -m engine.tools.goldens emit`, and read every changed line against the change.

`engine/test_fixture_writers.py` holds `letters`' extras and every fixture's tables to what this writes; it leaves out the dumps and extras of `narrowed` and `every-set`, which follow the rune files, so a glyph edit makes them differ from the files here.
"""

from __future__ import annotations

import argparse
import dataclasses
import gzip
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from engine.pipeline import (
    conform,
    every_set,
    glyph_chain_exec,
    kernel_exec,
    kernel_io,
    spec_load,
    table_build_exec,
)
from engine.pipeline.model import KernBlock, KernGlyph, KernGroup, ResolvedSpec

FIXTURES_ROOT = Path(__file__).resolve().parents[1] / "build-blood" / "fixtures"

NARROWED_RUNES = "qsExam,qsIt,qsLow,qsSee,qsUtter,qsSee_qsUtter"
NARROWED_CONFIGS = ("default", "ss04", "ss03+ss05")
EVERY_SET_RUNES = "qsTea,qsIt,qsOwe,qsAh,qsOy,qsTea_qsOy"
EXTRAS_KEYS = ("kern", "cosmetic", "variation_sequences", "namer_dots", "allow")


@dataclasses.dataclass(frozen=True)
class Fixture:
    """One fixture: its name, its dump, its extras, the directory holding its tables, the tables' names, a configuration each or `every-set` alone, and the stamp its heads carry."""

    name: str
    dump: Path
    extras: Path
    tables: Path
    configs: tuple[str, ...]
    stamp: str


FIXTURES = (
    Fixture(
        "letters",
        FIXTURES_ROOT / "glyph-chain" / "letters" / "spec.json",
        FIXTURES_ROOT / "emit" / "letters" / "extras.json",
        FIXTURES_ROOT / "emit" / "letters",
        conform.SETTLEMENT_CONFIGS,
        "emit-cli",
    ),
    Fixture(
        "marked",
        FIXTURES_ROOT / "glyph-chain" / "marked" / "spec.json",
        FIXTURES_ROOT / "glyph-chain" / "marked" / "extras.json",
        FIXTURES_ROOT / "glyph-chain" / "marked",
        ("default",),
        "glyph-chain-cli",
    ),
    Fixture(
        "narrowed",
        FIXTURES_ROOT / "emit" / "narrowed" / "spec.json",
        FIXTURES_ROOT / "emit" / "narrowed" / "extras.json",
        FIXTURES_ROOT / "emit" / "narrowed",
        NARROWED_CONFIGS,
        "emit-cli",
    ),
    Fixture(
        "every-set",
        FIXTURES_ROOT / "emit" / "every-set" / "spec.json",
        FIXTURES_ROOT / "emit" / "every-set" / "extras.json",
        FIXTURES_ROOT / "emit" / "every-set",
        (every_set.TABLE,),
        "emit-cli",
    ),
)


def spec_of(fixture: Fixture) -> ResolvedSpec:
    """The fixture's spec: its dump read back, with the kern records its extras hold, which the dump leaves out and the kern stage's resolution is decoded against."""
    spec = kernel_io.spec_of(fixture.dump.read_text())
    kern = json.loads(fixture.extras.read_text())["kern"]
    runes = {
        name: dataclasses.replace(rune, kern=kernel_io._decode(KernBlock, kern["runes"][name]))
        for name, rune in spec.runes.items()
    }
    return dataclasses.replace(
        spec,
        runes=runes,
        kern_glyphs={
            name: kernel_io._decode(KernGlyph, glyph) for name, glyph in kern["kern_glyphs"].items()
        },
        kern_groups={
            name: kernel_io._decode(KernGroup, group) for name, group in kern["kern_groups"].items()
        },
        narrowed=kern["narrowed"],
    )


def stage(fixture: Fixture, directory: Path) -> None:
    """Write the fixture's tables under `directory` as a build leaves them: each head file gzipped around its line, its windows head stamped over it, and its join table."""
    directory.mkdir(parents=True, exist_ok=True)
    for config in fixture.configs:
        packed = gzip.compress((fixture.tables / f"head-{config}.txt").read_bytes(), mtime=0)
        head_file = f"windows-{config}.head.json.gz"
        (directory / head_file).write_bytes(packed)
        output = f"windows-{config}.tsv.gz"
        head = {
            "format": "ams-row-delta-head/1",
            "output": output,
            "generation": 1,
            "content": 0,
            "stamps": {
                "inputs": fixture.stamp,
                "head_file": {
                    "name": head_file,
                    "size": len(packed),
                    "sha256": hashlib.sha256(packed).hexdigest(),
                },
            },
            "base": {"name": f"{output}.1.base", "size": 0, "sha256": "unread", "rows": 0, "rows_bytes": 0},
            "segments": [],
            "merge": "key",
        }
        (directory / f"{output}.head").write_text(json.dumps(head))
        shutil.copyfile(fixture.tables / f"joins-{config}.tsv", directory / f"joins-{config}.tsv")


def kept_rule(index: int, rule: list[Any]) -> bool:
    """Whether a `narrowed` head keeps a rule: one that names a marker tag, one with a lookahead slot past the first, and every fifth."""
    tagged = any("@" in member for slot in rule[1:6] if slot for member in slot)
    return tagged or any(slot is not None for slot in rule[3:6]) or index % 5 == 0


def build_tables(fixture: Fixture, scratch: Path) -> None:
    """Build the fixture's tables again through the kernel and write its heads and join tables."""
    spec = kernel_io.spec_of(fixture.dump.read_text())
    if fixture.name == "letters":
        tea = spec.runes["qsTea"]
        policy = dataclasses.replace(tea.policy, order=("full", "half"))
        spec = dataclasses.replace(
            spec, runes={**spec.runes, "qsTea": dataclasses.replace(tea, policy=policy)}
        )
    build = scratch / f"tables-{fixture.name}"
    table_build_exec.build_tables(spec, build, inputs=fixture.stamp)
    for config in fixture.configs:
        line = gzip.decompress((build / f"windows-{config}.head.json.gz").read_bytes()).decode()
        if fixture.name == "narrowed":
            marker, payload = line.rstrip("\n").split("\t", 1)
            head = json.loads(payload)
            for key in ("certificates", "imports"):
                head.pop(key, None)
            kept = [index for index, rule in enumerate(head["rules"]) if kept_rule(index, rule)]
            head["rules"] = [head["rules"][index] for index in kept]
            head["buckets"] = [head["buckets"][index] for index in kept]
            line = f"{marker}\t{json.dumps(head, separators=(',', ':'))}\n"
        (fixture.tables / f"head-{config}.txt").write_text(line)
        shutil.copyfile(build / f"joins-{config}.tsv", fixture.tables / f"joins-{config}.tsv")


def narrowed_dump(fixture: Fixture, runes_wanted: str = NARROWED_RUNES) -> None:
    """Write the fixture's dump and extras from the rune files narrowed to `runes_wanted`, with no kern record, no kern glyph and no allowed contact: the other fixtures kern."""
    os.environ[spec_load.RUNES_ENV] = runes_wanted
    spec = spec_load.load_default_spec()
    runes = {name: dataclasses.replace(rune, kern=KernBlock()) for name, rune in spec.runes.items()}
    spec = dataclasses.replace(spec, runes=runes, kern_glyphs={}, kern_groups={})
    fixture.tables.mkdir(parents=True, exist_ok=True)
    kernel_io.write_spec(spec, fixture.dump)
    request = glyph_chain_exec.request_document(
        spec,
        fixture.tables,
        ("default",),
        fixture.stamp,
        namer_dots=glyph_chain_exec.namer_dot_glyphs(),
        allow=(),
    )
    fixture.extras.write_text(json.dumps({key: request[key] for key in EXTRAS_KEYS}, indent=1) + "\n")


def every_set_table(fixture: Fixture, scratch: Path) -> None:
    """Write `every-set`'s head and join table from its dump through the kernel, the head without the certificates and imports, which the emission does not read."""
    kernel_exec.ensure_built()
    build = scratch / "tables-every-set"
    subprocess.run(
        [
            str(kernel_exec.BINARY),
            "build-tables",
            str(fixture.dump),
            str(build),
            "--configs=default",
            f"--inputs={fixture.stamp}",
            "--every-set",
        ],
        check=True,
        stdout=subprocess.DEVNULL,
    )
    with (build / f"windows-{every_set.TABLE}.tsv").open() as windows:
        marker, payload = windows.readline().rstrip("\n").split("\t", 1)
    head = json.loads(payload)
    for key in ("certificates", "imports"):
        head.pop(key, None)
    line = f"{marker}\t{json.dumps(head, separators=(',', ':'))}\n"
    (fixture.tables / f"head-{every_set.TABLE}.txt").write_text(line)
    joins = f"joins-{every_set.TABLE}.tsv"
    shutil.copyfile(build / joins, fixture.tables / joins)


def letters_extras() -> str:
    """The text of `letters`' extras: the glyph chain's fixture's, without ·It's kern record and the `stops` group's."""
    extras = json.loads((FIXTURES_ROOT / "glyph-chain" / "letters" / "extras.json").read_text())
    extras["kern"]["runes"]["qsIt"]["records"] = []
    extras["kern"]["kern_groups"]["stops"]["kern"]["records"] = []
    return json.dumps(extras, indent=1) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Write the inputs of the emission's whole runs.")
    parser.add_argument(
        "--tables", action="store_true", help="build the letters and narrowed fixtures' tables again too"
    )
    parser.add_argument(
        "--narrowed-dump", action="store_true", help="write the narrowed fixture's dump again first"
    )
    parser.add_argument(
        "--every-set", action="store_true", help="write the every-set fixture's dump and table again too"
    )
    args = parser.parse_args(argv)
    by_name = {fixture.name: fixture for fixture in FIXTURES}
    if args.narrowed_dump:
        narrowed_dump(by_name["narrowed"])
    by_name["letters"].extras.write_text(letters_extras())
    with tempfile.TemporaryDirectory() as scratch:
        if args.every_set:
            narrowed_dump(by_name["every-set"], EVERY_SET_RUNES)
            every_set_table(by_name["every-set"], Path(scratch))
        if args.tables:
            for name in ("letters", "narrowed"):
                build_tables(by_name[name], Path(scratch))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
