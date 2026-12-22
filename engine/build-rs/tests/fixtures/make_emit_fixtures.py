"""Write the emission's command-line fixtures and their goldens (`engine/build-rs/tests/emit.rs`), the goldens from the Python emitters, so the expected texts are what `emit_gsub` and `emit_gpos` write over the same inputs, not only what the crate writes. The build emits through the crate; the Python emitters stay for the scratch build (`engine/tools/scratch_build.py`), the review app's kern splice (`kern_routes`) and Junior's namer dot (`build_family`), and the golden writing, with `engine/test_emit_fixtures.py`, which holds the goldens to it, goes with them.

The fixtures (`FIXTURES`), each a spec dump, the request's fields the dump leaves out (`extras.json`, as `glyph_chain_exec.request_document` writes them) and its configurations' tables (`head-<config>.txt`, the head file's line unpacked, and `joins-<config>.tsv`):

- `letters`: the dump and the extras of `glyph-chain/letters/`, the extras under `emit/letters/` without ·It's kern record and the `stops` group's, which reach ·Tea's coverage-only entry (the command-line test's `KernPlanError` case keeps them), and its tables under the six settlement configurations, built with ·Tea's `policy.order` `(full, half)` as that fixture's own tables were.
- `marked`: `glyph-chain/marked/`'s inputs as they are, under `default`.
- `narrowed`: under `emit/narrowed/`, the rune files narrowed to `NARROWED_RUNES`' dump, extras with no kern record and no kern glyph, and its tables under the six configurations, of which `NARROWED_CONFIGS` are kept: `ss04`'s holds a marker tag, `qsLow@ss03`. Each kept head leaves out the certificates and imports, which neither emitter reads, and keeps the rules `kept_rule` keeps, with their buckets. The alphabet forms ·See+Utter under a guard whose blocking followers make a class, and its rules carry joint rows and lookahead slots past the first.
- `every-set`: under `emit/every-set/`, the rune files narrowed to `EVERY_SET_RUNES`' dump, extras as `narrowed`'s, and the one table that covers every combination of the sets, whose rules ship in place of the configurations' (`emit_gsub.EverySet`), its head without the certificates. The alphabet holds every letter a set changes, ·Tea, ·It and ·Owe, and ·Tea's ligature with ·Oy. `engine/test_every_set_emission.py` compiles it and shapes it under every combination.

The goldens (`goldens`), under `golden/emit/<fixture>/` beside `fixtures/`: the texts `emit.rs` names but `behavior_classes.json`, and each configuration's context, written by the Python emitters over the crate's glyph chain (`glyph_chain_exec.run`) with the request the command-line test writes (`python_texts`: the GSUB text, the `curs` and kern texts, the plan as `readback_exec.plan_text` writes it from the Python objects, and the shipped order and contexts as the test fixtures write them, `fixtures.emitted_order_tsv` and `fixtures.emitted_context_tsv`), and `golden/emit/units/hand.fea`, the feature text `hand_fea` writes over hand-made tables of the pipeline's mini fixture, which `emit_gsub.rs`'s unit tests hold the crate to. `behavior_classes.json` has no Python writer, so its goldens are the crate's own, rewritten as `emit.rs`'s module docs say, and this writer leaves them as they are.

Run it from the repository root: `uv run python engine/build-rs/tests/fixtures/make_emit_fixtures.py` writes the goldens over the checked-in inputs, `behavior_classes.json` left as it is; `--tables` first builds every fixture's tables again through the kernel (`table_build_exec.build_tables`) from its checked-in dump; `--narrowed-dump` first writes `narrowed`'s dump and extras again from the rune files as they stand; `--every-set KERNEL` first writes `every-set`'s dump, extras and table again from the rune files, the table through the `ams-kernel` binary KERNEL, which must take `build-tables --every-set`, and `--tables` leaves that table as it is. `engine/test_emit_fixtures.py` holds the checked-in goldens to what `goldens` and `hand_fea` write over the checked-in inputs.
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
import sys
import tempfile
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
sys.path.insert(0, str(ROOT))

from engine.pipeline import (
    conform,
    emit_gpos,
    emit_gsub,
    fixtures,
    glyph_chain_exec,
    readback_exec,
    table_build_exec,
)
from engine.pipeline import kernel_io, spec_load
from engine.pipeline import table as table_module  # noqa: E402
from engine.pipeline.model import (
    CellId,
    GlyphRecord,
    KernBlock,
    KernGlyph,
    KernGroup,
    ResolvedSpec,
)  # noqa: E402
from engine.pipeline.settle import cell_label  # noqa: E402
from engine.pipeline.table import DecisionTable, Rule  # noqa: E402

GOLDEN = HERE.parent / "golden" / "emit"
MINI_DUMP = HERE / "mini-spec.json"
# The namer dot's mid-word glyphs every fixture's request names.
MIDWORD = ("a", "A", "eacute", "one")
NARROWED_RUNES = "qsExam,qsIt,qsLow,qsSee,qsUtter,qsSee_qsUtter"
NARROWED_CONFIGS = ("default", "ss04", "ss03+ss05")
EVERY_SET_RUNES = "qsTea,qsIt,qsOwe,qsAh,qsOy,qsTea_qsOy"
# Each emitted text the Python emitters write, with the file the command-line test writes it to: every one `emit.rs` names but `behavior_classes.json`, the crate's alone.
FILES = {
    "substitution": "substitution.fea",
    "cursive": "cursive.fea",
    "kern": "kern.fea",
    "emitted_order": "emitted-order.tsv",
    "plan": "plan.json",
}
BEHAVIOR_CLASSES = "behavior_classes.json"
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
        HERE / "glyph-chain" / "letters" / "spec.json",
        HERE / "emit" / "letters" / "extras.json",
        HERE / "emit" / "letters",
        conform.SETTLEMENT_CONFIGS,
        "emit-cli",
    ),
    Fixture(
        "marked",
        HERE / "glyph-chain" / "marked" / "spec.json",
        HERE / "glyph-chain" / "marked" / "extras.json",
        HERE / "glyph-chain" / "marked",
        ("default",),
        "glyph-chain-cli",
    ),
    Fixture(
        "narrowed",
        HERE / "emit" / "narrowed" / "spec.json",
        HERE / "emit" / "narrowed" / "extras.json",
        HERE / "emit" / "narrowed",
        NARROWED_CONFIGS,
        "emit-cli",
    ),
    Fixture(
        "every-set",
        HERE / "emit" / "every-set" / "spec.json",
        HERE / "emit" / "every-set" / "extras.json",
        HERE / "emit" / "every-set",
        (emit_gsub.EVERY_SET,),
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


def read_tables(build: Path, configs: tuple[str, ...]) -> dict[str, tuple]:
    """Each configuration's decision table, read through its windows head (`table.read_windows_head`), and its join table, as `table_build_exec.build_tables` hands them to the emitters."""
    return {
        config: (
            table_module.read_windows_head(build, config)[1],
            table_module.read_join_tsv(build / f"joins-{config}.tsv"),
        )
        for config in configs
    }


def shipping(tables: dict[str, tuple]) -> dict[str, tuple] | emit_gsub.EverySet:
    """What the emitters ship of `tables`: the table `every-set` when it is the one there, and otherwise the fold of the configurations' tables."""
    if tuple(tables) == (emit_gsub.EVERY_SET,):
        return emit_gsub.EverySet(tables[emit_gsub.EVERY_SET][0])
    return tables


def python_texts(
    spec: ResolvedSpec, tables: dict[str, tuple], chain: glyph_chain_exec.GlyphChain
) -> dict[str, str]:
    """The Python emitters' texts over `tables` and the chain's records, by the file each golden is: the GSUB text, the `curs` and kern texts, the shipped order, the plan, and each configuration's context. Raises `SystemExit` naming the refusal when the emitters refuse."""
    groups = chain.glyphs
    cells = groups["cells"]
    try:
        kern_plan = emit_gpos.kern_plan(fixtures.kern_resolution(spec, chain), cells)
        gsub = emit_gsub.emit_gsub(
            spec,
            shipping(tables),
            glyphs={**cells, **groups["bare"], **groups["variation"]},
            ss10_copies=chain.ss10_copies,
            cosmetic_substitutions=chain.cosmetic_substitutions,
            namer_midword=MIDWORD,
        )
    except (emit_gsub.EmitError, emit_gpos.KernPlanError) as error:
        raise SystemExit(f"the Python emitters refuse it: {type(error).__name__}: {error}") from None
    curs_glyphs = {**cells, **groups["bare"], **groups["copies"], **groups["cosmetic"]}
    cursive = emit_gpos.cursive_registrations(curs_glyphs, spec=spec)
    texts = {
        FILES["substitution"]: gsub.fea_text,
        FILES["cursive"]: emit_gpos.emit_curs(curs_glyphs, spec=spec),
        FILES["kern"]: emit_gpos.emit_kern(kern_plan),
        FILES["emitted_order"]: fixtures.emitted_order_tsv(spec, shipping(tables)),
        FILES["plan"]: readback_exec.plan_text(gsub, cursive, kern_plan),
    }
    texts.update(
        {
            f"context-{config}.tsv": fixtures.emitted_context_tsv(spec, config, decision)
            for config, (decision, _joins) in tables.items()
        }
    )
    return texts


def goldens(fixture: Fixture, scratch: Path) -> dict[str, str]:
    """The fixture's golden files the Python emitters write, by name: their texts and each configuration's context, over the crate's glyph chain on the request the command-line test writes."""
    build = scratch / fixture.name
    stage(fixture, build)
    spec = spec_of(fixture)
    request = glyph_chain_exec.request_document(
        spec, build, fixture.configs, fixture.stamp, namer_dots=glyph_chain_exec.namer_dot_glyphs(), allow=()
    )
    extras = json.loads(fixture.extras.read_text())
    request.update({key: extras[key] for key in EXTRAS_KEYS})
    chain = glyph_chain_exec.run(spec, request).chain
    try:
        return python_texts(spec, read_tables(build, fixture.configs), chain)
    except SystemExit as error:
        raise SystemExit(f"{fixture.name}: {error}") from None


# The hand-made tables `hand_fea` emits over, `engine/test_emit.py`'s fixture rules over the pipeline's mini fixture: the settled cells whose glyphs the rules name, and the rules of one configuration.
HAND_CELLS = (
    CellId("qsIt", "sole", None, None, ()),
    CellId("qsIt", "sole", None, "baseline", ()),
    CellId("qsIt", "sole", "x-height", "baseline", ()),
    CellId("qsTea", "full", None, None, ()),
    CellId("qsTea", "half", None, "x-height", ()),
    CellId("qsMay", "loop", None, "x-height", ()),
    CellId("qsMay", "loop", "baseline", "x-height", ()),
    CellId("qsOy", "sole", None, None, ()),
    CellId("qsTea_qsOy", "sole", None, "baseline", ()),
    CellId("qsTea", "full", None, None, ("locked",)),
    CellId("qsPea", "full", "y6", None, ()),
)


def hand_fea() -> str:
    """The Python emitter's feature text over the hand-made tables: four rules of one configuration (two with a lookahead, one of them with a boundary class, a joint backtrack rule and a marker copy's rule) over the mini fixture's cells, named by their labels, with no ss10 copy and no mid-word glyph."""
    spec = kernel_io.spec_of(MINI_DUMP.read_text())
    glyphs = {cell: GlyphRecord(name=cell_label(spec, cell), bitmap=("#",)) for cell in HAND_CELLS}
    it_ex = cell_label(spec, HAND_CELLS[1])
    may_en = cell_label(spec, HAND_CELLS[6])
    tea_half = cell_label(spec, HAND_CELLS[4])
    rules = (
        Rule("qsIt", None, ("qsMay",), ("uni200C", "space"), None, None, it_ex, ("p1",), False),
        Rule("qsIt", None, ("qsMay",), None, None, None, it_ex, ("p1",), False),
        Rule("qsMay", (it_ex,), None, None, None, None, may_en, ("p2",), True),
        Rule("qsTea.ss03", (may_en,), None, None, None, None, tea_half, ("p3",), False),
    )
    table = DecisionTable(config="default", rules=rules)
    return emit_gsub.emit_gsub(spec, {"default": table}, glyphs=glyphs).fea_text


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


def every_set_table(fixture: Fixture, kernel: Path, scratch: Path) -> None:
    """Write `every-set`'s head and join table from its dump through the `ams-kernel` binary `kernel`, the head without the certificates and imports, which neither emitter reads."""
    build = scratch / "tables-every-set"
    subprocess.run(
        [
            str(kernel),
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
    with (build / f"windows-{emit_gsub.EVERY_SET}.tsv").open() as windows:
        marker, payload = windows.readline().rstrip("\n").split("\t", 1)
    head = json.loads(payload)
    for key in ("certificates", "imports"):
        head.pop(key, None)
    line = f"{marker}\t{json.dumps(head, separators=(',', ':'))}\n"
    (fixture.tables / f"head-{emit_gsub.EVERY_SET}.txt").write_text(line)
    joins = f"joins-{emit_gsub.EVERY_SET}.tsv"
    shutil.copyfile(build / joins, fixture.tables / joins)


def letters_extras() -> None:
    """Write `letters`' extras: the glyph chain's fixture's, without ·It's kern record and the `stops` group's."""
    extras = json.loads((HERE / "glyph-chain" / "letters" / "extras.json").read_text())
    extras["kern"]["runes"]["qsIt"]["records"] = []
    extras["kern"]["kern_groups"]["stops"]["kern"]["records"] = []
    (HERE / "emit" / "letters" / "extras.json").write_text(json.dumps(extras, indent=1) + "\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Write the emission's command-line fixtures and goldens.")
    parser.add_argument("--tables", action="store_true", help="build every fixture's tables again first")
    parser.add_argument(
        "--narrowed-dump", action="store_true", help="write the narrowed fixture's dump again first"
    )
    parser.add_argument(
        "--every-set",
        type=Path,
        metavar="KERNEL",
        help="write the every-set fixture's dump and table again first, the table through this ams-kernel binary",
    )
    args = parser.parse_args(argv)
    by_name = {fixture.name: fixture for fixture in FIXTURES}
    if args.narrowed_dump:
        narrowed_dump(by_name["narrowed"])
    letters_extras()
    with tempfile.TemporaryDirectory() as scratch:
        if args.every_set:
            narrowed_dump(by_name["every-set"], EVERY_SET_RUNES)
            every_set_table(by_name["every-set"], args.every_set.resolve(), Path(scratch))
        if args.tables:
            for name in ("letters", "narrowed"):
                build_tables(by_name[name], Path(scratch))
        for fixture in FIXTURES:
            directory = GOLDEN / fixture.name
            directory.mkdir(parents=True, exist_ok=True)
            written = goldens(fixture, Path(scratch))
            for path in directory.iterdir():
                if path.name not in written and path.name != BEHAVIOR_CLASSES:
                    path.unlink()
            for name, text in written.items():
                (directory / name).write_text(text)
    (GOLDEN / "units").mkdir(parents=True, exist_ok=True)
    (GOLDEN / "units" / "hand.fea").write_text(hand_fea())
    return 0


if __name__ == "__main__":
    sys.exit(main())
