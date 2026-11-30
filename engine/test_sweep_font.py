"""`ams-sweep sweep-font` (`engine/sweep-rs/src/sweep.rs`) against `conform._conformance_config`. Over a mini font compiled from the crate's own tables, with the kern lookup, two ligatures, the ZWNJ lock, the space and the namer dot, each unit the binary sweeps (`sweep_exec.sweep_font`) must return the result the Python sweep returns for the same unit with no settle memo, field by field and in the same order: the texts and shaping runs, the divergence counts by kind, where each kind first appears, the exemplars, and the comparison modes. It must on the font as built, where both find nothing, and on inputs perturbed to raise each divergence kind, each perturbation given to both sweeps alike: the minted names, the anchors, the kern assignment, and a font whose substitutions double a letter before a space. `make conform-deep`'s runner, run over the same font with its settlement units in the binary and the overlay in a spawn process, must merge each configuration's units to the Python sweep's whole-configuration result."""

import dataclasses
import json
from types import SimpleNamespace

import pytest

from engine.pipeline import (
    compile_font,
    conform,
    emit_gpos,
    emit_gsub,
    fixtures,
    geometry,
    kern,
    kernel_exec,
    run_build,
    settle,
)
from engine.pipeline.model import KernBlock, KernFollower, KernRecord
from engine.pipeline.run_build_gates import sweep_units
from engine.pipeline.shapers import Shaper
from engine.tools import deep_sweep, sweep_exec

CONFIGS = ("default", "ss03")
KERN_RECORDS = {
    "qsPea": (KernRecord(rune="qsPea", right=KernFollower(family=("qsIt", "qsLow", "qsDay")), by=-1),),
    "qsIt": (KernRecord(rune="qsIt", right=KernFollower(family=("qsPea",)), by=-1),),
}
MAX_LENGTH = 3


def _doubling_fea(glyph_order) -> str:
    """Substitutions appended after every lookup the font has: each letter glyph before a space becomes two of itself. Shaped whole, a text holds one glyph more than its settled stream; shaped split at the space, its first segment does not, so the two shapings differ in count too."""
    letters = [
        name
        for name in glyph_order
        if name != ".notdef" and name not in conform.BOUNDARY_GLYPH_NAMES and name != "uni200C"
    ]
    doubled = "\n".join(f"    sub {name} by {name} {name};" for name in letters)
    return (
        f"@SWEEP_LETTERS = [{' '.join(letters)}];\n"
        f"lookup sweep_double {{\n{doubled}\n}} sweep_double;\n"
        "feature calt {\n    sub @SWEEP_LETTERS' lookup sweep_double space;\n} calt;\n"
    )


@pytest.fixture(scope="module")
def mini(tmp_path_factory):
    """The mini fixture with two kern records, its tables built by the crate for `default` and ss03, compiled with the kern lookup as run_build compiles the shipped font, and compiled again with `_doubling_fea` appended."""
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
    tables: dict[str, tuple] = {
        config: kernel_exec.build_tables(spec, conform.features_for_config(config)) for config in CONFIGS
    }
    cell_glyphs = run_build.mint_cell_glyphs(spec, tables)
    bare, copies, ss10_copies = run_build.mint_raw_glyphs(spec)
    dots = run_build.namer_dot_glyphs()
    sources = {
        name: copy
        for name, copy in ss10_copies.items()
        if geometry.isolated_cell(spec, name).entry is None
        and geometry.isolated_cell(spec, name).exit is None
    }
    resolution = kern.resolve(spec, tables, cell_glyphs, sources)
    plan = emit_gpos.kern_plan(resolution, cell_glyphs)
    curs_glyphs = {**cell_glyphs, **bare, **copies}
    gsub_plan = emit_gsub.emit_gsub(spec, tables, glyphs={**cell_glyphs, **bare}, ss10_copies=ss10_copies)
    fea = gsub_plan.fea_text + "\n" + emit_gpos.emit_gpos(curs_glyphs, spec=spec, kern=plan)
    directory = tmp_path_factory.mktemp("sweep-font")
    font = compile_font.build_font({**curs_glyphs, **dots}, fea, directory / "SeniorSweep.otf")
    doubled = compile_font.build_font(
        {**curs_glyphs, **dots},
        fea + "\n" + _doubling_fea(Shaper(font).tt.getGlyphOrder()),
        directory / "SeniorDoubled.otf",
    )
    kern.write_classes(resolution, cell_glyphs, directory)
    return SimpleNamespace(
        spec=spec,
        font=font,
        doubled=doubled,
        glyphs=cell_glyphs,
        sides=conform.load_kern_sides(directory / kern.KERN_CLASSES_JSON),
        guard=kernel_exec.guard_sweep(spec),
    )


def _python(mini, glyphs, sides, font, config, **unit) -> conform.ConformanceConfigResult:
    spec = mini.spec
    return conform._conformance_config(
        Shaper(font),
        spec,
        config,
        conform.spec_alphabet(spec),
        conform.splitting_boundary_chars(spec),
        {cell: record.name for cell, record in (glyphs or {}).items()},
        (
            conform.anchors_in_font_units({record.name: record for record in glyphs.values()})
            if glyphs
            else None
        ),
        unit.pop("max_length", MAX_LENGTH),
        mini.guard,
        kern_sides=sides,
        **unit,
    )


def _rust(mini, facts, font, config, **unit) -> conform.ConformanceConfigResult:
    return sweep_exec.sweep_font(mini.spec, facts, font, config, unit.pop("max_length", MAX_LENGTH), **unit)


def _same(rust: conform.ConformanceConfigResult, python: conform.ConformanceConfigResult) -> None:
    """The two results are equal field by field, and their kinds come in the same order."""
    assert rust == python
    assert list(rust.divergences_by_kind) == list(python.divergences_by_kind)
    assert list(rust.first_seen) == list(python.first_seen)


def _swept_alike(
    mini, tmp_path, glyphs, sides, font, config="default", **unit
) -> conform.ConformanceConfigResult:
    """Sweep one unit both ways over the same inputs, hold the results equal, and return the Python one."""
    facts = sweep_exec.sweep_facts(tmp_path / "facts.json", font, mini.spec, glyphs, sides)
    python = _python(mini, glyphs, sides, font, config, **dict(unit))
    _same(_rust(mini, facts, font, config, **dict(unit)), python)
    return python


class TestTheBuiltFont:
    def test_every_unit_of_default_sweeps_as_the_python_unit_does(self, mini, tmp_path):
        """Each unit of `default`, the texts ending in one symbol, gives the Python unit's result, under no window ceiling, a ceiling that releases now and then, and one that releases before every text. Both find no divergence on the font as built, and the units' merge is the whole configuration's result, whose texts reach both ligatures, the ZWNJ, the space and the namer dot."""
        spec = mini.spec
        facts = sweep_exec.sweep_facts(tmp_path / "facts.json", mini.font, spec, mini.glyphs, mini.sides)
        alphabet = conform.spec_alphabet(spec)
        units = []
        for position, last in enumerate(alphabet):
            ceiling = (None, 7, 1)[position % 3]
            python = _python(
                mini, mini.glyphs, mini.sides, mini.font, "default", last=last, max_windows=ceiling
            )
            rust = _rust(mini, facts, mini.font, "default", last=last, max_windows=ceiling)
            _same(rust, python)
            assert rust.sequences == sum(len(alphabet) ** (length - 1) for length in range(1, MAX_LENGTH + 1))
            assert rust.divergences_by_kind == {}
            units.append(rust)
        whole = _python(mini, mini.glyphs, mini.sides, mini.font, "default")
        _same(_rust(mini, facts, mini.font, "default"), whole)
        _same(conform.merge_unit_results("default", units), whole)
        assert (
            whole.sequences
            == whole.shaping_runs
            == sum(len(alphabet) ** length for length in range(1, MAX_LENGTH + 1))
        )

    def test_a_unit_with_trigger_letters_and_a_deeper_unit_sweep_alike(self, mini, tmp_path):
        """A unit of ss03 that shapes only the texts holding a letter ss03 renames, and a unit of `default` one letter deeper, sweep alike."""
        spec = mini.spec
        triggers = conform.trigger_letters(spec, conform.renamed_runes(spec, "ss03"))
        assert triggers
        alphabet = conform.spec_alphabet(spec)
        for last in (alphabet[0], sorted(triggers)[0]):
            swept = _swept_alike(
                mini, tmp_path, mini.glyphs, mini.sides, mini.font, "ss03", last=last, triggers=triggers
            )
            assert 0 < swept.sequences
        deeper = _swept_alike(
            mini, tmp_path, mini.glyphs, mini.sides, mini.font, last=alphabet[3], max_length=4, max_windows=50
        )
        assert deeper.sequences == sum(len(alphabet) ** length for length in range(4))

    def test_progress_counts_the_texts_shaped_after_each_length(self, mini, tmp_path):
        """The binary reports its count of texts shaped where the Python unit does: after each length's texts, none of the mini font's lengths filling a chunk."""
        facts = sweep_exec.sweep_facts(tmp_path / "facts.json", mini.font, mini.spec, mini.glyphs, mini.sides)
        last = conform.spec_alphabet(mini.spec)[5]
        reported: list[int] = []
        expected: list[int] = []
        _rust(mini, facts, mini.font, "default", last=last, progress=reported.append)
        _python(mini, mini.glyphs, mini.sides, mini.font, "default", last=last, progress=expected.append)
        assert reported == expected == [1, 13, 157]


class TestPerturbedInputs:
    """Each perturbation goes to both sweeps, and each raises the divergence kinds it names in both, with the same counts, the same first appearances and the same exemplars."""

    def test_a_minted_name_that_is_not_the_fonts_diverges_by_name(self, mini, tmp_path):
        spec = mini.spec
        cell = min(
            (cell for cell in mini.glyphs if cell.rune == "qsTea"),
            key=lambda cell: settle.cell_label(spec, cell),
        )
        glyphs = dict(mini.glyphs)
        glyphs[cell] = dataclasses.replace(glyphs[cell], name="qsTea.misnamed")
        swept = _swept_alike(mini, tmp_path, glyphs, mini.sides, mini.font)
        assert "name" in swept.divergences_by_kind
        assert any(exemplar.divergence.expected == "qsTea.misnamed" for exemplar in swept.exemplars)

    def test_an_exit_anchor_a_pixel_off_diverges_by_a_gap(self, mini, tmp_path):
        glyphs = {
            cell: (
                record
                if record.exit is None
                else dataclasses.replace(record, exit=(record.exit[0] + 1, record.exit[1]))
            )
            for cell, record in mini.glyphs.items()
        }
        swept = _swept_alike(mini, tmp_path, glyphs, mini.sides, mini.font)
        assert "gap" in swept.divergences_by_kind
        assert len(swept.exemplars) == conform.EXEMPLAR_LIMIT

    def test_a_kern_assignment_with_every_value_zero_diverges_by_kern_and_split(self, mini, tmp_path):
        sides = conform.KernSides(
            mini.sides.leading, mini.sides.following, {pair: 0 for pair in mini.sides.values}
        )
        for last in (None, chr(0xE650)):
            swept = _swept_alike(mini, tmp_path, mini.glyphs, sides, mini.font, last=last)
            assert {"kern", "split"} <= set(swept.divergences_by_kind)

    def test_a_kern_assignment_with_no_leading_sides_diverges_by_kern_side(self, mini, tmp_path):
        sides = conform.KernSides({}, mini.sides.following, mini.sides.values)
        swept = _swept_alike(mini, tmp_path, mini.glyphs, sides, mini.font)
        assert "kern-side" in swept.divergences_by_kind

    def test_a_font_that_doubles_a_letter_before_a_space_diverges_by_length_and_split_length(
        self, mini, tmp_path
    ):
        swept = _swept_alike(mini, tmp_path, mini.glyphs, mini.sides, mini.doubled)
        assert {"length", "split-length"} <= set(swept.divergences_by_kind)
        unit = _swept_alike(mini, tmp_path, mini.glyphs, mini.sides, mini.doubled, last=" ", max_windows=3)
        assert {"length", "split-length"} <= set(unit.divergences_by_kind)

    def test_no_kern_assignment_checks_no_kerned_advance(self, mini, tmp_path):
        """Without the kern assignment neither sweep checks a break's advance, and neither takes a kern off a slot across a ZWNJ, so the kerned font diverges by split in both, and by nothing else."""
        swept = _swept_alike(mini, tmp_path, mini.glyphs, None, mini.font, last=chr(0xE650))
        assert set(swept.divergences_by_kind) == {"split"}


class TestTheDeepSweepRunner:
    def test_the_deep_sweeps_units_merge_to_each_configurations_whole_result(self, mini, tmp_path):
        """`make conform-deep`'s runner (`deep_sweep._run_units` over `deep_sweep.unit_tasks`), three units at a time, over every unit of `default`, every unit of ss03 shaping only the texts that name a rune ss03 renames, each a real `ams-sweep` process on a thread, and the ss10 overlay whole in a real spawn process. Each configuration's units merge to the result `conform._conformance_config` gives the whole configuration, and every configuration records a unit peak the reap or the worker read."""
        spec = mini.spec
        alphabet = conform.spec_alphabet(spec)
        triggers = conform.trigger_letters(spec, conform.renamed_runes(spec, "ss03"))
        units = tuple(
            unit
            for unit in sweep_units(alphabet, MAX_LENGTH, {"ss03": triggers})
            if unit.config in ("ss10", *CONFIGS)
        )
        assert [unit.config for unit in units[:1]] == ["ss10"]
        facts = sweep_exec.sweep_facts(tmp_path / "facts.json", mini.font, spec, mini.glyphs, mini.sides)
        task = deep_sweep.unit_tasks(
            spec,
            mini.glyphs,
            mini.sides,
            units,
            mini.font,
            facts,
            MAX_LENGTH,
            mini.guard,
            deep_sweep.DEEP_SWEEP_MEMO_WINDOWS,
        )
        assert not isinstance(task(0), deep_sweep.OnThread)
        assert all(isinstance(task(slot), deep_sweep.OnThread) for slot in range(1, len(units)))
        collected, peaks = deep_sweep._run_units(units, 3, 60.0, task)
        for config in ("ss10", *CONFIGS):
            merged = conform.merge_unit_results(
                config, [collected[slot] for slot, unit in enumerate(units) if unit.config == config]
            )
            whole = _python(
                mini,
                mini.glyphs,
                mini.sides,
                mini.font,
                config,
                triggers=triggers if config == "ss03" else frozenset(),
            )
            _same(merged, whole)
            assert merged.sequences == sum(unit.texts for unit in units if unit.config == config) > 0
        assert set(peaks) == {"ss10", *CONFIGS} and all(peak > 0 for peak in peaks.values())


class TestTheInterface:
    def test_an_overlay_or_cosmetic_configuration_is_refused(self, mini, tmp_path):
        facts = sweep_exec.sweep_facts(tmp_path / "facts.json", mini.font, mini.spec, mini.glyphs, mini.sides)
        with pytest.raises(ValueError, match="not a settlement configuration"):
            sweep_exec.sweep_font(mini.spec, facts, mini.font, "ss10", 2)

    def test_facts_for_another_font_are_refused(self, mini, tmp_path):
        """Facts that name a glyph fewer than the font holds are another font's, and the binary refuses them with a message saying so."""
        path = sweep_exec.sweep_facts(tmp_path / "facts.json", mini.font, mini.spec, mini.glyphs, mini.sides)
        facts = json.loads(path.read_text())
        for key in ("glyphs", "advances", "outlines", "anchors"):
            facts[key] = facts[key][:-1]
        short = tmp_path / "short.json"
        short.write_text(json.dumps(facts))
        with pytest.raises(sweep_exec.SweepRunError, match="the facts are another font's"):
            sweep_exec.sweep_font(mini.spec, short, mini.font, "default", 1)

    def test_two_cells_under_one_label_with_different_names_are_refused(self, mini, tmp_path, monkeypatch):
        """The binary finds a cell's minted name by its label, so facts in which two cells share a label under different names could not be read back, and `sweep_facts` refuses to write them."""
        monkeypatch.setattr(settle, "cell_label", lambda spec, cell: "qsShared")
        with pytest.raises(ValueError, match="two cells share the label qsShared"):
            sweep_exec.sweep_facts(tmp_path / "facts.json", mini.font, mini.spec, mini.glyphs, mini.sides)
