"""Tests that `ams-build glyph-chain` (`engine/build-rs/src/glyph_chain.rs`, run through `engine/tools/glyph_chain_exec.py`) makes what the Python stages it ports make, through the parity harness (`engine/tools/glyph_chain_parity.py`): every minted glyph record field by field, `kern.tsv`, `kern-classes.json`, the glyph-facts sidecar and the summary's fields byte for byte, each defect gate's findings and messages, the kern stage's resolution, and the kern stage's refusals. The live build's comparison is the harness's command, which the engine suite does not run (`engine/conftest.py`).

The builds are kernel builds of the pipeline's mini fixture and of `engine/test_kern_glyphs.py`'s marked alphabet. The mini fixture's ·May draws its x-height exit's ink in its base drawing, so its isolated cell exits live and the kern stage refuses its ss10 copy; the other cases build the fixture with that exit declined `safe`. A case that varies what the dump leaves out (kern records, cosmetic records, variation sequences, the allow-list) or what the gates alone read (drawings, anchors, bands) reads the build it varies, as both implementations read the same spec over the same tables. Beside the parity cases, the caller's own contract: a refusal of the request is the binary's message, and an answer outside the specification is refused.
"""

from __future__ import annotations

import dataclasses
import json
from collections.abc import Collection
from pathlib import Path

import pytest

from engine.pipeline import conform, defects, fixtures, kern, run_build
from engine.pipeline.model import (
    Bitmap,
    CosmeticRecord,
    FeatureInfo,
    KernBlock,
    KernFollower,
    KernRecord,
    PolicyRecord,
    Provenance,
    ResolvedSpec,
    VariationSelector,
)
from engine.test_kern_glyphs import load as load_marked
from engine.test_kern_glyphs import with_groups, with_kern
from engine.tools import glyph_chain_exec
from engine.tools import glyph_chain_parity as parity

STAMP = "glyph-chain-parity"
CONFIGS = conform.SETTLEMENT_CONFIGS
# The marked alphabet's registry registers no capability set, so its one settlement configuration is `default`.
MARKED_CONFIGS = ("default",)
DOTS = run_build.namer_dot_glyphs()


def _replace_rune(spec: ResolvedSpec, name: str, **changes) -> ResolvedSpec:
    return dataclasses.replace(
        spec, runes={**spec.runes, name: dataclasses.replace(spec.runes[name], **changes)}
    )


def _replace_row(
    spec: ResolvedSpec, rune: str, stance: str, side: str, height: str, **changes
) -> ResolvedSpec:
    found = spec.runes[rune].stances[stance]
    rows = getattr(found.surface, side)
    surface = dataclasses.replace(
        found.surface, **{side: {**rows, height: dataclasses.replace(rows[height], **changes)}}
    )
    stances = {**spec.runes[rune].stances, stance: dataclasses.replace(found, surface=surface)}
    return _replace_rune(spec, rune, stances=stances)


def kernable_spec() -> ResolvedSpec:
    """The mini fixture with ·May's x-height exit declined `safe`, so no isolated cell exits live."""
    return _replace_row(fixtures.mini_spec(), "qsMay", "loop", "exits", "x-height", unjoined="safe")


def _record(rune: str, by: int, index: int, **keys) -> KernRecord:
    own = {key: keys.pop(key) for key in ("stance", "entry", "bitmap") if key in keys}
    return KernRecord(
        rune=rune,
        right=KernFollower(**keys),
        by=by,
        provenance=Provenance(f"glyph_data/runes/{rune}.yaml", f"kern[{index}]"),
        **own,
    )


def _with_kern(spec: ResolvedSpec, rune: str, *records: KernRecord) -> ResolvedSpec:
    return _replace_rune(spec, rune, kern=KernBlock(records=records))


@pytest.fixture(scope="module")
def builds(tmp_path_factory) -> dict[str, Path]:
    root = tmp_path_factory.mktemp("glyph-chain-parity")
    built: dict[str, Path] = {}
    for name, spec in (("mini", fixtures.mini_spec()), ("kernable", kernable_spec())):
        built[name] = root / name
        run_build.build_tables(spec, built[name], inputs=STAMP)
    marked = load_marked(root / "marked-sources")
    built["marked"] = root / "marked"
    run_build.build_tables(marked, built["marked"], inputs=STAMP, configs=MARKED_CONFIGS)
    return built


def _both(
    spec: ResolvedSpec,
    build: Path,
    scratch: Path,
    *,
    allow: Collection[str] = (),
    joins: dict[str, Path] | None = None,
    configs: tuple[str, ...] = CONFIGS,
) -> tuple[parity.Chain, parity.Chain]:
    """Both chains over `configs`' tables under `build`, held equal."""
    inputs, tables = parity.read_tables(build, configs, joins)
    python = parity.python_chain(spec, tables, allow, DOTS)
    scratch.mkdir(parents=True, exist_ok=True)
    crate = parity.crate_chain(spec, build, configs, inputs, allow, DOTS, scratch, joins=joins)
    assert parity.differences(python, crate) == []
    return python, crate


def _codes(chain: parity.Chain, kind: str = "errors") -> set[str]:
    return {defect.code for defect in chain.findings[kind]}


def test_the_kernable_mini_build_mints_kerns_gates_and_records_alike(builds, tmp_path):
    """With no allow-list every contact the mini fixture's joins draw is an error, and ·May's declined exit dangles; the records, the files and every finding agree."""
    python, crate = _both(kernable_spec(), builds["kernable"], tmp_path)
    assert len(crate.glyphs["cells"]) > 100 and crate.glyphs["dots"]
    assert {"E-CONTACT", "E-DANGLE"} <= _codes(crate)
    assert crate.findings["unused_records"] and crate.findings["waiting_on_absent_family"]
    assert crate.kern_tsv.startswith(kern.TSV_COMMENT)


def test_the_reviewed_allow_list_blesses_alike(builds, tmp_path):
    """The mini fixture draws the live alphabet's letters, so the reviewed allow-list blesses every contact it finds, and both implementations bless the same ones."""
    allow = defects.read_allow(run_build.CONTACT_ALLOW_YAML)
    _python, crate = _both(kernable_spec(), builds["kernable"], tmp_path, allow=allow)
    assert crate.findings["blessed"] and not crate.findings["errors"]
    assert json.loads(crate.summary)["notes"][0].endswith(f"{len(crate.findings['blessed'])} blessed")


def test_the_mini_fixture_s_live_isolated_exit_refuses_the_kern_stage_alike(builds, tmp_path):
    python, _crate = _both(fixtures.mini_spec(), builds["mini"], tmp_path)
    assert python.refusal is not None and python.refusal[0] == "KernInternalError"
    assert "qsMay.ss10 copies qsMay.loop.ex-y5" in python.refusal[1]


def test_cosmetic_sets_variation_sequences_and_kern_records_mint_and_kern_alike(builds, tmp_path):
    """A cosmetic set redraws ·It's and ·Pea's unjoined cells; the variation sequences select a settled cell, a cell drawn for them and a base drawing, skip a font other than Senior and a rune the spec does not model; and kern records move breaks, one deep enough to overlap, which E-CONTACT reports at its kern."""
    spec = kernable_spec()
    registry = dataclasses.replace(
        spec.registry,
        features={
            **spec.registry.features,
            "ss06": FeatureInfo(kind="taste", description="test cosmetic", overlay="cosmetic"),
        },
        variation_sequences={
            0xFE01: VariationSelector(
                fonts=("senior",), runes={"qsMay": "grounded-loop", "qsNo": "loop", "qsIt": "sole"}
            ),
            0xFE00: VariationSelector(
                fonts=("mono", "senior"), runes={"qsUtter": "alternate", "qsTea": "half"}
            ),
            0xFE02: VariationSelector(fonts=("junior",), runes={"qsIt": "sole"}),
        },
    )
    spec = dataclasses.replace(spec, registry=registry)
    for rune, stance in (("qsIt", "sole"), ("qsPea", "full")):
        drawn = spec.runes[rune].stances[stance].bitmap
        redrawn = Bitmap(
            tuple(row.replace("#", " ", 1) if row.count("#") > 1 else row for row in drawn.rows),
            drawn.y_offset,
        )
        spec = _replace_rune(spec, rune, cosmetic=(CosmeticRecord(rune, "ss06", stance, redrawn),))
    spec = _with_kern(
        spec, "qsIt", _record("qsIt", -2, 0, family=("qsTea",)), _record("qsIt", -1, 1, family=("qsPea",))
    )
    spec = _with_kern(spec, "qsTea", _record("qsTea", 1, 0, family=("qsIt",), stance="full"))
    python, crate = _both(spec, builds["kernable"], tmp_path)
    assert len(crate.glyphs["cosmetic"]) >= 2 and crate.cosmetic_substitutions.keys() == {"ss06"}
    drawn = {entry["drawn"] for entry in json.loads(crate.summary)["variation_sequences"]}
    assert drawn == {"settled cell", "unjoined cell", "base drawing"}
    assert set(crate.variation_sequences) == {0xFE00, 0xFE01}
    assert any(":overlap:kern-2" in defect.signature for defect in crate.findings["errors"])
    assert python.kern_tsv.count("\t-2\t") and python.kern_tsv.count("\t1\t")


def test_the_marked_alphabet_kerns_its_marks_groups_ligatures_and_overlay_alike(builds, tmp_path):
    """Over `engine/test_kern_glyphs.py`'s alphabet, whose registry lists punctuation marks as kern glyphs: a mark's own records, a group's, a letter's, and a ligature stance's inherited ones, over the ZWNJ's, the run edge's, the namer dot's and the overlay's breaks."""
    punctuation = with_groups(
        """\
        both:
          glyphs: [quotedblleft, period]
          kern:
          - {right: {family: qsTea}, by: -2}
        """,
        with_kern("period", "- {right: {family: qsIt}, by: -1}\n"),
    )
    kerns = {
        "qsIt": [{"right": {"family": "qsTea"}, "by": -1}, {"right": {"glyph": "period"}, "by": 1}],
        "qsUtter": [{"right": {"family": "qsIt"}, "by": -1}],
    }
    spec = load_marked(tmp_path / "sources", kerns=kerns, punctuation=punctuation)
    _python, crate = _both(spec, builds["marked"], tmp_path / "chain", configs=MARKED_CONFIGS)
    assert "(inherited)" in crate.kern_tsv and "kern_groups.both.kern[0]" in crate.kern_tsv
    assert "period" in json.loads(crate.kern_classes)["leading"]


def _bands(spec: ResolvedSpec, band: tuple[int, int] | None) -> ResolvedSpec:
    """Every extend record with `band` as its `ok`, or with none of them when `band` is None."""
    for name, rune in spec.runes.items():
        records: tuple[PolicyRecord, ...] = (
            ()
            if band is None
            else tuple(dataclasses.replace(record, ok=band) for record in rune.policy.extend)
        )
        spec = _replace_rune(spec, name, policy=dataclasses.replace(rune.policy, extend=records))
    return spec


GEOMETRY = {
    "an entry anchor off its ink": (
        lambda spec: _replace_row(spec, "qsIt", "sole", "entries", "baseline", x=1),
        {"E-ANCHOR", "E-UNREALIZED"},
        "errors",
    ),
    "an exit anchor off its ink": (
        lambda spec: _replace_row(spec, "qsIt", "sole", "exits", "baseline", x=2),
        {"E-ANCHOR", "E-UNREALIZED"},
        "errors",
    ),
    "a coverage-only entry off its ink": (
        lambda spec: _replace_row(spec, "qsTea", "half", "entries", "top", x=2),
        {"E-ANCHOR"},
        "errors",
    ),
    "a band every extension falls short of": (
        lambda spec: _bands(spec, (5, 6)),
        {"E-EXTENSION-BAND"},
        "errors",
    ),
    "a band every extension overshoots": (lambda spec: _bands(spec, (0, 0)), {"E-EXTENSION-BAND"}, "flags"),
    "no extend record": (lambda spec: _bands(spec, None), {"E-EXTENSION-BAND"}, "errors"),
}


@pytest.mark.parametrize("case", GEOMETRY)
def test_each_defect_gate_reports_alike(builds, tmp_path, case):
    """Each gate fires on an edit of what it alone reads, the tables unchanged, and both implementations report the same findings with the same messages, in the same order; blessing a finding's signature moves it to the blessed findings in both."""
    edit, codes, kind = GEOMETRY[case]
    spec = edit(kernable_spec())
    python, _crate = _both(spec, builds["kernable"], tmp_path / "plain")
    assert codes <= _codes(python, kind)
    first = next(defect for defect in python.findings[kind] if defect.code in codes)
    blessed, _crate = _both(spec, builds["kernable"], tmp_path / "blessed", allow={first.signature})
    assert first in blessed.findings["blessed"]


REFUSALS = {
    "E-KERN-UNMATCHED": (_record("qsIt", -1, 0, family=("qsTea",), exit="top"),),
    "E-KERN-INCOMPARABLE": (
        _record("qsIt", -1, 0, family=("qsTea",)),
        _record("qsIt", -2, 1, family=("qsTea",), klass="can-enter-at-baseline"),
    ),
    "E-KERN-NARROWER": (_record("qsIt", -1, 0, family=("qsTea",), entry="baseline"),),
}


@pytest.mark.parametrize("code", REFUSALS)
def test_an_authoring_error_refuses_the_kern_stage_alike(builds, tmp_path, code):
    python, _crate = _both(_with_kern(kernable_spec(), "qsIt", *REFUSALS[code]), builds["kernable"], tmp_path)
    assert python.refusal is not None and python.refusal[0] == "KernError"
    assert python.refusal[1].startswith(f"{code}: ")


def test_a_join_row_that_breaks_a_live_junction_refuses_the_kern_stage_alike(builds, tmp_path):
    """A join row turned into a break between two cells that join breaks the invariant the stage rests on."""
    joins = (builds["kernable"] / "joins-default.tsv").read_text().splitlines(keepends=True)
    at = next(at for at, line in enumerate(joins) if at > 1 and line.split("\t")[2] != "break")
    left, right, _junction, extension = joins[at].split("\t")
    joins[at] = "\t".join((left, right, "break", extension))
    broken = tmp_path / "joins-default.tsv"
    broken.write_text("".join(joins))
    python, _crate = _both(kernable_spec(), builds["kernable"], tmp_path / "chain", joins={"default": broken})
    assert python.refusal is not None and python.refusal[0] == "KernInternalError"


def test_a_request_the_binary_refuses_raises_its_message(builds, tmp_path):
    """A stamp the heads do not carry is refused by the binary, whose message names the head and both stamps."""
    request = glyph_chain_exec.request_document(
        kernable_spec(), builds["kernable"], CONFIGS, "another-stamp", namer_dots=DOTS, allow=()
    )
    with pytest.raises(
        glyph_chain_exec.GlyphChainError,
        match='stamped "glyph-chain-parity" where the build is stamped "another-stamp"',
    ):
        glyph_chain_exec.run(kernable_spec(), request)


ANSWER = {
    "format": glyph_chain_exec.ANSWER_FORMAT,
    "glyphs": {group: [] for group in glyph_chain_exec.GLYPH_GROUPS},
    "ss10_copies": {},
    "ss10_sources": {},
    "cosmetic_substitutions": {},
    "cosmetic_sources": {},
    "variation_sequences": [],
    "summary": {
        "configs": [],
        "rules_per_config": {},
        "settled_cell_glyphs": 0,
        "total_glyphs": 0,
        "kern_facing_pairs": 0,
        "defect_errors": [],
        "defect_flags": [],
        "unused_records": [],
        "waiting_on_absent_family": [],
        "notes": [],
        "variation_sequences": [],
    },
    "defects": {key: [] for key in glyph_chain_exec.DEFECT_KEYS},
    "texts": {},
    "resolution": {key: [] for key in glyph_chain_exec.RESOLUTION_KEYS},
}


def _encoded(answer: dict) -> bytes:
    return (json.dumps(answer, separators=(",", ":")) + "\n").encode()


def test_the_decoder_reads_the_answer_and_the_kern_stage_s_refusals():
    assert glyph_chain_exec.decode(_encoded(ANSWER)).glyphs["cells"] == {}
    issues = {"format": glyph_chain_exec.ANSWER_FORMAT, "kern_issues": [["E-KERN-UNMATCHED", "a message"]]}
    with pytest.raises(kern.KernError) as caught:
        glyph_chain_exec.decode(_encoded(issues))
    assert caught.value.issues == (("E-KERN-UNMATCHED", "a message"),)
    internal = {"format": glyph_chain_exec.ANSWER_FORMAT, "kern_internal": "a message"}
    with pytest.raises(kern.KernInternalError, match="a message"):
        glyph_chain_exec.decode(_encoded(internal))


RECORD = {
    "name": "qsIt.sole",
    "bitmap": ["#"],
    "y_offset": 0,
    "entry": None,
    "exit": [1, 0],
    "entry_curs_only": None,
    "advance_width": None,
    "exit_ink_y": None,
    "convention_exempt": [],
    "safety_checks": [["exit", "x-height"]],
    "provenance": "",
}


def _with(path: tuple, value) -> dict:
    answer = json.loads(json.dumps(ANSWER))
    target = answer
    for step in path[:-1]:
        target = target[step]
    target[path[-1]] = value
    return answer


BROKEN = {
    "another format": _with(("format",), "ams-glyph-chain/0"),
    "a key too many": _with(("extra",), 1),
    "a record with a field missing": _with(
        ("glyphs", "cells"),
        [{"cell": ["qsIt", "sole", None, None, []], "record": {**RECORD, "provenance": None}}],
    ),
    "a cell twice": _with(
        ("glyphs", "cells"), [{"cell": ["qsIt", "sole", None, None, []], "record": RECORD}] * 2
    ),
    "a count that is a boolean": _with(("summary", "total_glyphs"), True),
    "a finding of two fields": _with(("defects", "errors"), [["E-ANCHOR", "anchor:x:entry"]]),
    "a resolution with a key missing": _with(("resolution",), {"configs": []}),
    "no kern issue": {"format": glyph_chain_exec.ANSWER_FORMAT, "kern_issues": []},
    "a source that is no cell": _with(("ss10_sources",), {"qsIt.ss10": ["qsIt", "sole"]}),
    "texts out of order": _with(("texts",), {"glyph_facts": "", "kern_classes": ""}),
    "a text no request can ask for": _with(("texts",), {"kern_tsv": ""}),
}


@pytest.mark.parametrize("case", BROKEN)
def test_the_decoder_refuses_an_answer_outside_the_specification(case):
    with pytest.raises(glyph_chain_exec.GlyphChainAnswerError):
        glyph_chain_exec.decode(_encoded(BROKEN[case]))
    assert glyph_chain_exec.decode(
        _encoded(_with(("glyphs", "cells"), [{"cell": ["qsIt", "sole", None, None, []], "record": RECORD}]))
    ).glyphs["cells"]
