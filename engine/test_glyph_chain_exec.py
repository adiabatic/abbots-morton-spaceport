"""Tests for the boundary between the build and the build crate's glyph chain (`engine/pipeline/glyph_chain_exec.py`, which `run_build.crate_glyph_chain` runs): the request the build writes, the answer it decodes into the records, texts and summary fields the build writes and compiles, the kern stage's resolution decoded as the review server's kern stage decodes `resolve-kern`'s (`kern.resolve`), and each way the chain refuses, raised as the build raises it: the kern stage's authoring errors (`kern.KernError`) and broken invariants (`kern.KernInternalError`), the binary's refusal of its input (`GlyphChainError`) and an answer outside the specification (`GlyphChainAnswerError`), with each defect gate's findings in the answer. What the crate mints, kerns and finds, and the texts of its messages, are held by its own tests (`engine/build-rs/tests/glyph_chain.rs` and its modules' unit tests). The Python stages that callers other than the build run are held to the crate's answer over the same builds: the minting the conformance sweep, the review server's kern routes and the scratch build run (`run_build.mint_*`), the kern resolution the review server and the kern inventory run (`kern.resolve`), and the defect gates the scratch build runs (`defects.run_gates`), so none of them describes a font other than the one the build compiles.

The builds are kernel builds of the pipeline's mini fixture and of `engine/test_kern_glyphs.py`'s marked alphabet. The mini fixture's ·May draws its x-height exit's ink in its base drawing, so its isolated cell exits live and the kern stage refuses its ss10 copy; the other cases build the fixture with that exit declined `safe`. A case that varies what the dump leaves out (kern records, cosmetic records, variation sequences, the allow-list) or what the gates alone read (drawings, anchors, bands) reads the build it varies.
"""

from __future__ import annotations

import dataclasses
import json
import re
import subprocess
import sys
import time
from collections.abc import Collection
from pathlib import Path

import pytest

from engine.pipeline import (
    build_exec,
    conform,
    defects,
    fixtures,
    glyph_chain_exec,
    kern,
    kernel_exec,
    minting,
    run_build,
    table_build_exec,
)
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

STAMP = "glyph-chain-exec"
CONFIGS = conform.SETTLEMENT_CONFIGS
# The marked alphabet's registry registers no capability set, so its one settlement configuration is `default`.
MARKED_CONFIGS = ("default",)
DOTS = glyph_chain_exec.namer_dot_glyphs()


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
        table_build_exec.build_tables(spec, built[name], inputs=STAMP)
    marked = load_marked(root / "marked-sources")
    built["marked"] = root / "marked"
    table_build_exec.build_tables(marked, built["marked"], inputs=STAMP, configs=MARKED_CONFIGS)
    return built


def _chain(
    spec: ResolvedSpec,
    build: Path,
    *,
    allow: Collection[str] = (),
    joins: dict[str, Path] | None = None,
    configs: tuple[str, ...] = CONFIGS,
) -> glyph_chain_exec.GlyphChain:
    """The chain over `configs`' tables under `build`, every file answered."""
    request = glyph_chain_exec.request_document(
        spec,
        build,
        configs,
        STAMP,
        namer_dots=DOTS,
        allow=allow,
        answered=glyph_chain_exec.ANSWERABLE,
        joins=joins,
    )
    ran = glyph_chain_exec.run(spec, request)
    assert ran.stderr == ""
    assert ran.peaks.resident is None or ran.peaks.resident > 0
    return ran.chain


def _tables(build: Path, configs: tuple[str, ...] = CONFIGS) -> dict[str, tuple]:
    return {
        config: (
            table_module.read_windows_head(build, config)[1],
            table_module.read_join_tsv(build / f"joins-{config}.tsv"),
        )
        for config in configs
    }


def _resolves_as_the_review_server_does(
    spec: ResolvedSpec, build: Path, chain: glyph_chain_exec.GlyphChain, configs: tuple[str, ...] = CONFIGS
) -> kern.KernResolution:
    """The answer's resolution, decoded (`fixtures.kern_resolution`), is the one the kernel's `resolve-kern` gives over the same tables and the crate's minted cells (`kern.resolve`), and the answered `kern.tsv` and `kern-classes.json` are that resolution's."""
    resolution = fixtures.kern_resolution(spec, chain)
    cells = chain.glyphs["cells"]
    assert resolution == kern.resolve(spec, _tables(build, configs), cells, chain.ss10_copies)
    assert chain.texts["kern_tsv"] == kern.kern_tsv(resolution)
    assert (
        chain.texts["kern_classes"] == json.dumps(kern.classes_document(resolution, cells), indent=1) + "\n"
    )
    return resolution


def _mints_as_python_does(spec: ResolvedSpec, build: Path, chain: glyph_chain_exec.GlyphChain) -> None:
    """The answer's records, group by group and in order, are the ones the Python minting gives over the same tables (`minting.mint_cell_glyphs`, `mint_raw_glyphs`, `mint_cosmetic_glyphs`, `mint_variation_glyphs`, `namer_dot_glyphs`), which the conformance sweep (`run_build_gates.run_font_conformance`), the review server's kern routes, the scratch build and the compile's and read-back's tests mint from, while the build compiles the crate's."""
    cells = minting.mint_cell_glyphs(spec, _tables(build))
    bare, copies, ss10_copies = minting.mint_raw_glyphs(spec)
    cosmetic, substitutions = fixtures.mint_cosmetic_glyphs(spec, cells)
    variation = fixtures.mint_variation_glyphs(spec, cells)
    groups = chain.glyphs
    for group, minted in (
        ("cells", cells),
        ("bare", bare),
        ("copies", copies),
        ("cosmetic", cosmetic),
        ("variation", variation.glyphs),
        ("dots", DOTS),
    ):
        assert list(groups[group].items()) == list(minted.items()), group
    assert list(chain.ss10_copies.items()) == list(ss10_copies.items())
    assert chain.cosmetic_substitutions == substitutions
    assert list(chain.variation_sequences.items()) == list(variation.sequences.items())
    assert chain.summary["variation_sequences"] == list(variation.report)


def _gates_as_python_does(
    spec: ResolvedSpec,
    build: Path,
    chain: glyph_chain_exec.GlyphChain,
    resolution: kern.KernResolution,
    allow: Collection[str] = (),
) -> None:
    """The answer's findings, in report order, are the ones the Python defect gates find over the same tables, records and kerned breaks (`defects.run_gates`)."""
    report = defects.run_gates(
        spec,
        _tables(build),
        chain.glyphs["cells"],
        allow=frozenset(allow),
        kern=resolution.member_values(),
        extra_records=resolution.realized,
    )
    assert (chain.errors, chain.flags, chain.blessed) == (
        tuple(report.errors),
        tuple(report.flags),
        tuple(report.blessed),
    )
    assert (chain.unused_records, chain.waiting_on_absent_family) == (
        tuple(report.unused_records),
        tuple(report.waiting_on_absent_family),
    )
    assert chain.summary["unmatched_allows"] == report.unmatched_allows
    assert chain.summary["notes"] == report.notes


def _codes(chain: glyph_chain_exec.GlyphChain, kind: str = "errors") -> set[str]:
    return {defect.code for defect in getattr(chain, kind)}


def _lines(found) -> list[str]:
    return [f"{defect.code} {defect.signature}: {defect.message}" for defect in found]


def test_the_kernable_mini_build_answers_the_records_texts_resolution_and_findings_a_build_writes(builds):
    """With no allow-list every contact the mini fixture's joins draw is an error, and ·May's declined exit dangles; the summary's defect fields are the findings, each as `<code> <signature>: <message>`."""
    spec = kernable_spec()
    chain = _chain(spec, builds["kernable"])
    assert len(chain.glyphs["cells"]) > 100 and chain.glyphs["dots"]
    assert list(chain.texts) == list(glyph_chain_exec.ANSWERABLE)
    assert chain.texts["kern_tsv"].startswith(kern.TSV_COMMENT)
    assert json.loads(chain.texts["glyph_facts"])["format"] == "ams-glyph-facts/1"
    _mints_as_python_does(spec, builds["kernable"], chain)
    resolution = _resolves_as_the_review_server_does(spec, builds["kernable"], chain)
    _gates_as_python_does(spec, builds["kernable"], chain, resolution)
    assert {"E-CONTACT", "E-DANGLE"} <= _codes(chain)
    assert chain.summary["defect_errors"] == _lines(chain.errors)
    assert chain.summary["defect_flags"] == _lines(chain.flags)
    assert chain.unused_records and chain.waiting_on_absent_family
    assert chain.summary["configs"] == list(CONFIGS)


def test_an_allow_list_blesses_what_it_names(builds):
    """An allow-list that names every finding of the mini fixture, beside the reviewed list's entries, which name findings of the real letters, blesses each and leaves no error. The fixture's own findings are taken from a run without a list: its letters' records are not the rune files', so the reviewed list need not name them."""
    spec = kernable_spec()
    found = {defect.signature for defect in _chain(spec, builds["kernable"]).errors}
    reviewed = defects.read_allow(run_build.CONTACT_ALLOW_YAML)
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
    _gates_as_python_does(spec, builds["kernable"], chain, fixtures.kern_resolution(spec, chain), allow)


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
    _mints_as_python_does(spec, builds["kernable"], chain)
    resolution = _resolves_as_the_review_server_does(spec, builds["kernable"], chain)
    _gates_as_python_does(spec, builds["kernable"], chain, resolution)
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
    _resolves_as_the_review_server_does(spec, builds["marked"], chain, MARKED_CONFIGS)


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
    for found, allow in ((chain, ()), (blessed, {first.signature})):
        _gates_as_python_does(spec, builds["kernable"], found, fixtures.kern_resolution(spec, found), allow)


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


def test_a_refused_kern_stage_still_shows_the_stages_the_crate_timed(builds, capsys):
    """With `timings`, the crate's `[t]` lines reach this process's stdout before its answer is decoded, so a build whose kern stage refuses still shows the read and the minting it timed."""
    spec = _with_kern(kernable_spec(), "qsIt", *REFUSALS["E-KERN-UNMATCHED"])
    request = glyph_chain_exec.request_document(
        spec, builds["kernable"], CONFIGS, STAMP, namer_dots=DOTS, allow=()
    )
    with pytest.raises(kern.KernError):
        glyph_chain_exec.run(spec, request, timings=True)
    labels = [line.split()[1] for line in capsys.readouterr().out.splitlines() if line.startswith("[t] ")]
    assert labels == ["glyph_chain_read", "glyph_minting"]


def test_a_join_row_that_breaks_a_live_junction_refuses_the_kern_stage_as_kern_internal_error(
    builds, tmp_path
):
    """A join row turned into a break between two cells that join breaks the invariant the stage rests on."""
    joins = (builds["kernable"] / "joins-default.tsv").read_text().splitlines(keepends=True)
    at = next(at for at, line in enumerate(joins) if at > 1 and line.split("\t")[2] != "break")
    left, right, _junction, extension = joins[at].split("\t")
    joins[at] = "\t".join((left, right, "break", extension))
    broken = tmp_path / "joins-default.tsv"
    broken.write_text("".join(joins))
    with pytest.raises(kern.KernInternalError, match="exactly when"):
        _chain(kernable_spec(), builds["kernable"], joins={"default": broken})


def test_a_request_the_binary_refuses_raises_its_message(builds):
    """A stamp the heads do not carry is refused by the binary, whose message names the head and both stamps."""
    request = glyph_chain_exec.request_document(
        kernable_spec(), builds["kernable"], CONFIGS, "another-stamp", namer_dots=DOTS, allow=()
    )
    with pytest.raises(
        glyph_chain_exec.GlyphChainError,
        match='stamped "glyph-chain-exec" where the build is stamped "another-stamp"',
    ):
        glyph_chain_exec.run(kernable_spec(), request)


@pytest.mark.parametrize(
    "script",
    ["", "import os\nos.close(1)\nos.close(2)\n"],
    ids=["silent", "closes-its-pipes"],
)
def test_a_binary_past_its_time_limit_is_killed_and_reaped(monkeypatch, tmp_path, script):
    """`TIMEOUT` bounds the reads and the exit alike, so a `--gates-only` pass whose binary hangs, with its pipes open or closed, ends with an error that names the limit, and the process is killed and reaped."""
    started: list[subprocess.Popen] = []

    def spawn(arguments, *, stdin):
        started.append(
            subprocess.Popen(
                [sys.executable, "-S", "-c", f"{script}import time\ntime.sleep(60)"],
                stdin=stdin,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
        )
        return started[-1]

    monkeypatch.setattr(build_exec, "ensure_built", lambda: None)
    monkeypatch.setattr(build_exec, "spawn", spawn)
    monkeypatch.setattr(kernel_exec, "_spec_dump", lambda spec: tmp_path / "spec.json")
    monkeypatch.setattr(glyph_chain_exec, "TIMEOUT", 1)
    began = time.monotonic()
    with pytest.raises(
        glyph_chain_exec.GlyphChainAnswerError, match="^the build binary gave no answer within 1 seconds"
    ):
        glyph_chain_exec.run(kernable_spec(), {"answered": []})
    assert time.monotonic() - began < 30
    assert started[0].returncode == -9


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
        "unmatched_allows": [],
        "notes": [],
        "variation_sequences": [],
    },
    "defects": {key: [] for key in glyph_chain_exec.DEFECT_KEYS},
    "texts": {},
    "resolution": {key: [] for key in glyph_chain_exec.RESOLUTION_KEYS},
}


def _decode(stdout: bytes, answered: tuple[str, ...] = ()) -> glyph_chain_exec.GlyphChain:
    return glyph_chain_exec.decode_answer(glyph_chain_exec.parse_answer(stdout), answered)


def _encoded(answer: dict) -> bytes:
    return (json.dumps(answer, separators=(",", ":")) + "\n").encode()


def test_the_summary_counts_the_rules_of_every_set_exactly_when_the_chain_was_given_the_table():
    """The table is no configuration, so its rules are counted beside the configurations' and never among them."""
    counted = _with(("summary", "every_set_rules"), 7)
    decode = glyph_chain_exec.decode_answer
    assert decode(counted, every_set_given=True).summary["every_set_rules"] == 7
    for answer, given in (
        (counted, False),
        (ANSWER, True),
        *((_with(("summary", "every_set_rules"), count), True) for count in (-1, True, None)),
    ):
        with pytest.raises(glyph_chain_exec.GlyphChainAnswerError, match="every_set_rules"):
            decode(answer, every_set_given=given)


def test_an_answer_without_a_text_the_request_asked_for_is_refused():
    """The answer carries exactly the texts its request's `answered` names, so a build never writes a file the answer left out, nor one it did not ask for."""
    texts = {"kern_tsv": "", "kern_classes": ""}
    assert list(_decode(_encoded(_with(("texts",), texts)), ("kern_tsv", "kern_classes")).texts) == [
        "kern_tsv",
        "kern_classes",
    ]
    for answered in (("kern_tsv", "kern_classes", "glyph_facts"), ("kern_tsv",), ()):
        with pytest.raises(glyph_chain_exec.GlyphChainAnswerError, match="texts for other files"):
            _decode(_encoded(_with(("texts",), texts)), answered)


def test_an_answer_with_a_field_twice_is_refused():
    """A plain read keeps the last of two fields of one name, so a finding given first and an empty list after it would read as none."""
    empty = b'"defect_errors":[]'
    twice = _encoded(ANSWER).replace(empty, b'"defect_errors":["collision"],' + empty)
    assert twice != _encoded(ANSWER)
    with pytest.raises(glyph_chain_exec.GlyphChainAnswerError, match="holds a key twice"):
        _decode(twice)


def test_the_decoder_reads_the_answer_and_the_kern_stage_s_refusals():
    assert _decode(_encoded(ANSWER)).glyphs["cells"] == {}
    issues = {"format": glyph_chain_exec.ANSWER_FORMAT, "kern_issues": [["E-KERN-UNMATCHED", "a message"]]}
    with pytest.raises(kern.KernError) as caught:
        _decode(_encoded(issues))
    assert caught.value.issues == (("E-KERN-UNMATCHED", "a message"),)
    internal = {"format": glyph_chain_exec.ANSWER_FORMAT, "kern_internal": "a message"}
    with pytest.raises(kern.KernInternalError, match="a message"):
        _decode(_encoded(internal))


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
    "a count below zero": _with(("summary", "total_glyphs"), -1),
    "a rule count below zero": {
        **ANSWER,
        "summary": {**ANSWER["summary"], "configs": ["default"], "rules_per_config": {"default": -1}},
    },
    "a finding of two fields": _with(("defects", "errors"), [["E-ANCHOR", "anchor:x:entry"]]),
    "a resolution with a key missing": _with(("resolution",), {"configs": []}),
    "no kern issue": {"format": glyph_chain_exec.ANSWER_FORMAT, "kern_issues": []},
    "a source that is no cell": _with(("ss10_sources",), {"qsIt.ss10": ["qsIt", "sole"]}),
    "texts out of order": _with(("texts",), {"glyph_facts": "", "kern_classes": ""}),
    "a text no request can ask for": _with(("texts",), {"summary": ""}),
    "an issue of three fields": {
        "format": glyph_chain_exec.ANSWER_FORMAT,
        "kern_issues": [["E-KERN-UNMATCHED", "a message", "more"]],
    },
    "a code point twice in one selector": _with(
        ("variation_sequences",), [[0xFE00, [[0xE650, "qsPea.full"], [0xE650, "qsPea.half"]]]]
    ),
}


@pytest.mark.parametrize("case", BROKEN)
def test_the_decoder_refuses_an_answer_outside_the_specification(case):
    with pytest.raises(glyph_chain_exec.GlyphChainAnswerError):
        _decode(_encoded(BROKEN[case]))
    assert _decode(
        _encoded(_with(("glyphs", "cells"), [{"cell": ["qsIt", "sole", None, None, []], "record": RECORD}]))
    ).glyphs["cells"]
