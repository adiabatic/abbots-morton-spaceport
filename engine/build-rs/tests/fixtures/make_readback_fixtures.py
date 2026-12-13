"""Write read-back's command-line fixtures and their goldens (`engine/build-rs/tests/readback.rs`): small compiled fonts, their plans, the cases over them, and, for each case, the summary Python's read-back (`readback.verify_font`) writes for it, so the expected reports are what the Python read-back writes over the same fonts and plans, not only what the crate wrote.

Every font, plan and glyph-facts sidecar is kept once, gzipped, under `fixtures/readback/store/`, named by its sha256; `cases.json` names each case's files by their hashes. The cases come from two places:

- Built here, through the emit and compile path `engine/test_readback.py` takes, over the pipeline's mini fixture under `default` and `ss03`: `full`, the mini fixture with two kern records and a variation sequence, compiled as `run_build` compiles the shipped font (`compile_font.load_font_sources`: the Latin features, the namer dot's mid-word glyphs, the variation glyphs) with Bold beside it, as `engine/test_readback.py`'s `full` fixture compiles it, whose settlement lookup is dispatched and which carries the foreign lookups; `undispatched`, the mini fixture narrowed to `UNDISPATCHED_ALPHABET`, whose settlement lookup holds its rules itself; and corruptions of them, each a font (`FONT_CORRUPTIONS`) or a plan (`PLAN_CORRUPTIONS`), with the coverage check's sidecars.
- Captured (`capture`): `engine/test_readback.py` and `engine/test_cosmetic.py` run under `readback_capture.py`, a pytest plugin beside this file that records every `verify_font` call; the calls `CAPTURED` names are kept, each a case named for its test. Together they cover the settlement dispatch's diagnostics, the GSUB budget's floor and ceiling, the boundary glyphs, the copies in formation and the cursive lookups, the undispatched lookup, the kern lookup, the foreign lookups, the variation glyphs and the cosmetic sets. `--capture <dir>` writes every call there instead, for a comparison over all of them.

A case the crate refuses names the phrase its refusal holds and whether Python's read-back raises on it; every other case has its goldens under `golden/readback/` beside `fixtures/`: `<case>.json`, the summary text, and, for a case that asks for the coverage check, `<case>.coverage`, its message as JSON, or `null`. The command-line test unpacks a case's files to `target/test-scratch/readback/<case>/` and names them there, relative to the crate's directory, so each golden names the font at that path.

Run it from the repository root: `uv run python engine/build-rs/tests/fixtures/make_readback_fixtures.py` builds and captures the fixtures again and writes everything (the fonts are fontTools' output, so they move with it); `--goldens` writes the goldens alone over the checked-in store. `engine/test_readback_fixtures.py` holds the checked-in goldens to what `goldens` writes.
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
from collections.abc import Callable
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
CRATE = HERE.parents[1]
ROOT = HERE.parents[3]
sys.path.insert(0, str(ROOT))

from engine.pipeline import (  # noqa: E402
    compile_font,
    conform,
    emit_gpos,
    emit_gsub,
    fixtures,
    geometry,
    glyph_facts,
    kern,
    kernel_exec,
    readback,
    run_build,
    spec_load,
)
from engine.pipeline.model import KernBlock, VariationSelector  # noqa: E402

FIXTURES = HERE / "readback"
STORE = FIXTURES / "store"
GOLDEN = HERE.parent / "golden" / "readback"
CASES = FIXTURES / "cases.json"
# Where the command-line test unpacks a case's files, relative to the crate's directory.
SCRATCH = "target/test-scratch/readback"
CONFIGS = ("default", "ss03")
UNDISPATCHED_ALPHABET = ("qsTea", "qsOy", "qsTea_qsOy")


def store(data: bytes, kind: str) -> str:
    """Keep `data` in the store, gzipped with no timestamp, and return its hash."""
    digest = hashlib.sha256(data).hexdigest()[:16]
    STORE.mkdir(parents=True, exist_ok=True)
    path = STORE / f"{digest}.{kind}.gz"
    if not path.exists():
        path.write_bytes(gzip.compress(data, compresslevel=9, mtime=0))
    return digest


def unpack(digest: str, kind: str) -> bytes:
    return gzip.decompress((STORE / f"{digest}.{kind}.gz").read_bytes())


def _kerned_spec(variation: bool):
    from engine.test_readback import KERN_RECORDS

    base = fixtures.mini_spec()
    runes = {
        name: (
            dataclasses.replace(rune, kern=KernBlock(records=KERN_RECORDS[name], inherits=rune.kern.inherits))
            if name in KERN_RECORDS
            else rune
        )
        for name, rune in base.runes.items()
    }
    spec = dataclasses.replace(base, runes=runes)
    if variation:
        registry = dataclasses.replace(
            base.registry,
            variation_sequences={0xFE01: VariationSelector(fonts=("senior",), runes={"qsTea": "half"})},
        )
        spec = dataclasses.replace(spec, registry=registry)
    return spec


def _drop_sidecars(directory: Path) -> None:
    """Remove the feature text and the layout base the compile writes beside the font, which read-back does not read."""
    for sidecar in (directory / "font.fea", directory / "font.layout-base.json"):
        sidecar.unlink(missing_ok=True)


def build_full(directory: Path) -> dict[str, Any]:
    """`engine/test_readback.py`'s `full` fixture, written under `directory`: Regular, Bold, the plan and the variation sequences."""
    from engine.tools import readback_parity

    spec = _kerned_spec(variation=True)
    tables: dict[str, tuple] = {
        config: kernel_exec.build_tables(spec, conform.features_for_config(config)) for config in CONFIGS
    }
    cell_glyphs = run_build.mint_cell_glyphs(spec, tables)
    bare, copies, ss10_copies = run_build.mint_raw_glyphs(spec)
    variation = fixtures.mint_variation_glyphs(spec, cell_glyphs)
    dots = run_build.namer_dot_glyphs()
    sources = compile_font.load_font_sources()
    eligible = {
        name: copy
        for name, copy in ss10_copies.items()
        if geometry.isolated_cell(spec, name).entry is None
        and geometry.isolated_cell(spec, name).exit is None
    }
    kern_plan = emit_gpos.kern_plan(kern.resolve(spec, tables, cell_glyphs, eligible), cell_glyphs)
    curs_glyphs = {**cell_glyphs, **bare, **copies}
    gsub_plan = emit_gsub.emit_gsub(
        spec,
        tables,
        glyphs={**cell_glyphs, **bare, **variation.glyphs},
        ss10_copies=ss10_copies,
        namer_midword=sources.midword_glyphs(),
    )
    directory.mkdir(parents=True, exist_ok=True)
    compile_font.build_font(
        {**curs_glyphs, **variation.glyphs, **dots},
        gsub_plan.fea_text + "\n" + emit_gpos.emit_gpos(curs_glyphs, spec=spec, kern=kern_plan),
        directory / "font.otf",
        sources=sources,
        variation_sequences=variation.sequences,
        bold_path=directory / "bold.otf",
    )
    _drop_sidecars(directory)
    cursive = emit_gpos.cursive_registrations(curs_glyphs, spec=spec)
    (directory / "plan.json").write_text(readback_parity.plan_text(gsub_plan, cursive, kern_plan))
    return {"variation": variation.sequences, "runes": list(spec.runes)}


def build_undispatched(directory: Path) -> None:
    """`engine/test_readback.py`'s `undispatched` fixture, written under `directory`: the font and the plan."""
    from engine.test_readback import _compiled
    from engine.tools import readback_parity

    directory.mkdir(parents=True, exist_ok=True)
    spec = spec_load.narrowed(fixtures.mini_spec(), UNDISPATCHED_ALPHABET)
    _font, plan, cursive, _copies = _compiled(spec, directory / "font.otf")
    _drop_sidecars(directory)
    (directory / "plan.json").write_text(readback_parity.plan_text(plan, cursive, None))


def _feature(font, table: str, tag: str):
    return next(record for record in font[table].table.FeatureList.FeatureRecord if record.FeatureTag == tag)


def _inner(subtable):
    return getattr(subtable, "ExtSubTable", subtable)


def _plan(directory: Path):
    from engine.pipeline import emit_exec

    return emit_exec.decode_plan((directory / "plan.json").read_text())


def _stage(font, plan, stage: str) -> int:
    return _feature(font, "GSUB", "calt").Feature.LookupListIndex[plan.gsub.calt_stages.index(stage)]


def _calt_unregistered(font, plan) -> None:
    calt = _feature(font, "GSUB", "calt").Feature
    del calt.LookupListIndex[plan.gsub.calt_stages.index("qs_settle")]
    calt.LookupCount = len(calt.LookupListIndex)


def _lookup_flag(font, plan) -> None:
    font["GSUB"].table.LookupList.Lookup[_stage(font, plan, "qs_settle")].LookupFlag = 8


def _zwnj_advance(font, _plan) -> None:
    font["hmtx"]["uni200C"] = (100, 0)


def _inked_zwnj(font, _plan) -> None:
    from fontTools.pens.t2CharStringPen import T2CharStringPen

    cff = font["CFF "].cff
    top = cff.topDictIndex[0]
    pen = T2CharStringPen(0, None)
    pen.moveTo((0, 0))
    pen.lineTo((50, 0))
    pen.lineTo((50, 100))
    pen.lineTo((0, 100))
    pen.closePath()
    top.CharStrings["uni200C"] = pen.getCharString(private=top.Private, globalSubrs=cff.GlobalSubrs)


def _reordered_settle(font, plan) -> None:
    """Swap two consecutive rules of one input glyph whose outcomes differ, the lookup rewritten one format-3 subtable a rule, as `test_a_corrupted_undispatched_lookup_is_reported` swaps them."""
    from engine.test_readback import _differing_neighbors, _rewrite_whole

    glyph, index, _outcome = _differing_neighbors(plan.gsub)

    def edit(sequences) -> None:
        rules = sequences[glyph]
        rules[index], rules[index + 1] = rules[index + 1], rules[index]

    _rewrite_whole(font, plan.gsub, edit)


def _permuted_calt(font, _plan) -> None:
    calt = _feature(font, "GSUB", "calt").Feature
    calt.LookupListIndex[0], calt.LookupListIndex[1] = calt.LookupListIndex[1], calt.LookupListIndex[0]


def _ss10_dropped(font, _plan) -> None:
    records = font["GSUB"].table.FeatureList.FeatureRecord
    at = next(index for index, record in enumerate(records) if record.FeatureTag == "ss10")
    del records[at]
    font["GSUB"].table.FeatureList.FeatureCount = len(records)
    for record in font["GSUB"].table.ScriptList.ScriptRecord:
        lang = record.Script.DefaultLangSys
        lang.FeatureIndex = [index - (index > at) for index in lang.FeatureIndex if index != at]
        lang.FeatureCount = len(lang.FeatureIndex)


def _cursive_moved(font, _plan) -> None:
    for lookup in font["GPOS"].table.LookupList.Lookup:
        for subtable in lookup.SubTable:
            subtable = _inner(subtable)
            if type(subtable).__name__ == "CursivePos":
                record = subtable.EntryExitRecord[0]
                anchor = record.ExitAnchor or record.EntryAnchor
                anchor.XCoordinate += 50
                return


def _cmap_copy(font, plan) -> None:
    copy = sorted(plan.gsub.ss10_input.values())[0]
    for table in font["cmap"].tables:
        if table.format in (4, 12):
            table.cmap[0xE6F0] = copy


def _glyph_swap(font, _plan) -> None:
    """Swap two glyphs' ids, every table following the names, so the font means what it meant."""
    order = list(font.getGlyphOrder())
    for tag in font.keys():
        font[tag]
    order[3], order[4] = order[4], order[3]
    top = font["CFF "].cff.topDictIndex[0]
    charstrings = dict(top.CharStrings.charStrings)
    font.setGlyphOrder(order)
    top.charset = order
    top.CharStrings.charStrings = {name: charstrings[name] for name in order}


def _settle_on_a_ligature(font, plan) -> None:
    """Point calt's settlement stage at the plain formation's ligature lookup, which Python's read-back cannot decompile as a settlement lookup."""
    calt = _feature(font, "GSUB", "calt").Feature
    stages = plan.gsub.calt_stages
    settle, formation = stages.index("qs_settle"), stages.index("qs_formation")
    calt.LookupListIndex[settle], calt.LookupListIndex[formation] = (
        calt.LookupListIndex[formation],
        calt.LookupListIndex[settle],
    )


def _retargeted_nested(font, plan) -> None:
    """Map the first input glyph of the settlement dispatch's first bucket to another outcome in the lookup its first rule names, as `test_retargeting_a_settlement_outcome` does."""
    from engine.pipeline import pack_gsub

    lookups = font["GSUB"].table.LookupList.Lookup
    buckets = pack_gsub.per_glyph_buckets(list(lookups), _stage(font, plan, "qs_settle"))
    glyph = sorted(buckets)[0]
    _followers, _nested, rules = buckets[glyph][0]
    inner = _inner(lookups[rules[0].records[0][1]].SubTable[0])
    inner.mapping[glyph] = "qsPea" if inner.mapping[glyph] != "qsPea" else "qsTea"


# Each font corruption: the case, the base directory, the corruption, and the phrase the crate's refusal holds when Python's read-back raises on the font.
FONT_CORRUPTIONS: tuple[tuple[str, str, Callable[[Any, Any], None], str | None], ...] = (
    ("undispatched-calt-unregistered", "undispatched", _calt_unregistered, None),
    ("undispatched-lookup-flag", "undispatched", _lookup_flag, None),
    ("undispatched-zwnj-advance", "undispatched", _zwnj_advance, None),
    ("undispatched-inked-zwnj", "undispatched", _inked_zwnj, None),
    ("undispatched-reordered-settle", "undispatched", _reordered_settle, None),
    ("undispatched-permuted-calt", "undispatched", _permuted_calt, None),
    ("undispatched-ss10-dropped", "undispatched", _ss10_dropped, None),
    ("undispatched-cursive-moved", "undispatched", _cursive_moved, None),
    ("undispatched-cmap-copy", "undispatched", _cmap_copy, None),
    ("undispatched-glyph-swap", "undispatched", _glyph_swap, None),
    (
        "undispatched-settle-on-a-ligature",
        "undispatched",
        _settle_on_a_ligature,
        "pack_gsub reads its LigatureSubst subtable as a chained-context subtable",
    ),
    ("full-retargeted", "full", _retargeted_nested, None),
)


def _plan_retargeted(plan):
    rules = list(plan.gsub.settle_rules)
    other = next(rule.outcome for rule in rules if rule.outcome != rules[0].outcome)
    rules[0] = dataclasses.replace(rules[0], outcome=other)
    return dataclasses.replace(plan, gsub=dataclasses.replace(plan.gsub, settle_rules=tuple(rules)))


def _plan_displaced(plan):
    displaced = {
        y: {glyph: ((-1, -1), (-1, -1)) for glyph in registrations}
        for y, registrations in plan.cursive.items()
    }
    return dataclasses.replace(plan, cursive=displaced)


PLAN_CORRUPTIONS = (
    ("undispatched-plan-retargeted", _plan_retargeted),
    ("undispatched-plan-displaced", _plan_displaced),
)


# The captured calls kept as cases: each test's node id, with the call's order among that test's calls when it makes more than one, and for a call the crate refuses, the phrase its refusal holds.
CAPTURED: tuple[tuple[str, int, str | None], ...] = (
    ("TestReadback::test_a_clean_build_verifies", 0, None),
    ("TestCorruptions::test_a_bucket_holding_its_rules_out_of_the_plans_order", 0, None),
    ("TestCorruptions::test_a_follower_the_plan_names_with_no_bucket", 0, None),
    ("TestCorruptions::test_an_outer_rule_that_is_not_a_dispatch[two lookahead slots]", 0, None),
    (
        "TestCorruptions::test_split_pieces_reassemble_only_into_the_rule_they_partition[overlapping-overlaps]",
        0,
        None,
    ),
    ("TestCorruptions::test_read_back_names_ten_glyphs_whose_dispatch_diverges_and_counts_the_rest", 0, None),
    ("TestCorruptions::test_a_lookup_offset_headroom_under_the_floor", 0, None),
    ("TestCorruptions::test_a_packed_group_over_the_ceiling_in_a_nested_lookup", 0, None),
    ("TestCorruptions::test_a_single_substitution_of_the_zwnj", 0, None),
    ("TestCorruptions::test_a_format2_class_zero_lead_admitting_the_zwnj[the outer lookup]", 0, None),
    ("TestCorruptions::test_a_copy_in_a_formation_sequence", 0, None),
    ("TestCorruptions::test_a_copy_with_a_cursive_anchor", 0, None),
    (
        "TestCorruptions::test_a_rule_without_exactly_one_input_slot[no input slot in format 3-format-3 rule has 0 input slots, expected one-a nested lookup]",
        0,
        "a chained-context rule has no input glyph",
    ),
    ("TestTheUndispatchedLookup::test_a_corrupted_undispatched_lookup_is_reported[a dropped rule]", 0, None),
    (
        "TestTheUndispatchedLookup::test_a_corrupted_undispatched_lookup_is_reported[a retargeted outcome]",
        0,
        None,
    ),
    (
        "TestTheUndispatchedLookup::test_a_lookup_that_holds_its_rules_itself_at_the_size_the_build_dispatches[the minimum]",
        0,
        None,
    ),
    ("TestTheUndispatchedLookup::test_a_second_input_slot_in_an_undispatched_lookup", 0, None),
    (
        "TestTheUndispatchedLookup::test_an_undispatched_lookup_with_rules_for_a_glyph_the_plan_does_not_settle",
        0,
        None,
    ),
    ("TestTheUndispatchedLookup::test_an_undispatched_lookup_without_the_rules_of_a_glyph", 0, None),
    ("TestTheUndispatchedLookup::test_pieces_of_a_rule_in_an_undispatched_lookup_reassemble", 0, None),
    ("TestTheKernLookup::test_a_kerned_build_reads_back_clean_in_both_rule_shapes", 0, None),
    ("TestTheKernLookup::test_a_wrong_value_is_reported_for_both_rule_shapes", 0, None),
    ("TestTheKernLookup::test_read_back_expects_the_kern_feature_exactly_when_the_plan_has_a_rule", 0, None),
    ("TestTheKernLookup::test_read_back_expects_the_kern_feature_exactly_when_the_plan_has_a_rule", 1, None),
    ("TestTheFullFont::test_a_foreign_kern_between_two_rune_glyphs", 0, None),
    ("TestTheFullFont::test_a_foreign_lookup_that_substitutes_a_rune_glyph", 0, None),
    ("TestTheFullFont::test_a_variation_sequence_the_cmap_does_not_carry", 0, None),
    ("TestTheFullFont::test_a_variation_glyph_settlement_names", 0, None),
    ("TestTheFullFont::test_a_dropped_midword_row_is_a_divergence", 0, None),
    ("TestTheEmittedFont::test_read_back_refuses_a_copy_that_moves_the_letters_after_it", 0, None),
)


def capture(directory: Path) -> None:
    """Run the read-back tests with `readback_capture.py`, recording every `verify_font` call under `directory`."""
    environment = {
        **os.environ,
        "READBACK_CAPTURE": str(directory),
        "PYTHONPATH": os.pathsep.join(filter(None, [str(HERE), os.environ.get("PYTHONPATH")])),
    }
    subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-p",
            "readback_capture",
            "engine/test_readback.py",
            "engine/test_cosmetic.py",
            "-q",
            "-p",
            "no:randomly",
        ],
        cwd=ROOT,
        env=environment,
        check=True,
    )


def slug(test: str, call: int) -> str:
    """A captured case's name: its test's function name and parameters, and its call's order when it is not the first."""
    name = test.split("::")[-1].removeprefix("test_")
    name = "".join(
        character if character.isalnum() or character in "-_" else "-" for character in name
    ).strip("-")
    while "--" in name:
        name = name.replace("--", "-")
    return f"captured-{name[:90]}" + (f"-{call}" if call else "")


def captured_cases(directory: Path) -> list[dict[str, Any]]:
    """The calls `CAPTURED` names, kept in the store, as cases."""
    calls: dict[str, list[Path]] = {}
    for case in sorted(
        directory.iterdir(), key=lambda path: (path.name.split("-")[0], int(path.name.split("-")[1]))
    ):
        meta = json.loads((case / "meta.json").read_text())
        calls.setdefault(meta["test"].split("::", 1)[1], []).append(case)
    cases = []
    for test, call, refused in CAPTURED:
        case = calls[test][call]
        request = json.loads((case / "request.json").read_text())
        meta = json.loads((case / "meta.json").read_text())
        cases.append(
            {
                "name": slug(test, call),
                "font": store((case / "font.otf").read_bytes(), "otf"),
                "bold": None if request["bold"] is None else store((case / "bold.otf").read_bytes(), "otf"),
                "plan": store((case / "plan.json").read_bytes(), "json"),
                "variation_sequences": request["variation_sequences"],
                "coverage": None,
                "refused": refused,
                "python_raises": meta["error"] is not None,
                "source": f"engine/{'test_cosmetic' if 'EmittedFont' in test else 'test_readback'}.py::{test}",
            }
        )
    return cases


def built_cases(directory: Path) -> list[dict[str, Any]]:
    """Build both fonts and every corruption under `directory`, keep them in the store, and return their cases."""
    from fontTools.ttLib import TTFont

    from engine.tools import readback_parity

    full_dir, undispatched_dir = directory / "full", directory / "undispatched"
    full = build_full(full_dir)
    build_undispatched(undispatched_dir)
    fonts: dict[str, str] = {}
    for base, held in (("full", full_dir), ("undispatched", undispatched_dir)):
        fonts[f"{base}/font"] = store((held / "font.otf").read_bytes(), "otf")
        fonts[f"{base}/plan"] = store((held / "plan.json").read_bytes(), "json")
    fonts["full/bold"] = store((full_dir / "bold.otf").read_bytes(), "otf")
    for name, base, corrupt, _refused in FONT_CORRUPTIONS:
        held = directory / base
        font = TTFont(str(held / "font.otf"))
        try:
            corrupt(font, _plan(held))
            out = held / f"{name}.otf"
            font.save(str(out))
        finally:
            font.close()
        fonts[name] = store(out.read_bytes(), "otf")
    for name, corrupt in PLAN_CORRUPTIONS:
        plan = corrupt(_plan(undispatched_dir))
        fonts[name] = store(readback_parity.plan_text(plan.gsub, plan.cursive, plan.kern).encode(), "json")
    facts = sorted(
        name for name in TTFont(str(full_dir / "font.otf")).getGlyphOrder() if name.startswith("qs")
    )
    sidecar = {"format": glyph_facts.GLYPH_FACTS_FORMAT, "glyphs": {name: {} for name in facts}}
    short = {**sidecar, "glyphs": {name: {} for name in facts[1:]} | {"qsGone": {}}}
    whole = store((json.dumps(sidecar, indent=2) + "\n").encode(), "json")
    shortened = store((json.dumps(short, indent=2) + "\n").encode(), "json")
    variation = [
        [selector, [[base, glyph] for base, glyph in mapping.items()]]
        for selector, mapping in full["variation"].items()
    ]

    def case(name, font, plan, bold=None, variation_sequences=(), coverage=None, refused=None):
        return {
            "name": name,
            "font": font,
            "bold": bold,
            "plan": plan,
            "variation_sequences": list(variation_sequences),
            "coverage": None if coverage is None else {"facts": coverage, "runes": full["runes"]},
            "refused": refused,
            "python_raises": refused is not None,
            "source": "make_readback_fixtures.py",
        }

    cases = [
        case(
            "full",
            fonts["full/font"],
            fonts["full/plan"],
            bold=fonts["full/bold"],
            variation_sequences=variation,
            coverage=whole,
        ),
        case(
            "full-coverage-short",
            fonts["full/font"],
            fonts["full/plan"],
            variation_sequences=variation,
            coverage=shortened,
        ),
        case("full-no-variation", fonts["full/font"], fonts["full/plan"], bold=fonts["full/bold"]),
        case(
            "full-bold-is-regular",
            fonts["full/font"],
            fonts["full/plan"],
            bold=fonts["full-retargeted"],
            variation_sequences=variation,
        ),
        case("undispatched", fonts["undispatched/font"], fonts["undispatched/plan"]),
    ]
    for name, base, _corrupt, refused in FONT_CORRUPTIONS:
        extra = {"variation_sequences": variation} if base == "full" else {}
        cases.append(case(name, fonts[name], fonts[f"{base}/plan"], refused=refused, **extra))
    for name, _corrupt in PLAN_CORRUPTIONS:
        cases.append(case(name, fonts["undispatched/font"], fonts[name]))
    return cases


def write_fixtures() -> None:
    """Build and capture every case, keep their files in the store, drop the files no case names, and write `cases.json`."""
    if STORE.exists():
        shutil.rmtree(STORE)
    with tempfile.TemporaryDirectory() as scratch:
        cases = built_cases(Path(scratch) / "built")
        captured = Path(scratch) / "captured"
        captured.mkdir()
        capture(captured)
        cases += captured_cases(captured)
    CASES.write_text(json.dumps(cases, indent=2) + "\n")


def python_summary(entry: dict[str, Any]) -> tuple[str | None, str | None]:
    """Python's read-back over one case's files, unpacked to a scratch directory, with the report naming the font where the command-line test unpacks it: the summary text, or None when it raises, and the coverage message."""
    from fontTools.ttLib import TTFont

    from engine.pipeline import emit_exec

    with tempfile.TemporaryDirectory() as scratch:
        held = Path(scratch)
        font = held / "font.otf"
        font.write_bytes(unpack(entry["font"], "otf"))
        bold = None
        if entry["bold"] is not None:
            bold = held / "bold.otf"
            bold.write_bytes(unpack(entry["bold"], "otf"))
        plan = emit_exec.decode_plan(unpack(entry["plan"], "json").decode())
        variation = {selector: dict(mapping) for selector, mapping in entry["variation_sequences"]}
        try:
            report = readback.verify_font(
                font, plan.gsub, plan.cursive, kern=plan.kern, variation_sequences=variation, bold_path=bold
            )
        except Exception:  # noqa: BLE001 - a case Python raises on is one the crate refuses
            return None, None
        coverage = None
        if entry["coverage"] is not None:
            facts = json.loads(unpack(entry["coverage"]["facts"], "json"))
            try:
                glyph_facts.check_coverage(
                    TTFont(str(font)).getGlyphOrder(), facts, entry["coverage"]["runes"]
                )
            except glyph_facts.GlyphFactsError as error:
                coverage = str(error)
        report = {**report, "font": f"{SCRATCH}/{entry['name']}/font.otf"}
        return json.dumps(report, indent=2) + "\n", coverage


def goldens() -> dict[str, str]:
    """Each case's golden files by name: the summary and the coverage message, from Python's read-back over the checked-in store."""
    written: dict[str, str] = {}
    for entry in json.loads(CASES.read_text()):
        summary, coverage = python_summary(entry)
        assert (summary is None) == entry[
            "python_raises"
        ], f"{entry['name']}: Python's read-back {'reported' if summary else 'raised'}"
        if entry["refused"] is not None:
            continue
        assert summary is not None, f"{entry['name']}: Python's read-back raised"
        written[f"{entry['name']}.json"] = summary
        if entry["coverage"] is not None:
            written[f"{entry['name']}.coverage"] = json.dumps(coverage) + "\n"
    return written


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Write read-back's command-line fixtures and their goldens from Python's read-back."
    )
    parser.add_argument(
        "--goldens", action="store_true", help="write the goldens alone, over the checked-in store"
    )
    parser.add_argument(
        "--capture", type=Path, help="write every captured call under this directory and nothing else"
    )
    args = parser.parse_args(argv)
    if args.capture is not None:
        args.capture.mkdir(parents=True, exist_ok=True)
        capture(args.capture)
        return 0
    if not args.goldens:
        write_fixtures()
    GOLDEN.mkdir(parents=True, exist_ok=True)
    for stale in GOLDEN.iterdir():
        stale.unlink()
    for name, text in goldens().items():
        (GOLDEN / name).write_text(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
