"""`ams-sweep sweep-font` (`engine/sweep-rs/src/sweep.rs`) against `conform._conformance_config` and against the Python targeted unit (`_python_texts`). Over a mini font compiled from the crate's own tables, with the kern lookup, two ligatures, the ZWNJ lock, the space and the namer dot, each unit the binary sweeps (`sweep_exec.sweep_font`) must return the result the Python sweep returns for the same unit with no settle memo, field by field and in the same order: the texts and shaping runs, the divergence counts by kind, where each kind first appears, the exemplars, and the comparison modes. That holds for an exhaustive unit, every text up to a maximum length, and for a list of texts, as `make conform-deep ARGS='--targeted'` sweeps one. It must on the font as built, where both find nothing, and on inputs perturbed to raise each divergence kind, each perturbation given to both sweeps alike: the minted names, the anchors, the kern assignment, and a font whose substitutions double a letter before a space. `make conform-deep`'s runner, run over the same font with its settlement units in the binary and the overlay in a spawn process, must merge each configuration's units to the Python sweep's whole-configuration result, and its targeted runner each configuration's listed units to one Python walk over the configuration's texts."""

import dataclasses
import itertools
import json
import random
import shutil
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


def _python_texts(
    mini, glyphs, sides, font, config, texts, max_windows=None
) -> conform.ConformanceConfigResult:
    """The reference a list of texts is held to, which restates the Python targeted unit: the targeted sweep's per-text loop built from `conform._SettledWindowWalk` and the `conform.check_*` functions. It settles `texts` in order through a `conform._SettledWindowWalk` over the configuration's features with no settle memo and no promotion, whose horizon is the longest of the texts and whose windows are released before they pass `max_windows`, `conform.TEXT_CHUNK` texts to a `walk_many`. It shapes each text and gives it `conform.check_split_buffer` where it holds a splitter, then `conform.check_glyph_names`, then `conform.check_join_gaps` given a glyph inventory, then `conform.check_break_advances` given `sides`, into a `conform.DivergenceTally` over the alphabet, counting the texts after each chunk. An empty list gives an empty result."""
    spec = mini.spec
    result = conform.ConformanceConfigResult(config=config)
    if not texts:
        return result
    shaper = Shaper(font)
    features = conform.features_for_config(config)
    splitters = conform.splitting_boundary_chars(spec)
    anchors_of = (
        conform.anchors_in_font_units({record.name: record for record in glyphs.values()}) if glyphs else None
    )
    divergences = conform.DivergenceTally(result, conform.spec_alphabet(spec))
    modes: set[str] = set()
    walker = conform._SettledWindowWalk(
        spec,
        features,
        {cell: record.name for cell, record in (glyphs or {}).items()},
        mini.guard,
        promote=False,
        horizon=max(map(len, texts)),
        max_windows=max_windows,
    )
    for start in range(0, len(texts), conform.TEXT_CHUNK):
        chunk = texts[start : start + conform.TEXT_CHUNK]
        for text, (_settled, names) in zip(chunk, walker.walk_many(chunk)):
            shaped = shaper.shape(text, features)
            result.shaping_runs += 1
            if splitters.intersection(text):
                conform.check_split_buffer(
                    text, config, features, shaper, shaped, divergences, splitters, sides
                )
            conform.check_glyph_names(text, config, shaped, names, divergences, modes)
            if anchors_of is not None:
                conform.check_join_gaps(text, config, shaper, shaped, anchors_of, divergences)
            if sides is not None:
                conform.check_break_advances(text, config, shaper, shaped, anchors_of, sides, divergences)
        result.sequences += len(chunk)
    result.modes = sorted(modes)
    return result


def _listed_alike(
    mini, tmp_path, glyphs, sides, font, texts, config="default", max_windows=None
) -> conform.ConformanceConfigResult:
    """Sweep one list of texts in the binary and through `_python_texts` over the same inputs, hold the results equal, and return the Python one."""
    facts = sweep_exec.sweep_facts(tmp_path / "facts.json", font, mini.spec, glyphs, sides)
    python = _python_texts(mini, glyphs, sides, font, config, texts, max_windows)
    rust = sweep_exec.sweep_font(mini.spec, facts, font, config, texts=texts, max_windows=max_windows)
    _same(rust, python)
    return python


ZWNJ = "‌"


def _listed_texts(spec) -> list[str]:
    """A list of texts such as a targeted unit holds, in no sorted order: every text of one or two symbols; every prefix of three to seven symbols of one long text, so texts share prefixes; each ligature's sequence after and before each symbol, across a ZWNJ, between spaces, and with a ZWNJ inside it; texts of three to seven symbols drawn with a fixed seed; and one text listed twice, apart."""
    alphabet = conform.spec_alphabet(spec)
    assert ZWNJ in alphabet and " " in alphabet
    ligatures = [
        "".join(chr(spec.runes[part].codepoint) for part in rune.sequence)
        for rune in spec.runes.values()
        if rune.sequence
    ]
    assert len(ligatures) == 2
    draw = random.Random(4_096)
    texts = ["".join(combo) for length in (1, 2) for combo in itertools.product(alphabet, repeat=length)]
    long = "".join(draw.choice(alphabet) for _ in range(7))
    texts += [long[:end] for end in range(3, 8)]
    for ligature in ligatures:
        texts += [symbol + ligature for symbol in alphabet] + [ligature + symbol for symbol in alphabet]
        texts += [ligature + ZWNJ + ligature, " " + ligature + " ", ligature[0] + ZWNJ + ligature[1:]]
    texts += ["".join(draw.choices(alphabet, k=draw.randint(3, 7))) for _ in range(200)]
    texts = list(dict.fromkeys(texts))
    draw.shuffle(texts)
    texts.insert(len(texts) // 2, texts[3])
    return texts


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


class TestTheTextList:
    """`sweep-font` over a list of texts (`sweep_exec.sweep_font` with `texts`) gives the result `_python_texts` gives for the same list, on the font as built and on each perturbation `TestPerturbedInputs` gives both sweeps, with the same counts, the same first appearances in the list's order and the same exemplars, each ranked by its symbols and not by its place in the list."""

    def test_a_list_sweeps_as_the_python_targeted_unit_does(self, mini, tmp_path):
        """The mixed list of `_listed_texts`, out of sorted order, sweeps alike under no window ceiling, one that releases now and then, and one that releases before every text, and finds no divergence on the font as built; so does the same list in the order `targeted_units` sorts a unit's texts, under ss03, and its texts of at most three symbols, whose horizon is shorter."""
        spec = mini.spec
        texts = _listed_texts(spec)
        assert texts != sorted(texts, key=deep_sweep._sweep_key(conform.spec_alphabet(spec)))
        for ceiling in (None, 7, 1):
            swept = _listed_alike(
                mini, tmp_path, mini.glyphs, mini.sides, mini.font, texts, max_windows=ceiling
            )
            assert swept.sequences == swept.shaping_runs == len(texts)
            assert swept.divergences_by_kind == {}
        ordered = sorted(set(texts), key=deep_sweep._sweep_key(conform.spec_alphabet(spec)))
        _listed_alike(mini, tmp_path, mini.glyphs, mini.sides, mini.font, ordered, config="ss03")
        short = [text for text in texts if len(text) <= 3]
        assert len(short) < len(texts)
        _listed_alike(mini, tmp_path, mini.glyphs, mini.sides, mini.font, short, max_windows=5)

    def test_each_perturbation_diverges_alike_over_a_list(self, mini, tmp_path):
        """Each perturbation of `TestPerturbedInputs` raises the kinds it names over the mixed list in both sweeps, with the same counts, first appearances and exemplars: a misnamed minted name by name, an exit anchor a pixel off by a gap, every kern value zero by kern and split, no leading sides by kern side, a font that doubles a letter before a space by length and split length, and no kern assignment by split alone."""
        spec = mini.spec
        texts = _listed_texts(spec)
        cell = min(
            (cell for cell in mini.glyphs if cell.rune == "qsTea"),
            key=lambda cell: settle.cell_label(spec, cell),
        )
        misnamed = dict(mini.glyphs)
        misnamed[cell] = dataclasses.replace(misnamed[cell], name="qsTea.misnamed")
        shifted = {
            cell: (
                record
                if record.exit is None
                else dataclasses.replace(record, exit=(record.exit[0] + 1, record.exit[1]))
            )
            for cell, record in mini.glyphs.items()
        }
        zeroed = conform.KernSides(
            mini.sides.leading, mini.sides.following, {pair: 0 for pair in mini.sides.values}
        )
        unled = conform.KernSides({}, mini.sides.following, mini.sides.values)
        for glyphs, sides, font, kinds, exact in (
            (misnamed, mini.sides, mini.font, {"name"}, False),
            (shifted, mini.sides, mini.font, {"gap"}, False),
            (mini.glyphs, zeroed, mini.font, {"kern", "split"}, False),
            (mini.glyphs, unled, mini.font, {"kern-side"}, False),
            (mini.glyphs, mini.sides, mini.doubled, {"length", "split-length"}, False),
            (mini.glyphs, None, mini.font, {"split"}, True),
        ):
            swept = _listed_alike(mini, tmp_path, glyphs, sides, font, texts, max_windows=11)
            found = set(swept.divergences_by_kind)
            assert (found == kinds) if exact else (kinds <= found), (kinds, found)
            if glyphs is shifted:
                assert len(swept.exemplars) == conform.EXEMPLAR_LIMIT

    def test_progress_counts_a_lists_texts_once_it_is_swept(self, mini, tmp_path):
        """A list shorter than a chunk reports its count once, after its last text."""
        facts = sweep_exec.sweep_facts(tmp_path / "facts.json", mini.font, mini.spec, mini.glyphs, mini.sides)
        texts = _listed_texts(mini.spec)
        reported: list[int] = []
        sweep_exec.sweep_font(mini.spec, facts, mini.font, "default", texts=texts, progress=reported.append)
        assert reported == [len(texts)]


class TestTheTargetedRunner:
    def test_each_configurations_listed_units_merge_to_one_walk_over_its_texts(
        self, mini, tmp_path, monkeypatch
    ):
        """`make conform-deep ARGS='--targeted'`'s runner (`deep_sweep.run_targeted`), three units at a time, over listed units of `default` and of ss03 cut by `targeted_units`, each a real `ams-sweep` process on a thread over the font as `run_targeted` finds it in the build's output directory, with every exit anchor a pixel off so every configuration diverges. Its summary, and the summary file it writes, are the ones one Python walk over each configuration's texts in sweep order gives, merged as it merges them, and each configuration with units records a unit peak the reap read."""
        spec = mini.spec
        alphabet = conform.spec_alphabet(spec)
        glyphs = {
            cell: (
                record
                if record.exit is None
                else dataclasses.replace(record, exit=(record.exit[0] + 1, record.exit[1]))
            )
            for cell, record in mini.glyphs.items()
        }
        listed = list(dict.fromkeys(_listed_texts(spec)))
        groups = {
            "default": tuple((text,) for text in listed),
            "ss03": tuple((text,) for text in listed[::3]),
        }
        units, slices = deep_sweep.targeted_units(alphabet, groups, unit_texts=60)
        assert len(units) > 3 and {unit.config for unit in units} == {"default", "ss03"}
        texts = deep_sweep.TargetedTexts(
            groups=groups,
            rules={config: 0 for config in conform.SETTLEMENT_CONFIGS},
            guards={config: 0 for config in conform.SETTLEMENT_CONFIGS},
        )
        plan = deep_sweep.TargetedPlan(
            spec, glyphs, texts, units, slices, deep_sweep.DEEP_SWEEP_MEMO_WINDOWS, mini.sides
        )
        monkeypatch.setattr(deep_sweep.run_build, "OUT_DIR", tmp_path)
        font = tmp_path / "Senior-Regular.otf"
        shutil.copyfile(mini.font, font)
        summary, peaks = deep_sweep.run_targeted(plan, 3, report_every=60.0)
        key = deep_sweep._sweep_key(alphabet)
        results = [
            _python_texts(
                mini,
                glyphs,
                mini.sides,
                font,
                config,
                sorted((text for group in groups.get(config, ()) for text in group), key=key),
            )
            for config in conform.SETTLEMENT_CONFIGS
        ]
        report = conform.merge_conformance_results(font, results)
        report.sequences = sum(result.sequences for result in results)
        assert summary == deep_sweep._summary(report, results)
        assert summary["divergences"] > 0 and len(summary["divergence_exemplars"]) == conform.EXEMPLAR_LIMIT
        report.write(tmp_path / "reference.json")
        assert json.loads((tmp_path / deep_sweep.TARGETED_SUMMARY_NAME).read_text()) == json.loads(
            (tmp_path / "reference.json").read_text()
        )
        assert set(peaks) == {"default", "ss03"} and all(peak > 0 for peak in peaks.values())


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

    def test_a_list_takes_the_place_of_the_maximum_length_the_last_symbol_and_the_triggers(
        self, mini, tmp_path
    ):
        """A sweep is of every text up to a maximum length or of a list, never both or neither, and a list takes no last symbol or trigger letters."""
        facts = sweep_exec.sweep_facts(tmp_path / "facts.json", mini.font, mini.spec, mini.glyphs, mini.sides)
        alphabet = conform.spec_alphabet(mini.spec)
        for asked in (
            {"max_length": 2, "texts": [alphabet[0]]},
            {},
            {"texts": [alphabet[0]], "last": alphabet[0]},
            {"texts": [alphabet[0]], "triggers": frozenset(alphabet[:1])},
        ):
            with pytest.raises(ValueError, match="a maximum length or a list of texts"):
                sweep_exec.sweep_font(mini.spec, facts, mini.font, "default", **asked)

    def test_a_listed_text_outside_the_alphabet_or_empty_is_refused(self, mini, tmp_path):
        """The binary ranks a listed text over the facts' alphabet, so a code point outside it is refused, as the Python walk refuses one its registry does not hold, and so is an empty text."""
        facts = sweep_exec.sweep_facts(tmp_path / "facts.json", mini.font, mini.spec, mini.glyphs, mini.sides)
        alphabet = conform.spec_alphabet(mini.spec)
        assert "A" not in alphabet
        with pytest.raises(
            sweep_exec.SweepRunError, match="line 2: U\\+0041 is not a symbol of the facts' alphabet"
        ):
            sweep_exec.sweep_font(mini.spec, facts, mini.font, "default", texts=[alphabet[0], "A"])
        with pytest.raises(sweep_exec.SweepRunError, match="line 1 holds no code point"):
            sweep_exec.sweep_font(mini.spec, facts, mini.font, "default", texts=[""])

    def test_two_cells_under_one_label_with_different_names_are_refused(self, mini, tmp_path, monkeypatch):
        """The binary finds a cell's minted name by its label, so facts in which two cells share a label under different names could not be read back, and `sweep_facts` refuses to write them."""
        monkeypatch.setattr(settle, "cell_label", lambda spec, cell: "qsShared")
        with pytest.raises(ValueError, match="two cells share the label qsShared"):
            sweep_exec.sweep_facts(tmp_path / "facts.json", mini.font, mini.spec, mini.glyphs, mini.sides)
