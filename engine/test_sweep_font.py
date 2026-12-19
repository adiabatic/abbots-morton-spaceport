"""`ams-sweep sweep-font` (`engine/sweep-rs/src/sweep.rs`), the conformance sweep's only per-text loop, over a mini font compiled from the crate's own tables, with the kern lookup, two ligatures, the ZWNJ lock, the space, the namer dot, the ss10 copies and a cosmetic set. Each unit the binary sweeps (`sweep_exec.sweep_font`) must return the result stated here: the texts and shaping runs, the divergence counts by kind in the order each kind first appears, where each kind first appears, the first exemplars, and the comparison modes. That holds for an exhaustive unit of a settlement configuration, every text up to a maximum length, for the ss10 overlay and each cosmetic configuration swept whole, and for a list of texts, as `make conform-deep ARGS='--targeted'` sweeps one. On the font as built nothing diverges, and inputs perturbed to raise each divergence kind raise exactly the kinds and counts stated: the minted names, the anchors, the kern assignment, a font whose substitutions double a letter before a space, a font that swaps one ss10 copy for another before a space, and the cosmetic renames. The runner gate:conform and `make conform-deep` share (`engine/tools/sweep_runner.py`), run over the same font with a unit of every kind in the binary and no Python worker process, must merge each configuration's units to the result one binary sweep of the whole configuration gives, and the targeted runner each configuration's listed units to one sweep of its texts in sweep order. A second mini font (`leaky`) shows the leak the ZWNJ lock closes: with a join row shipped ahead of its boundary row, HarfBuzz settles a letter across a ZWNJ exactly when the lock leaves the rune after the ZWNJ raw (`TestTheZwnjLock`)."""

import dataclasses
import itertools
import json
import multiprocessing.process
import random
import re
import shutil
from types import SimpleNamespace
from typing import Any

import pytest

from engine.pipeline import (
    compile_exec,
    conform,
    emit_gpos,
    emit_gsub,
    fixtures,
    kern,
    kernel_exec,
    run_build,
    settle,
)
from engine.pipeline.model import (
    SS10_COPY_SUFFIX,
    Bitmap,
    CosmeticRecord,
    FeatureInfo,
    KernBlock,
    KernFollower,
    KernRecord,
)
from engine.pipeline.run_build_gates import sweep_units
from engine.pipeline.shapers import Shaper
from engine.tools import deep_sweep, sweep_binary, sweep_exec, sweep_runner

CONFIGS = ("default", "ss03")
# The settlement configurations whose tables the mini font is compiled from: `CONFIGS`, and ss07, which ss06+ss07 settles as.
TABLE_CONFIGS = (*CONFIGS, "ss07")
WHOLE_CONFIGS = (*conform.OVERLAY_CONFIGS, *conform.COSMETIC_CONFIGS)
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


def _swapping_fea(glyph_order) -> str:
    """Substitutions appended after every lookup the font has: the first ss10 copy in glyph order becomes the second before a space. Under the overlay a text that holds the first copy's letter before a space then shapes a glyph its overlay label does not name, and shaped split at the space, its first segment keeps the first copy."""
    first, second = [name for name in glyph_order if name.endswith(SS10_COPY_SUFFIX)][:2]
    return (
        f"lookup sweep_swap {{\n    sub {first} by {second};\n}} sweep_swap;\n"
        f"feature calt {{\n    sub {first}' lookup sweep_swap space;\n}} calt;\n"
    )


def _entryless(spec) -> list[str]:
    """The runes with no entry on any stance, which settle after a ZWNJ to their ordinary cells."""
    return sorted(
        name
        for name, rune in spec.runes.items()
        if not any(stance.surface.entries for stance in rune.stances.values())
    )


def _letters(spec, name: str) -> str:
    """The text that spells the rune a raw label, a marker copy or a settled cell names: its letter, or its sequence's letters for a ligature rune."""
    rune = spec.runes[name.split(".")[0]]
    return "".join(chr(spec.runes[part].codepoint) for part in rune.sequence or (rune.name,))


def _misordered(spec, plan) -> SimpleNamespace:
    """`plan`'s FEA with one join row copied ahead of its boundary row, the ordering fault only a ZWNJ skip can expose. The join row is the first settlement row of a raw input, in a configuration of `CONFIGS`, whose last lookahead class names a ligature rune without an entry and whose outcome is not that of its boundary row, the row with the same backtrack and earlier slots and the boundary class in that last slot. Its copy, with that ligature alone in the last class, goes just before the boundary row. Read literally the copy changes nothing: its last class and the boundary row's share no glyph, and the row it copies still follows. HarfBuzz skips a ZWNJ the copy's last class does not name, so the copy answers its window with a ZWNJ before the ligature wherever the ligature follows that ZWNJ raw.

    Returns the FEA, the configuration, the glyph the input settles to before the ZWNJ (`settled`) and the glyph the copy gives it (`leaked`), the ligature's letters, and texts that end in the row's input, its earlier lookahead letters, a ZWNJ and the ligature, after each rune the backtrack class names and each symbol before that.
    """
    boundary_class = frozenset(conform.BOUNDARY_GLYPH_NAMES - {"periodcentered.lowered"})
    entryless = {name for name in _entryless(spec) if spec.runes[name].sequence}
    rules = plan.settle_rules
    found = None
    for at, rule in enumerate(rules):
        configs = [config for config, _index in rule.sources if config in CONFIGS]
        if not configs or rule.input_glyph.endswith(".noentry"):
            continue
        if not rule.lookahead or not rule.lookahead[-1] & entryless:
            continue
        beside = (*rule.lookahead[:-1], boundary_class)
        boundary = next(
            (
                index
                for index, other in enumerate(rules[:at])
                if (other.input_glyph, other.backtrack, other.lookahead)
                == (rule.input_glyph, rule.backtrack, beside)
            ),
            None,
        )
        if boundary is not None and rules[boundary].outcome != rule.outcome:
            found = (at, boundary, min(rule.lookahead[-1] & entryless), configs[0])
            break
    assert (
        found is not None
    ), "the fixture stopped settling a letter before a rune without an entry otherwise than before a boundary"
    at, boundary, ligature, config = found
    rule = rules[at]
    head, block = plan.fea_text.split("lookup qs_settle useExtension {\n")
    block, tail = block.split("\n} qs_settle;")
    lines = block.split("\n")
    rows = [index for index, line in enumerate(lines) if line.strip() != "subtable;"]
    assert len(rows) == len(rules)
    tokens = lines[rows[at]].partition(";")[0].split()
    assert tokens[0] == "sub" and tokens[-2] != "lookup"
    lines.insert(rows[boundary], "    " + " ".join([*tokens[:-1], ligature]) + ";")
    lefts = sorted({_letters(spec, cell) for cell in rule.backtrack or ()}) or [""]
    befores = ["", *conform.spec_alphabet(spec)] if rule.backtrack else [""]
    middles = [
        "".join(combo)
        for combo in itertools.product(
            *(sorted({_letters(spec, name) for name in slot}) for slot in rule.lookahead[:-1])
        )
    ]
    tail_text = ZWNJ + _letters(spec, ligature)
    return SimpleNamespace(
        fea=head + "lookup qs_settle useExtension {\n" + "\n".join(lines) + "\n} qs_settle;" + tail,
        config=config,
        settled=rules[boundary].outcome,
        leaked=rule.outcome,
        ligature=_letters(spec, ligature),
        texts=[
            before + left + _letters(spec, rule.input_glyph) + middle + tail_text
            for left in lefts
            for before in befores
            for middle in middles
        ],
    )


def _without_the_lock_on(fea: str, runes: list[str]) -> str:
    """`fea` with the ZWNJ lock leaving `runes` raw after a ZWNJ: their names out of its input class and their locked copies' out of its output class. Such a rune settles to its ordinary cells either way, so the font shapes alike wherever no rule matches across the ZWNJ."""

    def kept(match: re.Match) -> str:
        members = [name for name in match.group(2).split() if name.split(".")[0] not in runes]
        return f"{match.group(1)} = [{' '.join(members)}];"

    stripped, count = re.subn(r"(@qs_lock_(?:input|output)) = \[([^\]]*)\];", kept, fea)
    assert count == 2 and stripped != fea
    return stripped


def _kept_whole(fea: str) -> str:
    """`fea` with a rule of two input slots at the end of the settlement lookup, `ignore sub periodcentered.lowered' periodcentered.lowered';`, which no text reaches there, since only the namer-dot stage after settlement makes the lowered dot. The compile dispatches only a lookup whose every rule has one input slot (`qualifies` in engine/build-rs/src/pack_gsub.rs), so it keeps this one whole, each rule where the text puts it."""
    closing = "} qs_settle;"
    assert fea.count(closing) == 1
    return fea.replace(closing, "    ignore sub periodcentered.lowered' periodcentered.lowered';\n" + closing)


def _redrawn(spec, cell_glyphs):
    """`spec` with a `cosmetic:` record under ss06 on the stance of the first letter's unjoined cell that `cell_glyphs` holds with no adjustment, whose drawing drops one ink pixel, as `engine/test_cosmetic.py` redraws one. The spec dump leaves the record out, so the tables built before it stay the spec's."""
    target = min(
        (
            cell
            for cell in cell_glyphs
            if cell.entry is None
            and cell.exit is None
            and not cell.adjustments
            and spec.runes[cell.rune].codepoint is not None
        ),
        key=repr,
    )
    stance = spec.runes[target.rune].stances[target.stance]
    rows = list(stance.bitmap.rows)
    inked = next(index for index, row in enumerate(rows) if "#" in row)
    column = rows[inked].index("#")
    rows[inked] = rows[inked][:column] + " " + rows[inked][column + 1 :]
    record = CosmeticRecord(
        rune=target.rune,
        feature="ss06",
        stance=target.stance,
        bitmap=Bitmap(rows=tuple(rows), y_offset=stance.bitmap.y_offset),
    )
    rune = dataclasses.replace(spec.runes[target.rune], cosmetic=(record,))
    return dataclasses.replace(spec, runes={**spec.runes, target.rune: rune})


def _isolated_without_a_live_exit(rune):
    """·May with its x-height exit `unjoined: safe`, so its isolated cell has no live side, as no letter's has in the shipped spec: the kern stage gives a letter's ss10 copy its isolated cell's sides only then (`kern_breaks::Collection::ss10_breaks`), so with it every pair of ss10 copies kerns, as in the shipped font."""
    loop = rune.stances["loop"]
    exits = {"x-height": dataclasses.replace(loop.surface.exits["x-height"], unjoined="safe")}
    stance = dataclasses.replace(loop, surface=dataclasses.replace(loop.surface, exits=exits))
    return dataclasses.replace(rune, stances={**rune.stances, "loop": stance})


@pytest.fixture(scope="module")
def mini(tmp_path_factory):
    """The mini fixture with two kern records, ·May isolated without a live exit (`_isolated_without_a_live_exit`), and ss06 registered as a cosmetic set that redraws one stance (`_redrawn`), its tables built by the crate for `default`, ss03 and ss07, compiled with the kern lookup, the ss10 copies and the cosmetic copies as run_build compiles the shipped font, and compiled again with `_doubling_fea` appended, and again with `_swapping_fea`."""
    base = fixtures.mini_spec()
    runes = {
        name: (
            dataclasses.replace(rune, kern=KernBlock(records=KERN_RECORDS[name], inherits=rune.kern.inherits))
            if name in KERN_RECORDS
            else rune
        )
        for name, rune in base.runes.items()
    }
    runes["qsMay"] = _isolated_without_a_live_exit(runes["qsMay"])
    registry = dataclasses.replace(
        base.registry,
        features={**base.registry.features, "ss06": FeatureInfo(kind="taste", overlay="cosmetic")},
    )
    spec = dataclasses.replace(base, runes=runes, registry=registry)
    tables: dict[str, tuple] = {
        config: kernel_exec.build_tables(spec, conform.features_for_config(config))
        for config in TABLE_CONFIGS
    }
    cell_glyphs = run_build.mint_cell_glyphs(spec, tables)
    spec = _redrawn(spec, cell_glyphs)
    bare, copies, ss10_copies = run_build.mint_raw_glyphs(spec)
    cosmetic, substitutions = fixtures.mint_cosmetic_glyphs(spec, cell_glyphs)
    assert cosmetic and set(substitutions) == {"ss06"}
    dots = run_build.namer_dot_glyphs()
    resolution = kern.resolve(spec, tables, cell_glyphs, ss10_copies)
    plan = emit_gpos.kern_plan(resolution, cell_glyphs)
    curs_glyphs = {**cell_glyphs, **bare, **copies, **cosmetic}
    gsub_plan = emit_gsub.emit_gsub(
        spec,
        tables,
        glyphs={**cell_glyphs, **bare},
        ss10_copies=ss10_copies,
        cosmetic_substitutions=substitutions,
    )
    fea = gsub_plan.fea_text + "\n" + emit_gpos.emit_gpos(curs_glyphs, spec=spec, kern=plan)
    directory = tmp_path_factory.mktemp("sweep-font")
    font = compile_exec.build_font({**curs_glyphs, **dots}, fea, directory / "SeniorSweep.otf")
    order = Shaper(font).tt.getGlyphOrder()
    doubled = compile_exec.build_font(
        {**curs_glyphs, **dots}, fea + "\n" + _doubling_fea(order), directory / "SeniorDoubled.otf"
    )
    swapped = compile_exec.build_font(
        {**curs_glyphs, **dots}, fea + "\n" + _swapping_fea(order), directory / "SeniorSwapped.otf"
    )
    kern.write_classes(resolution, cell_glyphs, directory)
    return SimpleNamespace(
        spec=spec,
        font=font,
        doubled=doubled,
        swapped=swapped,
        glyphs=cell_glyphs,
        sides=conform.load_kern_sides(directory / kern.KERN_CLASSES_JSON),
        guard=kernel_exec.guard_sweep(spec),
    )


@pytest.fixture(scope="module")
def leaky(tmp_path_factory):
    """The mini fixture as `fixtures.mini_spec` gives it, where ·May before the ligature without an entry draws its unjoined exit otherwise than before a boundary, with its tables built by the crate for `CONFIGS` and no kern lookup, compiled four ways: as built (`font`), with one join row copied ahead of its boundary row (`misordered`, `_misordered`), with the ZWNJ lock leaving the ligature without an entry raw (`unlocked`, `_without_the_lock_on`), and with both (`misordered_unlocked`). `misordered_unlocked_whole` is that last font with its settlement lookup kept whole, holding its own rules in their order, which is how a lookup that holds its own rules reads a ZWNJ after the input (`_kept_whole`)."""
    spec = fixtures.mini_spec()
    tables: dict[str, tuple] = {
        config: kernel_exec.build_tables(spec, conform.features_for_config(config)) for config in CONFIGS
    }
    cell_glyphs = run_build.mint_cell_glyphs(spec, tables)
    bare, copies, ss10_copies = run_build.mint_raw_glyphs(spec)
    curs_glyphs = {**cell_glyphs, **bare, **copies}
    glyphs = {**curs_glyphs, **run_build.namer_dot_glyphs()}
    plan = emit_gsub.emit_gsub(spec, tables, glyphs={**cell_glyphs, **bare}, ss10_copies=ss10_copies)
    gpos_fea = emit_gpos.emit_gpos(curs_glyphs, spec=spec)
    directory = tmp_path_factory.mktemp("sweep-leak")
    leak = _misordered(spec, plan)
    entryless = _entryless(spec)
    variants = {
        "font": plan.fea_text,
        "misordered": leak.fea,
        "unlocked": _without_the_lock_on(plan.fea_text, entryless),
        "misordered_unlocked": _without_the_lock_on(leak.fea, entryless),
    }
    fonts = {
        name: compile_exec.build_font(glyphs, fea + "\n" + gpos_fea, directory / f"SeniorLeak-{name}.otf")
        for name, fea in variants.items()
    }
    fonts["misordered_unlocked_whole"] = compile_exec.build_font(
        glyphs,
        _kept_whole(variants["misordered_unlocked"]) + "\n" + gpos_fea,
        directory / "SeniorLeak-misordered_unlocked_whole.otf",
    )
    return SimpleNamespace(spec=spec, glyphs=cell_glyphs, leak=leak, **fonts)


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


def _sizes(mini) -> tuple[int, ...]:
    """The count of the mini alphabet's texts of each length from 1 to `MAX_LENGTH`."""
    size = len(conform.spec_alphabet(mini.spec))
    return tuple(size**length for length in range(1, MAX_LENGTH + 1))


def _shifted(glyphs):
    """`glyphs` with every exit anchor a pixel to the right."""
    return {
        cell: (
            record
            if record.exit is None
            else dataclasses.replace(record, exit=(record.exit[0] + 1, record.exit[1]))
        )
        for cell, record in glyphs.items()
    }


def _rust(mini, facts, font, config, **unit) -> conform.ConformanceConfigResult:
    return sweep_exec.sweep_font(mini.spec, facts, font, config, unit.pop("max_length", MAX_LENGTH), **unit)


def _swept(mini, tmp_path, glyphs, sides, font, config="default", **unit) -> conform.ConformanceConfigResult:
    """Sweep one unit in the binary over facts written for `font`, `glyphs` and `sides`."""
    facts = sweep_exec.sweep_facts(tmp_path / "facts.json", font, mini.spec, glyphs, sides)
    return _rust(mini, facts, font, config, **unit)


def _listed(
    mini, tmp_path, glyphs, sides, font, texts, config="default", max_windows=None
) -> conform.ConformanceConfigResult:
    """Sweep one list of texts in the binary over facts written for `font`, `glyphs` and `sides`."""
    facts = sweep_exec.sweep_facts(tmp_path / "facts.json", font, mini.spec, glyphs, sides)
    return sweep_exec.sweep_font(mini.spec, facts, font, config, texts=texts, max_windows=max_windows)


def _hex(text: str) -> str:
    return ":".join(f"{ord(ch):04X}" for ch in text)


def _kinds(result: conform.ConformanceConfigResult) -> list[tuple[str, int]]:
    """The divergence counts by kind, in the order each kind first appears."""
    return list(result.divergences_by_kind.items())


def _seen(result: conform.ConformanceConfigResult) -> list[tuple[str, tuple[int, int, int]]]:
    """Where each kind first appears, in that order: its text's length, its rank in `itertools.product` order over the alphabet, and the divergence's index among its text's divergences."""
    return list(result.first_seen.items())


def _exemplar(result: conform.ConformanceConfigResult, index: int) -> tuple[str, int, str, str, str]:
    """The kept divergence at `index`: its text as code points, its position, what was expected, what was shaped, and its kind."""
    divergence = result.exemplars[index].divergence
    return (_hex(divergence.text), divergence.position, divergence.expected, divergence.got, divergence.kind)


def _clean(result: conform.ConformanceConfigResult, texts: int) -> None:
    """`result` shaped `texts` texts once each and found nothing."""
    assert result.sequences == result.shaping_runs == texts
    assert (result.divergences_by_kind, result.first_seen, result.exemplars, result.modes) == ({}, {}, [], [])


def _misnamed(mini):
    """The inventory with the first `qsTea` cell by label minted as `qsTea.misnamed`, a name the font does not hold."""
    cell = min(
        (cell for cell in mini.glyphs if cell.rune == "qsTea"),
        key=lambda cell: settle.cell_label(mini.spec, cell),
    )
    misnamed = dict(mini.glyphs)
    misnamed[cell] = dataclasses.replace(misnamed[cell], name="qsTea.misnamed")
    return misnamed


def _zeroed(mini) -> conform.KernSides:
    """The kern assignment with every value zero."""
    return conform.KernSides(
        mini.sides.leading, mini.sides.following, {pair: 0 for pair in mini.sides.values}
    )


def _unled(mini) -> conform.KernSides:
    """The kern assignment with no leading sides."""
    return conform.KernSides({}, mini.sides.following, mini.sides.values)


# The misnamed `qsTea` cell's divergence on the one-letter text ·Tea, and the first gap of a shifted exit anchor, which `default` and each cosmetic configuration raise alike.
TEA_MISNAMED = ("E652", 0, "qsTea.misnamed", "qsTea.full", "name")
PEA_PEA_GAP = (
    "E650:E650",
    0,
    "gap 0 at junction (exit (300, 300))",
    "entry (250, 300) (qsPea.half.ex-y6 -> qsPea.full.en-y6)",
    "gap",
)
IT_PEA_UNKERNED = ("E670:E650", 0, "advance 100 (qsIt.sole: hmtx plus kern 0)", "advance 50", "kern")
PEA_TEA_SIDELESS = (
    "E650:E652",
    0,
    "a facing pair in kern-classes.json for qsPea.full | qsTea.full",
    "no facing pair of their sides",
    "kern-side",
)
PEA_SPACE_SPLIT_LENGTH = ("E650:0020", -1, "1 glyphs (split)", "2 glyphs (full)", "split-length")
PEA_SPACE_LENGTH = ("E650:0020", -1, "2 glyphs", "3 glyphs", "length")


class TestTheBuiltFont:
    def test_every_unit_of_default_shapes_its_texts_and_finds_nothing(self, mini, tmp_path):
        """Each unit of `default`, the texts ending in one symbol, shapes its 1 + 12 + 144 texts once each and finds no divergence, under no window ceiling, a ceiling that releases now and then, and one that releases before every text. The units' merge is the whole configuration's result, every text of one to three symbols, whose texts reach both ligatures, the ZWNJ, the space and the namer dot."""
        spec = mini.spec
        facts = sweep_exec.sweep_facts(tmp_path / "facts.json", mini.font, spec, mini.glyphs, mini.sides)
        alphabet = conform.spec_alphabet(spec)
        assert len(alphabet) == 12
        units = []
        for position, last in enumerate(alphabet):
            ceiling = (None, 7, 1)[position % 3]
            unit = _rust(mini, facts, mini.font, "default", last=last, max_windows=ceiling)
            _clean(unit, 1 + 12 + 144)
            units.append(unit)
        whole = _rust(mini, facts, mini.font, "default")
        _clean(whole, 12 + 144 + 1728)
        assert conform.merge_unit_results("default", units) == whole

    def test_a_unit_with_trigger_letters_and_a_deeper_unit_find_nothing(self, mini, tmp_path):
        """ss03 renames ·Tea alone, so its unit of the texts ending in the space shapes only the 1 + 23 texts that hold a ·Tea, and its unit of the texts ending in ·Tea every one of its 157. A unit of `default` one letter deeper, under a window ceiling, shapes the 1 + 12 + 144 + 1728 texts that end in ·Pea. None diverges."""
        spec = mini.spec
        triggers = conform.trigger_letters(spec, conform.renamed_runes(spec, "ss03"))
        assert triggers == frozenset("")
        space, tea = " ", ""
        _clean(
            _swept(mini, tmp_path, mini.glyphs, mini.sides, mini.font, "ss03", last=space, triggers=triggers),
            24,
        )
        _clean(
            _swept(mini, tmp_path, mini.glyphs, mini.sides, mini.font, "ss03", last=tea, triggers=triggers),
            157,
        )
        deeper = _swept(
            mini, tmp_path, mini.glyphs, mini.sides, mini.font, last="", max_length=4, max_windows=50
        )
        _clean(deeper, 1 + 12 + 144 + 1728)

    def test_progress_counts_the_texts_shaped_after_each_length(self, mini, tmp_path):
        """The binary reports its count of texts shaped after each length's texts, none of the mini font's lengths filling a chunk."""
        facts = sweep_exec.sweep_facts(tmp_path / "facts.json", mini.font, mini.spec, mini.glyphs, mini.sides)
        last = conform.spec_alphabet(mini.spec)[5]
        reported: list[int] = []
        _rust(mini, facts, mini.font, "default", last=last, progress=reported.append)
        assert reported == [1, 13, 157]


class TestTheWholeConfigurations:
    """The ss10 overlay and each cosmetic configuration, which `sweep-font` sweeps whole: on the font as built, where nothing diverges, on each perturbation of `TestPerturbedInputs`, and on the two perturbations that only they meet, a font that swaps one ss10 copy for another before a space and a wrong cosmetic rename."""

    def test_each_shapes_its_texts_and_finds_nothing_on_the_font_as_built(self, mini, tmp_path):
        """The overlay shapes every text of one and two symbols, and each cosmetic configuration every text of one to three, whatever maximum length either is given, and neither finds a divergence; ss06 redraws a stance the cosmetic configurations' texts reach. So do the overlay's texts that end in one symbol, and a cosmetic configuration under a window ceiling that releases before every few texts."""
        alphabet = conform.spec_alphabet(mini.spec)
        sizes = _sizes(mini)
        facts = sweep_exec.sweep_facts(tmp_path / "facts.json", mini.font, mini.spec, mini.glyphs, mini.sides)
        written = json.loads(facts.read_text())
        assert written["overlay"]["features"] == ["ss10"]
        assert [features for features, _renames in written["cosmetic"]] == [["ss06"], ["ss06", "ss07"]]
        assert all(renames for _features, renames in written["cosmetic"])
        for config in WHOLE_CONFIGS:
            longest = conform.OVERLAY_MAX_LENGTH if config == "ss10" else conform.COSMETIC_MAX_LENGTH
            for max_length in (MAX_LENGTH, MAX_LENGTH + 2):
                _clean(_rust(mini, facts, mini.font, config, max_length=max_length), sum(sizes[:longest]))
        _clean(_rust(mini, facts, mini.font, "ss10", last=alphabet[4]), 1 + len(alphabet))
        for config in conform.COSMETIC_CONFIGS:
            _clean(_rust(mini, facts, mini.font, config, max_windows=7), sum(sizes))

    def test_progress_counts_the_overlay_after_each_length_and_a_cosmetic_configuration_as_a_settlement_one(
        self, mini, tmp_path
    ):
        """The binary reports its count of texts shaped for the overlay after each of its lengths, and for a cosmetic configuration after each chunk and each length's last texts, none of the mini font's lengths filling a chunk."""
        facts = sweep_exec.sweep_facts(tmp_path / "facts.json", mini.font, mini.spec, mini.glyphs, mini.sides)
        for config, expected in (("ss10", [12, 156]), ("ss06", [12, 156, 1884])):
            reported: list[int] = []
            _rust(mini, facts, mini.font, config, progress=reported.append)
            assert reported == expected

    def test_each_perturbation_raises_its_kinds_under_the_overlay(self, mini, tmp_path):
        """Under the overlay, whose texts of two symbols put no ZWNJ between letters: every kern value zero moves ·Pea's copy before ·Day's by its missing kern; no leading sides leave every pair of copies without a facing pair; a font that doubles a letter before a space raises a split length and a length on every letter before a space; a font that swaps ·Pea's copy for ·Tea's before a space raises a split and a name on ·Pea and the space. The overlay reads no glyph inventory, so a misnamed minted name and an exit anchor a pixel off raise nothing."""

        def sweep(glyphs, sides, font):
            return _swept(mini, tmp_path, glyphs, sides, font, "ss10")

        zeroed = sweep(mini.glyphs, _zeroed(mini), mini.font)
        assert _kinds(zeroed) == [("overlay-position", 4)]
        assert _seen(zeroed) == [("overlay-position", (2, 41, 0))]
        assert _exemplar(zeroed, 0) == (
            "E650:E653",
            0,
            "offset (0, 0) advance 250 (qsPea.ss10)",
            "offset (0, 0) advance 200",
            "overlay-position",
        )
        unled = sweep(mini.glyphs, _unled(mini), mini.font)
        assert _kinds(unled) == [("kern-side", 81)] and _seen(unled) == [("kern-side", (2, 39, 0))]
        assert _exemplar(unled, 0) == (
            "E650:E650",
            0,
            "a facing pair in kern-classes.json for qsPea.ss10 | qsPea.ss10",
            "no facing pair of their sides",
            "kern-side",
        )
        doubled = sweep(mini.glyphs, mini.sides, mini.doubled)
        assert _kinds(doubled) == [("split-length", 9), ("length", 9)]
        assert _seen(doubled) == [("split-length", (2, 36, 0)), ("length", (2, 36, 1))]
        assert [_exemplar(doubled, index) for index in (0, 1)] == [PEA_SPACE_SPLIT_LENGTH, PEA_SPACE_LENGTH]
        swapped = sweep(mini.glyphs, mini.sides, mini.swapped)
        assert _kinds(swapped) == [("split", 1), ("name", 1)]
        assert _seen(swapped) == [("split", (2, 36, 0)), ("name", (2, 36, 1))]
        assert [_exemplar(swapped, index) for index in (0, 1)] == [
            ("E650:0020", 0, "qsPea.ss10 (split halves)", "qsTea.ss10 (full)", "split"),
            ("E650:0020", 0, "qsPea.ss10", "qsTea.ss10", "name"),
        ]
        for glyphs in (_misnamed(mini), _shifted(mini.glyphs)):
            _clean(sweep(glyphs, mini.sides, mini.font), 156)

    def test_each_perturbation_raises_its_kinds_in_each_cosmetic_configuration(self, mini, tmp_path):
        """Each cosmetic configuration diverges under each perturbation exactly as `default` does over the same texts (`TestPerturbedInputs`): every kern value zero by kern and split, no leading sides by kern side and split, a font that doubles a letter before a space by split length, length and kern side, a misnamed minted name by name, and an exit anchor a pixel off by gap. A font that swaps an ss10 copy changes nothing outside the overlay."""
        for config in conform.COSMETIC_CONFIGS:

            def sweep(glyphs, sides, font, config=config):
                return _swept(mini, tmp_path, glyphs, sides, font, config)

            zeroed = sweep(mini.glyphs, _zeroed(mini), mini.font)
            assert _kinds(zeroed) == [("kern", 29), ("split", 4)]
            assert _seen(zeroed) == [("kern", (2, 111, 0)), ("split", (3, 461, 0))]
            assert _exemplar(zeroed, 0) == IT_PEA_UNKERNED
            unled = sweep(mini.glyphs, _unled(mini), mini.font)
            assert _kinds(unled) == [("kern-side", 788), ("split", 4)]
            assert _exemplar(unled, 0) == PEA_TEA_SIDELESS
            doubled = sweep(mini.glyphs, mini.sides, mini.doubled)
            assert _kinds(doubled) == [("split-length", 234), ("length", 234), ("kern-side", 50)]
            assert _seen(doubled) == [
                ("split-length", (2, 36, 0)),
                ("length", (2, 36, 1)),
                ("kern-side", (3, 468, 2)),
            ]
            _clean(sweep(mini.glyphs, mini.sides, mini.swapped), 1884)
            misnamed = sweep(_misnamed(mini), mini.sides, mini.font)
            assert _kinds(misnamed) == [("name", 182)] and _seen(misnamed) == [("name", (1, 4, 0))]
            assert _exemplar(misnamed, 0) == TEA_MISNAMED
            shifted = sweep(_shifted(mini.glyphs), mini.sides, mini.font)
            assert _kinds(shifted) == [("gap", 990)] and _exemplar(shifted, 0) == PEA_PEA_GAP

    def test_a_wrong_cosmetic_rename_diverges_by_name(self, mini, tmp_path, monkeypatch):
        """With every cosmetic copy's name spelled wrong in the renames the facts carry (`model.cosmetic_renames`, which `sweep_exec.sweep_facts` calls), each cosmetic configuration diverges by name and by nothing else, expecting the wrong name where the font shapes the copy."""
        right = sweep_exec.cosmetic_renames

        def wrong(spec, features, glyph_names):
            return {name: f"{copy}.wrong" for name, copy in right(spec, features, glyph_names).items()}

        monkeypatch.setattr(sweep_exec, "cosmetic_renames", wrong)
        for config in conform.COSMETIC_CONFIGS:
            swept = _swept(mini, tmp_path, mini.glyphs, mini.sides, mini.font, config)
            assert [kind for kind, _count in _kinds(swept)] == ["name"]
            assert all(exemplar.divergence.expected.endswith(".wrong") for exemplar in swept.exemplars)


class TestPerturbedInputs:
    """Each perturbation raises the divergence kinds it names in `default`, with the counts, first appearances and exemplars stated."""

    def test_a_minted_name_that_is_not_the_fonts_diverges_by_name(self, mini, tmp_path):
        swept = _swept(mini, tmp_path, _misnamed(mini), mini.sides, mini.font)
        assert _kinds(swept) == [("name", 182)] and _seen(swept) == [("name", (1, 4, 0))]
        assert [_exemplar(swept, index) for index in (0, 1)] == [
            TEA_MISNAMED,
            ("0020:E652", 1, "qsTea.misnamed", "qsTea.full", "name"),
        ]

    def test_an_exit_anchor_a_pixel_off_diverges_by_a_gap(self, mini, tmp_path):
        swept = _swept(mini, tmp_path, _shifted(mini.glyphs), mini.sides, mini.font)
        assert _kinds(swept) == [("gap", 990)] and _seen(swept) == [("gap", (2, 39, 0))]
        assert len(swept.exemplars) == conform.EXEMPLAR_LIMIT
        assert [_exemplar(swept, index) for index in (0, 1)] == [
            PEA_PEA_GAP,
            (
                "E650:E653",
                0,
                "gap 0 at junction (exit (300, 0))",
                "entry (250, 0) (qsPea.full.ex-y0 -> qsDay.half.en-y0)",
                "gap",
            ),
        ]

    def test_a_kern_assignment_with_every_value_zero_diverges_by_kern_and_split(self, mini, tmp_path):
        """Over every text, and over the texts ending in ·Pea, the only split being ·It ZWNJ ·Pea, whose ·It carries the kern before the ·Pea past the ZWNJ."""
        whole = _swept(mini, tmp_path, mini.glyphs, _zeroed(mini), mini.font)
        assert _kinds(whole) == [("kern", 29), ("split", 4)]
        assert _seen(whole) == [("kern", (2, 111, 0)), ("split", (3, 461, 0))]
        assert [_exemplar(whole, index) for index in (0, 1)] == [
            IT_PEA_UNKERNED,
            ("0020:E670:E650", 1, "advance 100 (qsIt.sole: hmtx plus kern 0)", "advance 50", "kern"),
        ]
        unit = _swept(mini, tmp_path, mini.glyphs, _zeroed(mini), mini.font, last="")
        assert _kinds(unit) == [("kern", 15), ("split", 1)]
        assert _seen(unit) == [("kern", (2, 111, 0)), ("split", (3, 1323, 0))]
        assert len(unit.exemplars) == 16

    def test_a_kern_assignment_with_no_leading_sides_diverges_by_kern_side(self, mini, tmp_path):
        swept = _swept(mini, tmp_path, mini.glyphs, _unled(mini), mini.font)
        assert _kinds(swept) == [("kern-side", 788), ("split", 4)]
        assert _seen(swept) == [("kern-side", (2, 40, 0)), ("split", (3, 461, 0))]
        assert _exemplar(swept, 0) == PEA_TEA_SIDELESS

    def test_a_font_that_doubles_a_letter_before_a_space_diverges_by_length_and_split_length(
        self, mini, tmp_path
    ):
        """Over every text, and over the texts ending in the space under a window ceiling."""
        swept = _swept(mini, tmp_path, mini.glyphs, mini.sides, mini.doubled)
        assert _kinds(swept) == [("split-length", 234), ("length", 234), ("kern-side", 50)]
        assert _seen(swept) == [
            ("split-length", (2, 36, 0)),
            ("length", (2, 36, 1)),
            ("kern-side", (3, 468, 2)),
        ]
        assert [_exemplar(swept, index) for index in (0, 1)] == [PEA_SPACE_SPLIT_LENGTH, PEA_SPACE_LENGTH]
        unit = _swept(mini, tmp_path, mini.glyphs, mini.sides, mini.doubled, last=" ", max_windows=3)
        assert _kinds(unit) == [("split-length", 135), ("length", 135), ("kern-side", 50)]
        assert _seen(unit) == _seen(swept)

    def test_no_kern_assignment_checks_no_kerned_advance(self, mini, tmp_path):
        """Without the kern assignment the binary checks no break's advance and takes no kern off a slot across a ZWNJ, so the kerned font diverges by split on ·It ZWNJ ·Pea, and by nothing else."""
        swept = _swept(mini, tmp_path, mini.glyphs, None, mini.font, last="")
        assert _kinds(swept) == [("split", 1)] and _seen(swept) == [("split", (3, 1323, 0))]
        assert swept.exemplars and _exemplar(swept, 0) == (
            "E670:200C:E650",
            0,
            "qsIt.sole (split halves)",
            "qsIt.sole (full)",
            "split",
        )


class TestTheZwnjLock:
    """The leak the ZWNJ lock closes, shaped by HarfBuzz over the `leaky` fonts: a join row shipped ahead of its boundary row (`_misordered`) matches across a ZWNJ only where the glyph after the ZWNJ is raw. The lock replaces every rune there, the ligature without an entry among them, so the misordered font shapes as the font as built does; with that ligature left out of the lock (`_without_the_lock_on`), the same misordered font, its settlement lookup holding its own rules, settles a letter before the ZWNJ as though the ligature sat right beside it. The dispatch closes this leak by itself, since a ZWNJ after the input reaches its own bucket before any join row is tried, so the dispatched font shapes as built with neither the row order nor the lock."""

    def _swept(self, leaky, tmp_path, font) -> tuple[conform.ConformanceConfigResult, int]:
        """Sweep `font` over the leak's texts, each symbol before a ZWNJ and each ligature's sequence, and the mixed list of `_listed_texts`, in the leak's configuration and with no kern assignment, since these fonts have no kern lookup. Returns the result and the count of texts."""
        spec = leaky.spec
        ligatures = [_letters(spec, name) for name, rune in spec.runes.items() if rune.sequence]
        across = [
            symbol + ZWNJ + ligature for symbol in conform.spec_alphabet(spec) for ligature in ligatures
        ]
        texts = list(dict.fromkeys([*leaky.leak.texts, *across, *_listed_texts(spec)]))
        swept = _listed(leaky, tmp_path, leaky.glyphs, None, font, texts, config=leaky.leak.config)
        return swept, len(texts)

    def test_the_font_as_built_finds_nothing(self, leaky, tmp_path):
        _clean(*self._swept(leaky, tmp_path, leaky.font))

    def test_a_join_row_ahead_of_its_boundary_row_finds_nothing_under_the_lock(self, leaky, tmp_path):
        _clean(*self._swept(leaky, tmp_path, leaky.misordered))

    def test_a_rune_the_lock_leaves_raw_finds_nothing_while_the_rows_are_in_order(self, leaky, tmp_path):
        """A rune without an entry settles to the same cells raw as from its lock output, and each boundary row ships ahead of the join rows of its block, so leaving the rune out of the lock changes no shaping by itself: the row order is then the only thing between the font and the leak."""
        _clean(*self._swept(leaky, tmp_path, leaky.unlocked))

    def test_the_dispatch_reads_no_join_row_across_a_zwnj_after_the_input(self, leaky, tmp_path):
        """The misordered row with its rune left raw, in the font as the build writes it: the outer lookup tries the bucket that holds `uni200C` first for every glyph, and that bucket holds no join row, so the row that leaks from a lookup holding its own rules is never tried on the glyph beyond the ZWNJ."""
        _clean(*self._swept(leaky, tmp_path, leaky.misordered_unlocked))

    def test_the_same_row_leaks_across_a_zwnj_where_the_lock_leaves_its_rune_raw(self, leaky, tmp_path):
        """The same font with its settlement lookup packed as one lookup, where HarfBuzz tries the misordered join row before the boundary row and reads it through the ZWNJ."""
        leak = leaky.leak
        swept, texts = self._swept(leaky, tmp_path, leaky.misordered_unlocked_whole)
        assert swept.sequences == texts
        assert set(swept.divergences_by_kind) == {"split", "name"}
        assert swept.divergences_by_kind["split"] == swept.divergences_by_kind["name"] > 0
        leaked = [exemplar.divergence for exemplar in swept.exemplars]
        assert all(divergence.text.endswith(ZWNJ + leak.ligature) for divergence in leaked)
        assert (leak.settled, leak.leaked, "name") in {
            (divergence.expected, divergence.got, divergence.kind) for divergence in leaked
        }


class TestTheTextList:
    """`sweep-font` over a list of texts (`sweep_exec.sweep_font` with `texts`), on the font as built and on each perturbation `TestPerturbedInputs` gives, with the counts and first appearances in the list's order and the exemplars in the list's order, each ranked by its symbols and not by its place in the list."""

    def test_a_list_shapes_each_text_and_finds_nothing(self, mini, tmp_path):
        """The mixed list of `_listed_texts`, out of sorted order, shapes each of its texts once, its repeat included, and finds no divergence on the font as built, under no window ceiling, one that releases now and then, and one that releases before every text; so do the same texts once each in the order `targeted_units` sorts a unit's texts, under ss03, and its texts of at most three symbols, whose horizon is shorter."""
        spec = mini.spec
        texts = _listed_texts(spec)
        assert len(texts) == 416 and len(set(texts)) == 415
        assert texts != sorted(texts, key=deep_sweep._sweep_key(conform.spec_alphabet(spec)))
        for ceiling in (None, 7, 1):
            _clean(
                _listed(mini, tmp_path, mini.glyphs, mini.sides, mini.font, texts, max_windows=ceiling), 416
            )
        ordered = sorted(set(texts), key=deep_sweep._sweep_key(conform.spec_alphabet(spec)))
        _clean(_listed(mini, tmp_path, mini.glyphs, mini.sides, mini.font, ordered, config="ss03"), 415)
        short = [text for text in texts if len(text) <= 3]
        assert len(short) == 249
        _clean(_listed(mini, tmp_path, mini.glyphs, mini.sides, mini.font, short, max_windows=5), 249)

    def test_each_perturbation_raises_its_kinds_over_a_list(self, mini, tmp_path):
        """Each perturbation of `TestPerturbedInputs` over the mixed list under a window ceiling: a kind's first appearance is ranked by its text's symbols, so a list whose first divergence of a kind falls on a long text records that text's rank, and its first exemplar is the list's first divergence."""
        texts = _listed_texts(mini.spec)

        def sweep(glyphs, sides, font):
            result = _listed(mini, tmp_path, glyphs, sides, font, texts, max_windows=11)
            assert result.sequences == result.shaping_runs == 416
            return result

        misnamed = sweep(_misnamed(mini), mini.sides, mini.font)
        assert _kinds(misnamed) == [("name", 39)] and _seen(misnamed) == [("name", (2, 112, 0))]
        assert _exemplar(misnamed, 0) == ("E670:E652", 1, "qsTea.misnamed", "qsTea.full", "name")
        shifted = sweep(_shifted(mini.glyphs), mini.sides, mini.font)
        assert _kinds(shifted) == [("gap", 240)] and _seen(shifted) == [("gap", (3, 860, 0))]
        assert len(shifted.exemplars) == conform.EXEMPLAR_LIMIT
        assert _exemplar(shifted, 0) == (
            "E653:E67A:E667",
            1,
            "gap 0 at junction (exit (600, 0))",
            "entry (550, 0) (qsUtter.alternate.ex-y0 -> qsLow.sole.en-y0)",
            "gap",
        )
        zeroed = sweep(mini.glyphs, _zeroed(mini), mini.font)
        assert _kinds(zeroed) == [("split", 2), ("kern", 7)]
        assert _seen(zeroed) == [("split", (6, 1166798, 0)), ("kern", (6, 1166798, 1))]
        assert len(zeroed.exemplars) == 9
        split_tea = (
            "E652:E667:E650:200C:E670:200C",
            2,
            "qsPea.full (split halves)",
            "qsPea.full (full)",
            "split",
        )
        assert _exemplar(zeroed, 0) == split_tea
        unled = sweep(mini.glyphs, _unled(mini), mini.font)
        assert _kinds(unled) == [("kern-side", 183), ("split", 2)]
        assert _seen(unled) == [("kern-side", (3, 1354, 0)), ("split", (6, 1166798, 0))]
        assert _exemplar(unled, 0) == (
            "E670:E652:E679",
            0,
            "a facing pair in kern-classes.json for qsIt.sole | qsTea_qsOy.sole",
            "no facing pair of their sides",
            "kern-side",
        )
        doubled = sweep(mini.glyphs, mini.sides, mini.doubled)
        assert _kinds(doubled) == [("split-length", 61), ("length", 61), ("kern-side", 22)]
        assert _seen(doubled) == [
            ("split-length", (5, 115786, 0)),
            ("length", (5, 115786, 1)),
            ("kern-side", (5, 115786, 2)),
        ]
        assert _exemplar(doubled, 0) == (
            "E653:E665:0020:0020:E679",
            -1,
            "3 glyphs (split)",
            "4 glyphs (full)",
            "split-length",
        )
        blind = sweep(mini.glyphs, None, mini.font)
        assert _kinds(blind) == [("split", 2)] and _seen(blind) == [("split", (6, 1166798, 0))]
        assert [_exemplar(blind, index) for index in (0, 1)] == [
            split_tea,
            ("E650:200C:E653:0020:E665", 0, "qsPea.full (split halves)", "qsPea.full (full)", "split"),
        ]

    def test_progress_counts_a_lists_texts_once_it_is_swept(self, mini, tmp_path):
        """A list shorter than a chunk reports its count once, after its last text."""
        facts = sweep_exec.sweep_facts(tmp_path / "facts.json", mini.font, mini.spec, mini.glyphs, mini.sides)
        texts = _listed_texts(mini.spec)
        reported: list[int] = []
        sweep_exec.sweep_font(mini.spec, facts, mini.font, "default", texts=texts, progress=reported.append)
        assert reported == [len(texts)]


class TestTheTargetedRunner:
    def test_each_configurations_listed_units_merge_to_one_sweep_of_its_texts(
        self, mini, tmp_path, monkeypatch
    ):
        """`make conform-deep ARGS='--targeted'`'s runner (`deep_sweep.run_targeted`), three units at a time, over listed units of `default` and of ss03 cut by `targeted_units`, each a real `ams-sweep` process on a thread over the font as `run_targeted` finds it in the build's output directory, with every exit anchor a pixel off so every configuration diverges. Its summary, and the summary file it writes, are the ones one binary sweep of each configuration's texts in sweep order gives, merged as it merges them: 415 texts of `default` and 139 of ss03, 320 gaps among them, the first of them ·Pea·Pea's. Each configuration with units records a unit peak the reap read."""
        spec = mini.spec
        alphabet = conform.spec_alphabet(spec)
        glyphs = _shifted(mini.glyphs)
        listed = list(dict.fromkeys(_listed_texts(spec)))
        groups = {
            "default": tuple((text,) for text in listed),
            "ss03": tuple((text,) for text in listed[::3]),
        }
        units, slices = deep_sweep.targeted_units(alphabet, groups, unit_texts=60)
        assert len(units) == 10 and {unit.config for unit in units} == {"default", "ss03"}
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
            _listed(
                mini,
                tmp_path,
                glyphs,
                mini.sides,
                font,
                sorted((text for group in groups.get(config, ()) for text in group), key=key),
                config=config,
            )
            for config in conform.SETTLEMENT_CONFIGS
        ]
        report = conform.merge_conformance_results(font, results)
        report.sequences = sum(result.sequences for result in results)
        assert summary == deep_sweep._summary(report, results)
        assert (summary["sequences"], summary["shaping_runs"], summary["divergences"]) == (554, 554, 320)
        assert summary["sequences_by_config"] == {
            "default": 415,
            "ss03": 139,
            **dict.fromkeys(("ss04", "ss05", "ss03+ss05", "ss07"), 0),
        }
        assert len(summary["divergence_exemplars"]) == conform.EXEMPLAR_LIMIT
        assert summary["divergence_exemplars"][0] == (
            "default E650:E650 position 0 [gap] expected gap 0 at junction (exit (300, 300)) got entry (250, 300) (qsPea.half.ex-y6 -> qsPea.full.en-y6)"
        )
        written = json.loads((tmp_path / deep_sweep.TARGETED_SUMMARY_NAME).read_text())
        assert written["divergences_by_kind"] == {"gap": 320} and not written["pass"]
        assert set(peaks) == {"default", "ss03"} and all(peak > 0 for peak in peaks.values())


class TestTheDeepSweepRunner:
    def test_the_deep_sweeps_units_merge_to_each_configurations_whole_result(
        self, mini, tmp_path, monkeypatch
    ):
        """`make conform-deep`'s runner (`deep_sweep._run_units` over `deep_sweep.unit_tasks`, through `sweep_runner.run_units`), three units at a time, over a unit of every kind, each a real `ams-sweep` process on a thread: the ss10 overlay whole, each cosmetic configuration whole, every unit of `default`, and every unit of ss03 shaping only the 421 texts that name ·Tea, the rune ss03 renames. Not one Python worker process starts. Each configuration's units merge to the result one binary sweep of the whole configuration gives, which finds nothing on the font as built, and every configuration records a unit peak the reap read."""
        spec = mini.spec
        alphabet = conform.spec_alphabet(spec)
        triggers = conform.trigger_letters(spec, conform.renamed_runes(spec, "ss03"))
        configs = (*WHOLE_CONFIGS, *CONFIGS)
        units = tuple(
            unit for unit in sweep_units(alphabet, MAX_LENGTH, {"ss03": triggers}) if unit.config in configs
        )
        assert [unit.config for unit in units[: len(WHOLE_CONFIGS)]] == list(WHOLE_CONFIGS)
        facts = sweep_exec.sweep_facts(tmp_path / "facts.json", mini.font, spec, mini.glyphs, mini.sides)
        task = deep_sweep.unit_tasks(
            spec, units, mini.font, facts, MAX_LENGTH, deep_sweep.DEEP_SWEEP_MEMO_WINDOWS
        )
        assert all(isinstance(task(slot), sweep_runner.OnThread) for slot in range(len(units)))

        def no_worker(_process):
            raise AssertionError("the deep sweep started a Python worker process")

        monkeypatch.setattr(multiprocessing.process.BaseProcess, "start", no_worker)
        collected, peaks = deep_sweep._run_units(units, 3, 60.0, task)
        texts = {"ss10": 156, "ss06": 1884, "ss06+ss07": 1884, "default": 1884, "ss03": 421}
        for config in configs:
            merged = conform.merge_unit_results(
                config, [collected[slot] for slot, unit in enumerate(units) if unit.config == config]
            )
            whole = _rust(
                mini, facts, mini.font, config, triggers=triggers if config == "ss03" else frozenset()
            )
            assert merged == whole
            _clean(merged, texts[config])
            assert merged.sequences == sum(unit.texts for unit in units if unit.config == config)
        assert set(peaks) == set(configs) and all(peak > 0 for peak in peaks.values())


class TestTheInterface:
    def test_a_whole_configuration_refuses_what_its_sweep_cannot_take(self, mini, tmp_path):
        """`sweep_exec.sweep_font` refuses a list of texts or trigger letters for the overlay, and a list, a last symbol or trigger letters for a cosmetic configuration, which sweep every text to their own maximum length. The binary refuses them itself, exiting with a message that says so: an overlay unit given a settlement feature or a window ceiling, and a unit whose features differ from its settlement features where the facts give no cosmetic renames for those features."""
        facts = sweep_exec.sweep_facts(tmp_path / "facts.json", mini.font, mini.spec, mini.glyphs, mini.sides)
        alphabet = conform.spec_alphabet(mini.spec)
        first = frozenset(alphabet[:1])
        refused: list[tuple[str, dict[str, Any], str]] = [
            ("ss10", {"texts": [alphabet[0]]}, "ss10 is an overlay configuration"),
            ("ss10", {"max_length": 2, "triggers": first}, "ss10 is an overlay configuration"),
            ("ss06", {"texts": [alphabet[0]]}, "ss06 is a cosmetic configuration"),
            ("ss06", {"max_length": 2, "last": alphabet[0]}, "ss06 is a cosmetic configuration"),
            ("ss06+ss07", {"max_length": 2, "triggers": first}, r"ss06\+ss07 is a cosmetic configuration"),
        ]
        for config, asked, refusal in refused:
            with pytest.raises(ValueError, match=refusal):
                sweep_exec.sweep_font(mini.spec, facts, mini.font, config, **asked)
        sweep_binary.ensure_built()
        files = [str(kernel_exec._spec_dump(mini.spec)), str(facts), str(mini.font)]
        for flags, refusal in (
            (["--features=ss10", "--settle-features=ss10"], "an overlay unit settles nothing"),
            (["--features=ss10", "--memo-windows=5"], "an overlay unit settles nothing"),
            (
                ["--features=ss06,ss03", "--settle-features=ss03"],
                "the facts give no cosmetic renames for the features ss06,ss03",
            ),
        ):
            with pytest.raises(sweep_binary.SweepRunError, match=refusal):
                sweep_binary.run(["sweep-font", *files, "--max-length=2", *flags])

    def test_facts_for_another_font_are_refused(self, mini, tmp_path):
        """Facts that name a glyph fewer than the font holds are another font's, and the binary refuses them with a message saying so."""
        path = sweep_exec.sweep_facts(tmp_path / "facts.json", mini.font, mini.spec, mini.glyphs, mini.sides)
        facts = json.loads(path.read_text())
        for key in ("glyphs", "advances", "outlines", "anchors"):
            facts[key] = facts[key][:-1]
        short = tmp_path / "short.json"
        short.write_text(json.dumps(facts))
        with pytest.raises(sweep_binary.SweepRunError, match="the facts are another font's"):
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
            sweep_binary.SweepRunError, match="line 2: U\\+0041 is not a symbol of the facts' alphabet"
        ):
            sweep_exec.sweep_font(mini.spec, facts, mini.font, "default", texts=[alphabet[0], "A"])
        with pytest.raises(sweep_binary.SweepRunError, match="line 1 holds no code point"):
            sweep_exec.sweep_font(mini.spec, facts, mini.font, "default", texts=[""])

    def test_two_cells_under_one_label_with_different_names_are_refused(self, mini, tmp_path, monkeypatch):
        """The binary finds a cell's minted name by its label, so facts in which two cells share a label under different names could not be read back, and `sweep_facts` refuses to write them."""
        monkeypatch.setattr(settle, "cell_label", lambda spec, cell: "qsShared")
        with pytest.raises(ValueError, match="two cells share the label qsShared"):
            sweep_exec.sweep_facts(tmp_path / "facts.json", mini.font, mini.spec, mini.glyphs, mini.sides)
