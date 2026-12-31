"""The glyph chain (`ams glyph-chain`, `engine/build-blood/glyph_chain.blood`) over specs made here, as the tests run it (`engine/fixtures/chain_runs.py`): the records, the texts, the resolution and the findings it answers, and each way its kern stage refuses, with each defect gate's findings in the answer. What the program mints, kerns and finds, and the texts of its messages, are held by its own tests (`engine/build-blood/glyph_chain_build_tests.blood` and its modules' tests). The Python stages that run beside a build's are held to the program's answer over the same builds: the minting and the kern resolution the review server's kern routes run (`engine/pipeline/minting.py`, `kern.resolve`), and that server's check of the breaks a kern edit moves (`defects.check_kerned_breaks`), so none of them describes a font other than the one a build compiles.

The builds are kernel builds of the pipeline's mini fixture and of `engine/test_kern_glyphs.py`'s marked alphabet. The mini fixture's ·May draws its x-height exit's ink in its base drawing, so its isolated cell exits live and the kern stage refuses its ss10 copy; the other cases build the fixture with that exit declined `safe`. A case that varies what the dump leaves out (kern records, cosmetic records, variation sequences, the allow-list) or what the gates alone read (drawings, anchors, bands) reads the build it varies.
"""

from __future__ import annotations

import dataclasses
import json
import re
from collections.abc import Collection
from pathlib import Path
from typing import Any

import pytest

from engine.fixtures import chain_runs, kern_tables, table_runs
from engine.pipeline import defects, fixtures, kern, minting
from engine.pipeline import table as table_module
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
from engine.tools import ams_program, pins_exec

STAMP = "glyph-chain-exec"
# The marked alphabet's registry registers no capability set, so the one combination it reports is `default`.
MARKED_CONFIGS = ("default",)
DOTS = chain_runs.namer_dot_glyphs()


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
    root = tmp_path_factory.mktemp("glyph-chain-exec")
    built: dict[str, Path] = {}
    for name, spec in (("mini", fixtures.mini_spec()), ("kernable", kernable_spec())):
        built[name] = root / name
        table_runs.build_tables(spec, built[name], inputs=STAMP)
    marked = load_marked(root / "marked-sources")
    built["marked"] = root / "marked"
    table_runs.build_tables(marked, built["marked"], inputs=STAMP)
    return built


def _chain(spec: ResolvedSpec, build: Path, **options: Any) -> chain_runs.GlyphChain:
    """The chain over the table under `build` with `options`, every file answered."""
    return chain_runs.glyph_chain(spec, build, STAMP, answered=chain_runs.ANSWERABLE, **options)


def _resolves_as_the_review_server_does(
    spec: ResolvedSpec, build: Path, chain: chain_runs.GlyphChain
) -> kern.KernResolution:
    """The answer's resolution, decoded (`chain_runs.kern_resolution`), is the one the kernel's `resolve-kern` gives over the same tables and the binary's minted cells (`kern.resolve`), and the answered `kern.tsv` and `kern-classes.json` are that resolution's, the second with the word space's sides and pairs (`_word_space_added`)."""
    resolution = chain_runs.kern_resolution(spec, chain, table_runs.read_tables(build))
    cells = chain.glyphs["cells"]
    assert resolution == kern.resolve(spec, table_runs.read_tables(build), cells, chain.ss10_copies)
    assert chain.texts["kern_tsv"] == kern_tables.kern_tsv(resolution)
    selected = [record.name for record in chain.glyphs["variation"].values()]
    _word_space_added(chain.texts["kern_classes"], kern.classes_document(resolution, cells), selected)
    return resolution


def _word_space_added(text: str, resolved: dict, selected: list[str]) -> None:
    """`kern-classes.json`'s text is the resolution's document `resolved` with what no kern record decides after it (`set_word_space` in `engine/build-blood/kern_stage.blood`): a pixel less before the word space, after itself and after every Quikscript glyph, those that a variation selector picks among them, and nothing between it and what follows it."""
    written = json.loads(text)
    assert text == json.dumps(written, indent=1) + "\n"
    leading = resolved["leading"] | {name: name for name in selected} | {"space": "space"}
    following = resolved["following"] | {"space": "space"}
    assert list(written["leading"].items()) == sorted(leading.items())
    assert list(written["following"].items()) == sorted(following.items())
    letters = {side for name, side in leading.items() if name.startswith(("qs", "uniE6"))}
    count = len(resolved["values"])
    assert written["values"][:count] == resolved["values"]
    assert sorted(written["values"][count:]) == sorted(
        [[side, "space", -1] for side in letters | {"space"}]
        + [["space", side, 0] for side in set(resolved["following"].values())]
    )


def _draws_as_the_chain_mints(spec: ResolvedSpec, build: Path, chain: chain_runs.GlyphChain) -> None:
    """A draw of the table's reachable cells (`minting.draw`, `engine/build-blood/draw.blood`), which the review server's kern routes and the tests that hand the kern stage cells of their own take their glyphs from, answers the chain's records group by group and in order, its overlay sources and its copies' substitutions and sequences: the namer dot's glyphs aside, which the chain alone draws."""
    drawn = minting.draw(spec, minting.reachable_cells(spec, table_runs.read_tables(build)[0]))
    for group in ("cells", "bare", "copies", "cosmetic", "variation", "realized"):
        assert list(drawn.glyphs[group].items()) == list(chain.glyphs[group].items()), group
    assert list(chain.glyphs["dots"].items()) == list(DOTS.items()) and not drawn.glyphs["dots"]
    assert list(drawn.ss10_copies.items()) == list(chain.ss10_copies.items())
    assert drawn.ss10_sources == chain.ss10_sources and drawn.cosmetic_sources == chain.cosmetic_sources
    assert drawn.cosmetic_substitutions == chain.cosmetic_substitutions
    assert list(drawn.variation_sequences.items()) == list(chain.variation_sequences.items())


def _kerned_breaks_as_the_review_server_checks_them(
    spec: ResolvedSpec, build: Path, chain: chain_runs.GlyphChain, allow: Collection[str] = ()
) -> None:
    """The findings the answer has at kerned breaks are the ones the review server's check gives over the same cells, join table and kerned breaks (`defects.check_kerned_breaks`, a draw's contact check), although the gates check a break that a join row records with the row and the draw checks every break alike. The binary's gates report a break that a join row records before the others, so the two are compared sorted."""
    table = table_runs.read_tables(build)
    resolution = chain_runs.kern_resolution(spec, chain, table)
    (report,) = defects.check_kerned_breaks(
        spec,
        allow,
        chain.glyphs["cells"],
        [kern_tables.member_values(resolution)],
        table_module.joins_path(build),
    )
    for answered, checked in ((chain.errors, report.errors), (chain.blessed, report.blessed)):
        kerned = [defect for defect in answered if re.search(r":kern[+-]\d+$", defect.signature)]
        assert sorted(_lines(kerned)) == sorted(_lines(checked))


def _codes(chain: chain_runs.GlyphChain, kind: str = "errors") -> set[str]:
    return {defect.code for defect in getattr(chain, kind)}


def _lines(found) -> list[str]:
    return [f"{defect.code} {defect.signature}: {defect.message}" for defect in found]


def test_the_kernable_mini_build_answers_the_records_texts_resolution_and_findings_a_build_writes(builds):
    """With no allow-list every contact the mini fixture's joins draw is an error, and ·May's declined exit dangles; the summary's defect fields are the findings, each as `<code> <signature>: <message>`."""
    spec = kernable_spec()
    chain = _chain(spec, builds["kernable"])
    assert len(chain.glyphs["cells"]) > 100 and chain.glyphs["dots"]
    assert list(chain.texts) == list(chain_runs.ANSWERABLE)
    assert chain.texts["kern_tsv"].startswith(kern_tables.TSV_COMMENT)
    assert json.loads(chain.texts["glyph_facts"])["format"] == "ams-glyph-facts/1"
    _draws_as_the_chain_mints(spec, builds["kernable"], chain)
    _resolves_as_the_review_server_does(spec, builds["kernable"], chain)
    assert {"E-CONTACT", "E-DANGLE"} <= _codes(chain)
    assert chain.summary["defect_errors"] == _lines(chain.errors)
    assert chain.summary["defect_flags"] == _lines(chain.flags)
    assert chain.unused_records and chain.waiting_on_absent_family
    assert chain.summary["rules"] == len(table_runs.read_tables(builds["kernable"])[0].rules) > 0


def test_the_pin_checker_reads_the_sidecar_the_chain_writes(builds, tmp_path):
    """The glyph-facts sidecar the binary writes over the kernable mini build, as it writes it now, is read by the pin checker's reader (`read_glyph_facts` in `engine/sweep-blood/check_font.blood`), which refuses a document of another format and an entry with a key or a value of a type it does not know, and each entry of a glyph the mini font shapes for two of its letters means to it what the sidecar says. `engine/test_glyph_facts.py` holds the reader to entries of each kind from the read-back fixtures' frozen sidecars."""
    facts = json.loads(_chain(kernable_spec(), builds["kernable"]).texts["glyph_facts"])
    path = tmp_path / "glyph-facts.json"
    path.write_text(json.dumps(facts))
    font = tmp_path / "Senior-Regular.otf"
    font.write_bytes(
        (Path(__file__).resolve().parent / "review" / "fixtures" / "mini" / "Senior-Regular.otf").read_bytes()
    )
    letters = [chr(rune.codepoint) for rune in kernable_spec().runes.values() if rune.codepoint]
    texts = [first + second for first in letters for second in letters]
    answer = pins_exec.check_texts(font, [pins_exec.TextRequest(text) for text in texts], glyph_facts=path)
    described = [name for name in answer.glyphs if name in facts["glyphs"]]
    # Every two letters of the mini alphabet shape glyphs whose entries carry each kind of fact.
    assert {kind for name in described for kind in facts["glyphs"][name]} == {"traits", "bitmap", "isolated"}
    for name in described:
        entry = facts["glyphs"][name]
        assert answer.glyphs[name].facts == pins_exec.GlyphFacts(
            traits=frozenset(entry.get("traits", ())),
            bitmap=entry.get("bitmap"),
            isolated=entry.get("isolated", False),
        ), name


def test_an_allow_list_blesses_what_it_names(builds):
    """An allow-list that names every finding of the mini fixture, beside the reviewed list's entries, which name findings of the real letters, blesses each and leaves no error. The fixture's own findings are taken from a run without a list: its letters' records are not the rune files', so the reviewed list need not name them."""
    spec = kernable_spec()
    found = {defect.signature for defect in _chain(spec, builds["kernable"]).errors}
    reviewed = defects.read_allow(chain_runs.CONTACT_ALLOW_YAML)
    allow = found | reviewed
    assert reviewed - found
    chain = _chain(spec, builds["kernable"], allow=allow)
    assert chain.blessed and not chain.errors
    assert chain.summary["notes"][0].endswith(f"{len(chain.blessed)} blessed")
    blessed = {defect.signature for defect in chain.blessed}
    assert chain.summary["unmatched_allows"] == sorted(allow - blessed)
    assert chain.summary["notes"][1:] == [
        f"{len(allow - blessed)} of {len(allow)} allow-list signatures match no finding"
    ]


def test_the_mini_fixture_s_live_isolated_exit_refuses_the_kern_stage(builds):
    with pytest.raises(kern.KernInternalError, match="qsMay.ss10 copies qsMay.loop.ex-y5"):
        _chain(fixtures.mini_spec(), builds["mini"])


def test_cosmetic_sets_variation_sequences_and_kern_records_reach_the_answer(builds):
    """A cosmetic set redraws ·It's and ·Pea's unjoined cells; the variation sequences select a settled cell, a cell drawn for them and a base drawing, skip a font other than Senior and a rune the spec does not model; and kern records move breaks, one deep enough to overlap, which E-CONTACT reports at its kern, for the cells' own glyphs and for their cosmetic copies."""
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
    chain = _chain(spec, builds["kernable"])
    assert len(chain.glyphs["cosmetic"]) >= 2 and chain.cosmetic_substitutions.keys() == {"ss06"}
    assert set(chain.cosmetic_sources) == {record.name for record in chain.glyphs["cosmetic"].values()}
    drawn = {entry["drawn"] for entry in chain.summary["variation_sequences"]}
    assert drawn == {"settled cell", "unjoined cell", "base drawing"}
    assert set(chain.variation_sequences) == {0xFE00, 0xFE01}
    overlaps = {
        defect.signature for defect in chain.errors if re.search(r":overlap:px\d+:kern-2$", defect.signature)
    }
    assert any(".ss06" in signature for signature in overlaps)
    assert any(".ss06" not in signature for signature in overlaps)
    _draws_as_the_chain_mints(spec, builds["kernable"], chain)
    resolution = _resolves_as_the_review_server_does(spec, builds["kernable"], chain)
    _kerned_breaks_as_the_review_server_checks_them(spec, builds["kernable"], chain)
    allow = overlaps | {defect.signature for defect in chain.errors if ":touch:" in defect.signature}
    _kerned_breaks_as_the_review_server_checks_them(
        spec, builds["kernable"], _chain(spec, builds["kernable"], allow=allow), allow
    )
    assert {pair.by for pair in resolution.pairs} >= {-2, -1, 1}


def test_the_marked_alphabet_s_marks_groups_and_inherited_records_reach_the_answer(builds, tmp_path):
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
    chain = _chain(spec, builds["marked"], configs=MARKED_CONFIGS)
    assert "(inherited)" in chain.texts["kern_tsv"] and "kern_groups.both.kern[0]" in chain.texts["kern_tsv"]
    assert "period" in json.loads(chain.texts["kern_classes"])["leading"]
    _resolves_as_the_review_server_does(spec, builds["marked"], chain)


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
def test_each_defect_gate_s_findings_reach_the_summary_and_a_bless_moves_them(builds, case):
    """Each gate fires on an edit of what it alone reads, the tables unchanged, and its findings reach the summary's defect fields, an error under `defect_errors` and a flag under `defect_flags`; blessing a finding's signature moves it to the blessed findings."""
    edit, codes, kind = GEOMETRY[case]
    spec = edit(kernable_spec())
    chain = _chain(spec, builds["kernable"])
    assert codes <= _codes(chain, kind)
    first = next(defect for defect in getattr(chain, kind) if defect.code in codes)
    field = "defect_errors" if kind == "errors" else "defect_flags"
    assert f"{first.code} {first.signature}: {first.message}" in chain.summary[field]
    blessed = _chain(spec, builds["kernable"], allow={first.signature})
    assert first in blessed.blessed and first not in getattr(blessed, kind)


REFUSALS = {
    "E-KERN-UNMATCHED": (_record("qsIt", -1, 0, family=("qsTea",), exit="top"),),
    "E-KERN-INCOMPARABLE": (
        _record("qsIt", -1, 0, family=("qsTea",)),
        _record("qsIt", -2, 1, family=("qsTea",), klass="can-enter-at-baseline"),
    ),
    "E-KERN-NARROWER": (_record("qsIt", -1, 0, family=("qsTea",), entry="baseline"),),
}


@pytest.mark.parametrize("code", REFUSALS)
def test_an_authoring_error_refuses_the_kern_stage_as_kern_error(builds, code):
    with pytest.raises(kern.KernError) as caught:
        _chain(_with_kern(kernable_spec(), "qsIt", *REFUSALS[code]), builds["kernable"])
    assert caught.value.issues[0][0] == code
    assert str(caught.value).startswith(f"{code}: ")


def test_a_join_row_that_breaks_a_live_junction_refuses_the_kern_stage_as_kern_internal_error(
    builds, tmp_path
):
    """A join row turned into a break between two cells that join breaks the invariant the stage rests on."""
    joins = table_module.joins_path(builds["kernable"]).read_text().splitlines(keepends=True)
    at = next(at for at, line in enumerate(joins) if at > 1 and line.split("\t")[2] != "break")
    left, right, _junction, extension, under = joins[at].split("\t")
    joins[at] = "\t".join((left, right, "break", extension, under))
    broken = tmp_path / table_module.joins_path(tmp_path).name
    broken.write_text("".join(joins))
    with pytest.raises(kern.KernInternalError, match="exactly when"):
        _chain(kernable_spec(), builds["kernable"], joins=broken)


def test_a_stamp_the_heads_do_not_carry_is_refused(builds):
    """The program's message names the head and both stamps."""
    with pytest.raises(
        ams_program.RunError,
        match='stamped "glyph-chain-exec" where the build is stamped "another-stamp"',
    ):
        chain_runs.glyph_chain(kernable_spec(), builds["kernable"], "another-stamp")
